"""
morse.py - Mode Morse: aplikasi sebagai antarmuka firmware arduino/linkora_ht.

Firmware linkora_ht bicara TEKS PER BARIS di 9600 baud (bukan frame biner):
  - aplikasi -> Uno : "<teks>\\n" = pancarkan sebagai Morse, "!perintah\\n" = setelan
  - Uno -> aplikasi : "KIRIM: <teks>" (bisa diakhiri " (xN)"), "KIRIM: selesai, waktu=<ms> ms",
                      "TERIMA: <teks>", "PERINGATAN: ...", dan teks !info ("Linkora HT v...")
Tidak ada ACK: "dipancarkan" bukan berarti pasti diterima posko seberang.

Modul ini TIDAK mengimpor GUI, supaya bisa diuji tanpa hardware (tests/test_morse.py).
MorseLink tidak memakai thread sendiri: semua kerja dilakukan di poll(), yang dipanggil
GUI setiap 50 ms. Data yang ditulis sangat kecil (maks 64 byte), jadi tidak membuat GUI macet.
"""

import re
import time
from collections import deque
from dataclasses import dataclass

from errors import ConnectionLostError, LinkoraError, NotConnectedError, SendTimeoutError
from transport import LOOPBACK_URL, SerialTransport

# ----------------------------------------------------------------------
# Konstanta (harus cocok dengan linkora_ht.ino)
# ----------------------------------------------------------------------
FIRMWARE_TAG = "Linkora HT v"
MAX_CHARS = 60  # firmware menerima maks 63 karakter per baris
DEFAULT_UNIT_MS = 160  # S.unit bawaan firmware
TIMEOUT_MARGIN_S = 15.0  # tambahan batas waktu di atas lama pancaran
VERIFY_DELAY_S = 2.0  # Uno reset saat port dibuka; tunggu bootloader selesai
VERIFY_TIMEOUT_S = 6.0  # kalau sampai sini belum ada "Linkora HT v", firmware salah
MAX_LINE = 256  # baris masuk lebih panjang dari ini dipotong

# Perintah yang membuat Uno sibuk beberapa detik. Antrean ditahan selama itu,
# supaya batas waktu pesan berikutnya tidak termakan.
COMMAND_HOLD_S = {"!nada": 3.5, "!kal": 3.5, "!lihat": 3.5, "!sapu": 12.5}
DEFAULT_COMMAND_HOLD_S = 0.3

MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.",
    "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.",
    "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-",
    "V": "...-", "W": ".--", "X": "-..-", "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "!": "-.-.--", "-": "-....-", "/": "-..-.",
}
SUPPORTED = frozenset(MORSE) | {" "}

_RE_DONE = re.compile(r"^KIRIM: selesai, waktu=(\d+) ms")
_RE_UNIT = re.compile(r"\bunit=(\d+)|^UNIT: (\d+)")
_RE_REPEAT = re.compile(r"\bulang=(\d+)|^ULANG: (\d+)")
_RE_VERSION = re.compile(r"Linkora HT (v\S+)")


# ----------------------------------------------------------------------
# Teks
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class CleanText:
    text: str  # teks yang benar-benar dipancarkan (kapital, hanya huruf yang didukung)
    dropped: str  # karakter yang dibuang (unik, sesuai urutan muncul)
    truncated: bool  # True kalau dipotong ke MAX_CHARS


def clean_text(raw: str) -> CleanText:
    """Kapitalkan, buang karakter yang tidak ada di tabel Morse, rapikan spasi, potong."""
    dropped = []
    chars = []
    for c in raw.upper():
        if c in "\r\n\t":
            c = " "
        if c in SUPPORTED:
            chars.append(c)
        elif c not in dropped:
            dropped.append(c)
    text = " ".join("".join(chars).split())  # spasi ganda tidak ada artinya di Morse
    truncated = len(text) > MAX_CHARS
    if truncated:
        text = text[:MAX_CHARS].rstrip()
    return CleanText(text, "".join(dropped), truncated)


