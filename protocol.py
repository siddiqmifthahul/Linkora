"""
protocol.py - Format frame biner Linkora.

Semua data (teks, file, gambar) dipecah menjadi frame kecil, sehingga byte apa
pun, termasuk '\\n', aman dikirim. Modul ini murni logika: tanpa serial dan tanpa
GUI, jadi bisa dipakai ulang saat transportnya diganti (AFSK/radio).

Susunan satu frame (angka memakai big-endian):

    Penanda awal  A5 5A   2 byte
    Tipe                  1 byte
    ID pesan              2 byte
    Nomor potongan        2 byte
    Jumlah potongan       2 byte
    Panjang isi           1 byte
    Isi                   maksimal 48 byte
    CRC16                 2 byte (dihitung dari Tipe sampai akhir Isi)

Ukuran maksimal 60 byte, sengaja di bawah buffer RX Arduino Uno (64 byte).

Penting: nama, ukuran, dan jumlah potongan dikirim oleh pihak lawan, jadi TIDAK
dipercaya. Reassembler membatasi semuanya sebelum memakai memori.
"""

import math
import struct
import time
import zlib
from dataclasses import dataclass

from errors import ProtocolError

MAGIC = b"\xa5\x5a"
MAX_PAYLOAD = 48
_HEADER = struct.Struct(">BHHHB")  # tipe, id, nomor, jumlah, panjang
_HEADER_SIZE = len(MAGIC) + _HEADER.size  # 10 byte
_CRC_SIZE = 2
MAX_FRAME_SIZE = _HEADER_SIZE + MAX_PAYLOAD + _CRC_SIZE  # 60 byte

T_TEXT = 1
T_FILE_META = 2
T_FILE_DATA = 3
T_PING = 4
T_CANCEL = 5
T_STATUS = 6  # laporan Arduino Uno ke aplikasi (tidak pernah dikirim lewat bunyi)
_VALID_TYPES = {T_TEXT, T_FILE_META, T_FILE_DATA, T_PING, T_CANCEL, T_STATUS}

# Isi frame STATUS: [kode][tipe frame asal][percobaan ke-]
ST_KIRIM = 0     # Uno sedang mengirim frame lewat bunyi
ST_TERKIRIM = 1  # ACK dari Uno seberang diterima
ST_GAGAL = 2     # tidak ada ACK setelah semua percobaan
ST_RUSAK = 3     # frame rusak di kabel USB (CRC salah di Uno)

KIND_FILE = 0
KIND_IMAGE = 1

MAX_TEXT_BYTES = 1000
MAX_FILE_BYTES = 256 * 1024
MAX_CONCURRENT_FILES = 4
MAX_CONCURRENT_TEXTS = 8
# Lewat bunyi, jeda antar frame bisa puluhan detik (apalagi kalau ada kirim ulang),
# jadi batas tunggu penerima harus jauh lebih lama dari versi USB saja.
RX_TIMEOUT_SECONDS = 180.0
REASON_CANCELLED = "Dibatalkan oleh pengirim."

_META = struct.Struct(">BII")  # jenis, ukuran, crc32
MAX_NAME_BYTES = MAX_PAYLOAD - _META.size  # 39 byte
_MAX_TEXT_FRAMES = math.ceil(MAX_TEXT_BYTES / MAX_PAYLOAD)
_CLOSED_MEMORY = 32  # jumlah ID selesai yang diingat, untuk membuang frame telat


# ----------------------------------------------------------------------
# CRC dan frame
# ----------------------------------------------------------------------
def _make_crc_table():
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
        table.append(crc & 0xFFFF)
    return table