def wire_line(text: str) -> str:
    """Baris yang ditulis ke Uno. Teks berawalan '!' dianggap perintah oleh firmware,
    jadi diberi spasi di depan (spasi di awal pesan tidak ikut terbaca penerima)."""
    return " " + text if text.startswith("!") else text


def morse_units(text: str) -> int:
    """Jumlah unit waktu satu kali pancaran, persis seperti kirimSekali() di firmware."""
    units = 6 + 3  # nada pembuka + jeda
    for c in text.upper():
        if c == " ":
            units += 4
            continue
        code = MORSE.get(c)
        if not code:
            continue
        units += sum(1 if e == "." else 3 for e in code) + (len(code) - 1) + 3
    return units


def keying_units(text: str) -> list:
    """Pola bunyi per unit (1 = nada, 0 = hening), urutan sama dengan kirimSekali()."""
    out = [1] * 6 + [0] * 3
    for c in text.upper():
        if c == " ":
            out += [0] * 4
            continue
        code = MORSE.get(c)
        if not code:
            continue
        for i, e in enumerate(code):
            out += [1] * (1 if e == "." else 3)
            if i + 1 < len(code):
                out.append(0)
        out += [0] * 3
    return out


def keying_bits(text: str) -> bytes:
    """keying_units() dikemas jadi byte (MSB dulu), untuk jejak bit dan pita sinyal GUI."""
    units = keying_units(text)
    units += [0] * (-len(units) % 8)
    return bytes(
        sum(bit << (7 - i) for i, bit in enumerate(units[k:k + 8]))
        for k in range(0, len(units), 8)
    )


def transmit_seconds(text: str, unit_ms: int = DEFAULT_UNIT_MS, repeat: int = 1) -> float:
    """Perkiraan lama Uno memancarkan teks (termasuk pengulangan !ulang)."""
    repeat = max(1, repeat)
    ms = morse_units(text) * unit_ms * repeat + 14 * unit_ms * (repeat - 1)
    return ms / 1000.0


# ----------------------------------------------------------------------
# Pembaca baris (pengganti FrameParser untuk mode Morse)
# ----------------------------------------------------------------------
class LineParser:
    """Byte masuk -> baris teks (tanpa \\r\\n). Baris kosong dibuang."""

    bad_frames = 0  # disamakan dengan FrameParser supaya SerialTransport tidak perlu tahu

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data: bytes) -> list:
        lines = []
        for b in data:
            if b == 0x0A:
                line = self._buf.decode("utf-8", errors="replace").replace("\r", "").strip()
                self._buf.clear()
                if line:
                    lines.append(line)
            elif len(self._buf) < MAX_LINE:
                self._buf.append(b)
        return lines


def line_transport() -> SerialTransport:
    return SerialTransport(parser_factory=LineParser, event_kind="line")


# ----------------------------------------------------------------------
# Event untuk GUI
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class MorseReady:
    version: str


@dataclass(frozen=True)
class MorseWrongFirmware:
    detail: str


@dataclass(frozen=True)
class TxStarted:
    msg_id: int
    seconds: float  # perkiraan lama pancaran


@dataclass(frozen=True)
class TxDone:
    msg_id: int
    ms: int


@dataclass(frozen=True)
class TxTimeout:
    msg_id: int
    reason: str


@dataclass(frozen=True)
class TextIn:
    text: str


@dataclass(frozen=True)
class UnoWarning:
    text: str


@dataclass(frozen=True)
class UnoLine:
    """Setiap baris dari Uno (untuk log / panel kalibrasi)."""
    text: str


@dataclass(frozen=True)
class MorseLost:
    detail: str


class _Item:
    def __init__(self, kind, line, msg_id=0, text=""):
        self.kind = kind  # "text" atau "cmd"
        self.line = line
        self.msg_id = msg_id
        self.text = text
        self.started = False
        self.started_at = 0.0
        self.seconds = 0.0
        self.deadline = 0.0


# ----------------------------------------------------------------------
# MorseLink
# ----------------------------------------------------------------------
class MorseLink:
    """Antrean kirim + pembaca laporan Uno untuk firmware linkora_ht.

    Satu pesan dipancarkan pada satu waktu: pesan berikutnya baru ditulis ke Uno setelah
    baris "KIRIM: selesai" diterima (atau batas waktunya habis).
    """

    busy = False  # mode Morse tidak mengirim file
    bad_frames = 0

    def __init__(self, transport=None, clock=time.monotonic):
        self._fixed_transport = transport
        self.transport = transport or line_transport()
        self._clock = clock
        self._next_id = 1
        self._reset()

    def _reset(self):
        self._queue = deque()
        self._current = None
        self._events = []
        self._hold_until = 0.0
        self._t_connect = self._clock()
        self._info_sent = False
        self._verify_done = False
        self.verified = False
        self.version = ""
        self.unit_ms = DEFAULT_UNIT_MS
        self.repeat = 1

    # --- status -------------------------------------------------------
    @property
    def is_open(self) -> bool:
        return self.transport.is_open

    @property
    def pending(self) -> int:
        """Jumlah pesan yang belum selesai (sedang dipancarkan + antre)."""
        waiting = sum(1 for it in self._queue if it.kind == "text")
        return waiting + (1 if self._current is not None else 0)

    def is_echo(self, _msg_id) -> bool:
        return False

    def estimate_seconds(self, text: str) -> float:
        return transmit_seconds(wire_line(text), self.unit_ms, self.repeat)

    def progress(self):
        """(msg_id, 0..1, sisa_detik) untuk pesan yang sedang dipancarkan, atau None."""
        cur = self._current
        if cur is None or not cur.started:
            return None
        elapsed = self._clock() - cur.started_at
        frac = min(1.0, elapsed / cur.seconds) if cur.seconds > 0 else 1.0
        return cur.msg_id, frac, max(0.0, cur.seconds - elapsed)

    # --- koneksi ------------------------------------------------------
    def connect(self, device: str, baud: int):
        if self._fixed_transport is None:
            self.transport = SimUno(self._clock) if device == LOOPBACK_URL else line_transport()
        self._reset()
        self.transport.connect(device, baud)
        self._t_connect = self._clock()

    def disconnect(self):
        self.transport.disconnect()
        self._queue.clear()
        self._current = None

    # --- kirim --------------------------------------------------------
    def send_text(self, raw: str):
        """Antrekan pesan. Mengembalikan (msg_id, CleanText)."""
        if not self.is_open:
            raise NotConnectedError("Belum terhubung ke Arduino.")
        clean = clean_text(raw)
        if not clean.text:
            raise LinkoraError(
                "Tidak ada huruf yang bisa dipancarkan. Mode Morse hanya mendukung "
                "A-Z, 0-9, spasi, dan . , ? ! - /"
            )
        msg_id = self._next_id
        self._next_id += 1
        self._queue.append(_Item("text", wire_line(clean.text), msg_id, clean.text))
        self._pump()
        return msg_id, clean

    def send_command(self, command: str):
        """Antrekan perintah !... (setelan/kalibrasi). Balasan muncul sebagai UnoLine."""
        if not self.is_open:
            raise NotConnectedError("Belum terhubung ke Arduino.")
        command = " ".join(command.split())
        if not command.startswith("!"):
            raise LinkoraError("Perintah harus diawali tanda ! (contoh: !info).")
        if len(command) > 63:
            raise LinkoraError("Perintah terlalu panjang (maks 63 karakter).")
        self._queue.append(_Item("cmd", command))
        self._pump()

    # --- poll ---------------------------------------------------------
    def poll(self) -> list:
        if self.transport.is_open:
            for kind, payload in self.transport.poll():
                if kind == "lost":
                    self._events.append(MorseLost(payload))
                elif kind == "line":
                    self._on_line(payload)
            self._check_verify()
            self._check_timeout()
            self._pump()
        events, self._events = self._events, []
        return events

    def _check_verify(self):
        if self._verify_done:
            return
        now = self._clock()
        if not self._info_sent and now - self._t_connect >= VERIFY_DELAY_S:
            self._info_sent = True
            self._write("!info\n")
        if now - self._t_connect >= VERIFY_TIMEOUT_S:
            self._verify_done = True
            self._events.append(MorseWrongFirmware(
                "Firmware bukan linkora_ht: Uno tidak membalas !info dengan \"Linkora HT v...\". "
                "Upload arduino/linkora_ht/linkora_ht.ino, cek baud 9600, atau pilih mode "
                "Linkora (OOK) untuk firmware linkora_tahap1."
            ))

    def _check_timeout(self):
        cur = self._current
        if cur is None or self._clock() < cur.deadline:
            return
        self._current = None
        why = ("Uno tidak melapor selesai memancarkan." if cur.started
               else "Uno tidak mulai memancarkan.")
        self._events.append(TxTimeout(cur.msg_id, why))

    def _pump(self):
        """Tulis item berikutnya ke Uno kalau Uno sedang tidak memancarkan."""
        while self.verified and self._current is None and self._queue:
            now = self._clock()
            if now < self._hold_until:
                return
            item = self._queue.popleft()
            if not self._write(item.line + "\n"):
                if item.kind == "text":
                    self._events.append(TxTimeout(item.msg_id, "Gagal menulis ke port."))
                continue
            if item.kind == "cmd":
                name = item.line.split()[0]
                self._hold_until = now + COMMAND_HOLD_S.get(name, DEFAULT_COMMAND_HOLD_S)
                continue
            item.seconds = transmit_seconds(item.line, self.unit_ms, self.repeat)
            item.deadline = now + item.seconds + TIMEOUT_MARGIN_S
            self._current = item

    def _write(self, line: str) -> bool:
        try:
            self.transport.write(line.encode("ascii", errors="ignore"))
            return True
        except ConnectionLostError as exc:
            self._events.append(MorseLost(str(exc)))
        except (SendTimeoutError, NotConnectedError):
            pass
        return False

    # --- baris dari Uno -----------------------------------------------
    def _on_line(self, line: str):
        self._events.append(UnoLine(line))
        self._parse_settings(line)

        if FIRMWARE_TAG in line:
            m = _RE_VERSION.search(line)
            self.version = m.group(1) if m else ""
            if not self.verified:
                self.verified = True
                self._verify_done = True
                self._events.append(MorseReady(self.version))
            return

        cur = self._current
        m = _RE_DONE.match(line)
        if m:
            # Hanya untuk pesan yang sudah terlihat mulai. Laporan basi dari pesan yang
            # sudah dianggap habis waktunya tidak boleh menyelesaikan pesan berikutnya.
            if cur is not None and cur.started:
                self._current = None
                self._events.append(TxDone(cur.msg_id, int(m.group(1))))
            return
        if line.startswith("KIRIM: "):
            if cur is not None and not cur.started:
                now = self._clock()
                cur.started = True
                cur.started_at = now
                cur.deadline = now + cur.seconds + TIMEOUT_MARGIN_S
                self._events.append(TxStarted(cur.msg_id, cur.seconds))
            return
        if line.startswith("TERIMA:"):
            text = line[len("TERIMA:"):].strip()
            if text:
                self._events.append(TextIn(text))
            return
        if line.startswith("PERINGATAN:"):
            self._events.append(UnoWarning(line[len("PERINGATAN:"):].strip()))

    def _parse_settings(self, line: str):
        m = _RE_UNIT.search(line)
        if m:
            value = int(m.group(1) or m.group(2))
            if 40 <= value <= 400:
                self.unit_ms = value
        m = _RE_REPEAT.search(line)
        if m:
            value = int(m.group(1) or m.group(2))
            if 1 <= value <= 3:
                self.repeat = value