_CRC_TABLE = _make_crc_table()


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE."""
    crc = 0xFFFF
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TABLE[(crc >> 8) ^ byte]
    return crc


@dataclass(frozen=True)
class Frame:
    type: int
    msg_id: int
    seq: int = 0
    total: int = 1
    payload: bytes = b""


def encode_frame(frame: Frame) -> bytes:
    if len(frame.payload) > MAX_PAYLOAD:
        raise ProtocolError(f"Isi frame maksimal {MAX_PAYLOAD} byte.")
    body = (
        _HEADER.pack(frame.type, frame.msg_id, frame.seq, frame.total, len(frame.payload))
        + frame.payload
    )
    return MAGIC + body + struct.pack(">H", crc16(body))


class FrameParser:
    """Menyusun frame dari aliran byte: tahan terhadap potongan, noise, dan data rusak."""

    def __init__(self):
        self._buf = bytearray()
        self.bad_frames = 0

    def feed(self, chunk: bytes) -> list:
        self._buf.extend(chunk)
        frames = []
        buf = self._buf
        while True:
            start = buf.find(MAGIC)
            if start < 0:
                # Simpan byte terakhir: bisa jadi separuh penanda awal.
                keep = buf[-1:] if buf[-1:] == MAGIC[:1] else b""
                buf[:] = keep
                return frames
            del buf[:start]
            if len(buf) < _HEADER_SIZE:
                return frames

            ftype, msg_id, seq, total, length = _HEADER.unpack_from(buf, len(MAGIC))
            if ftype not in _VALID_TYPES or length > MAX_PAYLOAD:
                self.bad_frames += 1
                del buf[:1]  # penanda palsu, cari lagi dari byte berikutnya
                continue

            size = _HEADER_SIZE + length + _CRC_SIZE
            if len(buf) < size:
                return frames

            body = bytes(buf[len(MAGIC) : _HEADER_SIZE + length])
            received = struct.unpack_from(">H", buf, _HEADER_SIZE + length)[0]
            if crc16(body) != received:
                self.bad_frames += 1
                del buf[:1]  # hanya geser 1 byte supaya frame sehat berikutnya tidak ikut hilang
                continue

            frames.append(Frame(ftype, msg_id, seq, total, body[_HEADER.size :]))
            del buf[:size]


# ----------------------------------------------------------------------
# Memecah data menjadi frame
# ----------------------------------------------------------------------
def _chunks(data: bytes) -> list:
    return [data[i : i + MAX_PAYLOAD] for i in range(0, len(data), MAX_PAYLOAD)]


def shorten_name(name: str, limit: int = MAX_NAME_BYTES) -> str:
    """Pendekkan nama agar muat di metadata, ekstensi dipertahankan, UTF-8 tidak terpotong."""
    if len(name.encode("utf-8")) <= limit:
        return name
    dot = name.rfind(".")
    ext = name[dot:] if dot > 0 and len(name[dot:].encode("utf-8")) <= 12 else ""
    stem = name[: len(name) - len(ext)] if ext else name
    room = limit - len(ext.encode("utf-8"))
    return stem.encode("utf-8")[:room].decode("utf-8", errors="ignore") + ext


def text_frames(msg_id: int, text: str) -> list:
    data = text.encode("utf-8")
    if not data:
        raise ProtocolError("Pesan kosong.")
    chunks = _chunks(data)
    return [Frame(T_TEXT, msg_id, i, len(chunks), c) for i, c in enumerate(chunks)]


def file_frames(msg_id: int, name: str, data: bytes, kind: int = KIND_FILE) -> list:
    """Satu frame metadata, lalu frame-frame data."""
    chunks = _chunks(data)
    meta = _META.pack(kind, len(data), zlib.crc32(data)) + shorten_name(name).encode("utf-8")
    frames = [Frame(T_FILE_META, msg_id, 0, len(chunks), meta)]
    frames += [Frame(T_FILE_DATA, msg_id, i, len(chunks), c) for i, c in enumerate(chunks)]
    return frames


def transfer_seconds(size: int, baud: int) -> float:
    """Perkiraan teoritis waktu kirim, termasuk overhead frame (1 byte serial = 10 bit)."""
    frames = math.ceil(size / MAX_PAYLOAD)
    wire_bytes = size + frames * (_HEADER_SIZE + _CRC_SIZE) + MAX_FRAME_SIZE
    return wire_bytes * 10 / baud


# Perkiraan waktu kirim satu frame penuh lewat bunyi, termasuk menunggu ACK.
# Firmware MODE_OOK slot 10 ms: sekitar 9 detik. MODE_DURASI: sekitar 50 detik.
# Ubah angka ini kalau setelan firmware diubah atau hasil ukur berbeda.
RADIO_SECONDS_PER_FRAME = 9.0


def radio_transfer_seconds(size: int, is_file: bool = True) -> float:
    """Perkiraan waktu kirim lewat bunyi (bukan lewat USB)."""
    frames = max(1, math.ceil(size / MAX_PAYLOAD)) + (1 if is_file else 0)
    return frames * RADIO_SECONDS_PER_FRAME


# ----------------------------------------------------------------------
# Hasil penyusunan ulang
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class TextReceived:
    msg_id: int
    text: str


@dataclass(frozen=True)
class TextFailed:
    msg_id: int
    reason: str


@dataclass(frozen=True)
class FileStarted:
    msg_id: int
    name: str
    size: int
    kind: int


@dataclass(frozen=True)
class FileProgress:
    msg_id: int
    received: int
    size: int


@dataclass(frozen=True)
class FileCompleted:
    msg_id: int
    name: str
    kind: int
    data: bytes


@dataclass(frozen=True)
class FileFailed:
    msg_id: int
    name: str
    reason: str


class _Partial:
    def __init__(self, now, total, name="", size=0, kind=KIND_FILE, crc=0):
        self.last_seen = now
        self.total = total
        self.name = name
        self.size = size
        self.kind = kind
        self.crc = crc
        self.parts = {}
        self.received = 0


class Reassembler:
    """Menyusun frame kembali menjadi teks atau file. Dipanggil dari satu thread saja."""

    def __init__(self):
        self._texts = {}
        self._files = {}
        self._closed = {}  # dict menjaga urutan masuk

    # --- publik -------------------------------------------------------
    def feed(self, frame: Frame, now: float = None) -> list:
        now = time.monotonic() if now is None else now
        if frame.type == T_FILE_META:
            return self._on_meta(frame, now)
        if frame.msg_id in self._closed:
            return []  # frame telat dari transfer yang sudah selesai atau gagal
        if frame.type == T_TEXT:
            return self._on_text(frame, now)
        if frame.type == T_FILE_DATA:
            return self._on_data(frame, now)
        if frame.type == T_CANCEL:
            return self._on_cancel(frame)
        return []

    def expire(self, now: float = None) -> list:
        """Gagalkan transfer yang lama tidak menerima frame."""
        now = time.monotonic() if now is None else now
        events = []
        for msg_id, part in list(self._files.items()):
            if now - part.last_seen > RX_TIMEOUT_SECONDS:
                events.append(self._fail_file(msg_id, "Frame berhenti datang (timeout)."))
        for msg_id, part in list(self._texts.items()):
            if now - part.last_seen > RX_TIMEOUT_SECONDS:
                del self._texts[msg_id]
                self._close(msg_id)
                events.append(TextFailed(msg_id, "Sebagian pesan teks tidak sampai (timeout)."))
        return events

    # --- internal -----------------------------------------------------
    def _close(self, msg_id: int):
        self._closed.pop(msg_id, None)
        self._closed[msg_id] = True
        while len(self._closed) > _CLOSED_MEMORY:
            self._closed.pop(next(iter(self._closed)))

    def _fail_file(self, msg_id: int, reason: str) -> FileFailed:
        part = self._files.pop(msg_id)
        self._close(msg_id)
        return FileFailed(msg_id, part.name, reason)

    def _on_text(self, frame: Frame, now: float) -> list:
        if not 0 < frame.total <= _MAX_TEXT_FRAMES or frame.seq >= frame.total:
            return [TextFailed(frame.msg_id, "Pesan teks masuk tidak valid atau terlalu panjang.")]

        part = self._texts.get(frame.msg_id)
        if part is None:
            if len(self._texts) >= MAX_CONCURRENT_TEXTS:
                return [TextFailed(frame.msg_id, "Terlalu banyak pesan masuk bersamaan.")]
            part = self._texts[frame.msg_id] = _Partial(now, frame.total)
        if frame.total != part.total:
            del self._texts[frame.msg_id]
            self._close(frame.msg_id)
            return [TextFailed(frame.msg_id, "Potongan pesan teks tidak konsisten.")]

        part.last_seen = now
        part.parts[frame.seq] = frame.payload
        if len(part.parts) < part.total:
            return []

        del self._texts[frame.msg_id]
        self._close(frame.msg_id)
        raw = b"".join(part.parts[i] for i in range(part.total))
        return [TextReceived(frame.msg_id, raw.decode("utf-8", errors="replace"))]

    def _on_meta(self, frame: Frame, now: float) -> list:
        msg_id = frame.msg_id
        if msg_id in self._files:
            return []  # metadata dobel

        def reject(name, reason):
            self._close(msg_id)  # frame data lanjutannya dibuang tanpa error tambahan
            return [FileFailed(msg_id, name, reason)]

        if len(frame.payload) < _META.size:
            return reject("", "Metadata file tidak valid.")
        kind, size, crc = _META.unpack_from(frame.payload)
        name = frame.payload[_META.size :].decode("utf-8", errors="replace")

        if size == 0:
            return reject(name, "File masuk kosong.")
        if size > MAX_FILE_BYTES:
            return reject(name, f"File masuk melebihi batas {MAX_FILE_BYTES // 1024} KB.")
        if frame.total != math.ceil(size / MAX_PAYLOAD):
            return reject(name, "Metadata file tidak konsisten.")
        if len(self._files) >= MAX_CONCURRENT_FILES:
            return reject(name, "Terlalu banyak file masuk bersamaan.")

        self._closed.pop(msg_id, None)
        self._files[msg_id] = _Partial(now, frame.total, name, size, kind, crc)
        return [FileStarted(msg_id, name, size, kind)]

    def _on_data(self, frame: Frame, now: float) -> list:
        part = self._files.get(frame.msg_id)
        if part is None:
            self._close(frame.msg_id)  # laporkan sekali saja
            return [FileFailed(frame.msg_id, "", "Data file datang tanpa metadata (frame hilang).")]

        if frame.total != part.total or frame.seq >= part.total:
            return [self._fail_file(frame.msg_id, "Nomor potongan file tidak valid.")]
        last = part.total - 1
        expected = part.size - last * MAX_PAYLOAD if frame.seq == last else MAX_PAYLOAD
        if len(frame.payload) != expected:
            return [self._fail_file(frame.msg_id, "Ukuran potongan file tidak valid.")]

        part.last_seen = now
        if frame.seq not in part.parts:
            part.parts[frame.seq] = frame.payload
            part.received += len(frame.payload)
        if len(part.parts) < part.total:
            return [FileProgress(frame.msg_id, part.received, part.size)]

        data = b"".join(part.parts[i] for i in range(part.total))
        if zlib.crc32(data) != part.crc:
            return [self._fail_file(frame.msg_id, "CRC32 tidak cocok, file rusak.")]
        del self._files[frame.msg_id]
        self._close(frame.msg_id)
        return [FileCompleted(frame.msg_id, part.name, part.kind, data)]

    def _on_cancel(self, frame: Frame) -> list:
        if frame.msg_id in self._files:
            return [self._fail_file(frame.msg_id, REASON_CANCELLED)]
        self._close(frame.msg_id)
        return []