# ----------------------------------------------------------------------
# Uno tiruan untuk mode uji loop:// (tanpa hardware)
# ----------------------------------------------------------------------
class SimUno:
    """Meniru linkora_ht secukupnya untuk mencoba aplikasi tanpa Arduino.

    Pesan yang "dipancarkan" dipantulkan kembali sebagai TERIMA, seolah posko seberang
    mengirim ulang pesan yang sama. Unit dibuat 40 ms supaya cepat.
    """

    BOOT_S = 0.3
    ECHO_S = 0.3
    bad_frames = 0

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._open = False
        self._inbuf = bytearray()
        self._out = []  # (waktu_muncul, baris)
        self._busy_until = 0.0
        self.unit_ms = 40
        self.repeat = 1
        self.baud = 0

    @property
    def is_open(self) -> bool:
        return self._open

    def connect(self, _device: str, baud: int):
        self._open = True
        self.baud = baud
        self._inbuf.clear()
        self._out = []
        now = self._clock()
        self._busy_until = now + self.BOOT_S
        self._emit(self._busy_until, self._info_lines())

    def disconnect(self):
        self._open = False

    def write(self, data: bytes):
        if not self._open:
            raise NotConnectedError("Belum terhubung.")
        self._inbuf.extend(data)
        while b"\n" in self._inbuf:
            raw, _, rest = bytes(self._inbuf).partition(b"\n")
            self._inbuf = bytearray(rest)
            self._handle(raw.decode("ascii", errors="ignore").strip("\r"))

    def poll(self) -> list:
        now = self._clock()
        due = [line for t, line in self._out if t <= now]
        self._out = [(t, line) for t, line in self._out if t > now]
        return [("line", line) for line in due]

    def _emit(self, at, lines):
        self._out.extend((at, line) for line in lines)
        self._out.sort(key=lambda x: x[0])  # sort stabil: urutan baris tetap

    def _info_lines(self):
        return [
            "Linkora HT v3 (mode uji aplikasi, tanpa hardware)",
            "mode=2 FILTER (simulasi)",
            f"frek=1200 Hz  unit={self.unit_ms} ms  ulang={self.repeat}  aktif=0  buz=pasif  tahan=40 ms",
            "Ketik teks untuk kirim.",
        ]

    def _handle(self, line: str):
        start = max(self._clock(), self._busy_until)
        if not line:
            return
        if line.startswith("!"):
            parts = line.split()
            name = parts[0]
            arg = parts[1] if len(parts) > 1 else ""
            if name == "!info":
                lines = self._info_lines()
            elif name == "!unit" and arg.isdigit() and 40 <= int(arg) <= 400:
                self.unit_ms = int(arg)
                lines = [f"UNIT: {self.unit_ms} ms (samakan di dua Uno)"]
            elif name == "!ulang" and arg.isdigit() and 1 <= int(arg) <= 3:
                self.repeat = int(arg)
                lines = [f"ULANG: {self.repeat}"]
            else:
                lines = [f"{name[1:].upper()}: mode uji, tidak ada hardware"]
            hold = COMMAND_HOLD_S.get(name, 0.0) * 0.3
            self._emit(start, lines)
            self._busy_until = start + hold
            return
        text = clean_text(line).text
        seconds = transmit_seconds(line, self.unit_ms, self.repeat)
        suffix = f" (x{self.repeat})" if self.repeat > 1 else ""
        self._emit(start, [f"KIRIM: {line}{suffix}"])
        end = start + seconds
        self._emit(end, [f"KIRIM: selesai, waktu={int(seconds * 1000)} ms"])
        if text:
            self._emit(end + self.ECHO_S, [f"TERIMA: {text}"])
        self._busy_until = end
