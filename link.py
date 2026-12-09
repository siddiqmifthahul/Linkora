"""
link.py - Penghubung antara GUI dan transport.

- Mengirim di thread sendiri, supaya GUI tidak membeku saat file besar dikirim.
- Menyusun frame masuk menjadi teks atau file.
- Satu jalur serial hanya melayani satu file pada satu waktu.

GUI cukup memanggil send_text, send_file, cancel, dan poll.
Setiap frame ditulis ke Arduino Uno, lalu aplikasi MENUNGGU frame STATUS dari
Uno sebelum menulis frame berikutnya. Uno mengirim frame lewat bunyi dengan ACK
dan kirim ulang, jadi "selesai dikirim" berarti Uno seberang sudah membalas ACK.
Pada mode loopback (tanpa Arduino) tidak ada STATUS, jadi tidak ditunggu.
"""

import itertools
import os
import queue
import random
import threading
import time
from collections import deque
from dataclasses import dataclass

import protocol as proto
from errors import (
    BusyError,
    ConnectionLostError,
    LinkoraError,
    MessageTooLongError,
    NotConnectedError,
    SendTimeoutError,
)
from transport import LOOPBACK_URL, SerialTransport

# Batas menunggu kabar dari Uno untuk satu frame. Diperpanjang setiap kali Uno
# melapor "sedang mengirim" (percobaan baru), jadi cukup untuk satu percobaan.
STATUS_TIMEOUT_S = 120.0


@dataclass(frozen=True)
class SendProgress:
    msg_id: int
    sent: int
    size: int


@dataclass(frozen=True)
class SendAttempt:
    """Uno mulai memancarkan frame ke-(seq+1) dari total, percobaan ke-attempt."""
    msg_id: int
    seq: int
    total: int
    attempt: int


@dataclass(frozen=True)
class SendFinished:
    msg_id: int


@dataclass(frozen=True)
class SendCancelled:
    msg_id: int


@dataclass(frozen=True)
class SendFailed:
    msg_id: int
    reason: str


@dataclass(frozen=True)
class LinkLost:
    detail: str


@dataclass(frozen=True)
class PingReply:
    rtt_ms: int


class _Job:
    def __init__(self, msg_id, frames, size=0, is_file=False):
        self.msg_id = msg_id
        self.frames = frames
        self.size = size
        self.is_file = is_file
        self.cancel = threading.Event()


class Link:
    def __init__(self, transport=None):
        self.transport = transport or SerialTransport()
        self._reasm = proto.Reassembler()
        self._next_id = itertools.count(random.randrange(0x10000))
        self._sent_ids = deque(maxlen=256)
        self._jobs = queue.Queue()
        self._events = queue.Queue()
        self._stop = threading.Event()
        self._worker = None
        self._lock = threading.Lock()
        self._active_file = None
        self._pending_texts = 0
        self._ping_nonce = None
        self._ping_sent_at = 0.0
        self._status_q = queue.Queue()
        self._needs_status = True

    # --- status -------------------------------------------------------
    @property
    def is_open(self) -> bool:
        return self.transport.is_open

    @property
    def busy(self) -> bool:
        """True selama ada file yang sedang dikirim."""
        return self._active_file is not None

    @property
    def bad_frames(self) -> int:
        return self.transport.bad_frames

    def is_echo(self, msg_id: int) -> bool:
        """True kalau pesan masuk ini adalah pantulan dari pesan yang kita kirim sendiri."""
        return msg_id in self._sent_ids

    # --- koneksi ------------------------------------------------------
    def connect(self, device: str, baud: int):
        self.transport.connect(device, baud)
        self._needs_status = device != LOOPBACK_URL
        self._status_q = queue.Queue()
        self._reasm = proto.Reassembler()
        self._jobs = queue.Queue()
        self._events = queue.Queue()
        self._stop = threading.Event()
        self._active_file = None
        self._pending_texts = 0
        self._ping_nonce = None
        self._worker = threading.Thread(
            target=self._worker_loop, args=(self._stop, self._jobs, self._events), daemon=True
        )
        self._worker.start()

    def disconnect(self):
        self._stop.set()
        job = self._active_file
        if job is not None:
            job.cancel.set()
        if self._worker is not None:
            self._worker.join(timeout=2.0)
        self._worker = None
        self._active_file = None
        self._pending_texts = 0
        self.transport.disconnect()

    # --- kirim --------------------------------------------------------
    def _new_id(self) -> int:
        msg_id = next(self._next_id) & 0xFFFF
        self._sent_ids.append(msg_id)
        return msg_id

    def send_text(self, text: str) -> int:
        size = len(text.encode("utf-8"))
        if size > proto.MAX_TEXT_BYTES:
            raise MessageTooLongError(
                f"Pesan terlalu panjang ({size} byte). Maksimal {proto.MAX_TEXT_BYTES} byte."
            )
        if not self.is_open:
            raise NotConnectedError("Belum terhubung ke Arduino.")
        if self.busy:
            raise BusyError("File sedang dikirim. Tunggu selesai atau tekan Batal dulu.")
        msg_id = self._new_id()
        frames = proto.text_frames(msg_id, text)
        with self._lock:
            self._pending_texts += 1
        self._jobs.put(_Job(msg_id, frames))
        return msg_id

    def send_file(self, name: str, data: bytes, kind: int = proto.KIND_FILE) -> int:
        if not data:
            raise LinkoraError("File kosong, tidak ada yang bisa dikirim.")
        if len(data) > proto.MAX_FILE_BYTES:
            raise LinkoraError(
                f"File terlalu besar. Batas {proto.MAX_FILE_BYTES // 1024} KB."
            )
        if not self.is_open:
            raise NotConnectedError("Belum terhubung ke Arduino.")
        with self._lock:
            if self._active_file is not None or self._pending_texts:
                raise BusyError("Jalur serial sedang dipakai. Tunggu pengiriman selesai.")
            msg_id = self._new_id()
            job = _Job(msg_id, proto.file_frames(msg_id, name, data, kind), len(data), True)
            self._active_file = job
        self._jobs.put(job)
        return msg_id

    def send_ping(self):
        """Kirim frame uji. Kalau pantulannya kembali, perangkat di seberang hidup."""
        if not self.is_open:
            raise NotConnectedError("Belum terhubung ke Arduino.")
        self._ping_nonce = os.urandom(4)
        self._ping_sent_at = time.monotonic()
        frame = proto.Frame(proto.T_PING, 0, payload=self._ping_nonce)
        # Penghitung dinaikkan sebelum job masuk antrean, supaya tidak balapan dengan worker.
        with self._lock:
            self._pending_texts += 1
        self._jobs.put(_Job(0, [frame]))

    def cancel(self, msg_id: int):
        job = self._active_file
        if job is not None and job.msg_id == msg_id:
            job.cancel.set()

    # --- terima -------------------------------------------------------
    def poll(self) -> list:
        """Ambil semua event untuk GUI. Dipanggil dari thread GUI."""
        events = []
        try:
            while True:
                events.append(self._events.get_nowait())
        except queue.Empty:
            pass

        # Frame diproses dulu baru cek timeout: kalau GUI sempat tertahan (misalnya
        # dialog terbuka), frame yang sudah tiba tidak ikut dianggap telat.
        for kind, payload in self.transport.poll():
            if kind == "lost":
                events.append(LinkLost(payload))
            elif payload.type == proto.T_STATUS:
                self._status_q.put(payload)  # dibaca oleh thread pengirim
            elif payload.type == proto.T_PING:
                if self._ping_nonce is not None and payload.payload == self._ping_nonce:
                    self._ping_nonce = None
                    rtt = (time.monotonic() - self._ping_sent_at) * 1000
                    events.append(PingReply(int(rtt)))
            else:
                events.extend(self._reasm.feed(payload))
        events.extend(self._reasm.expire())
        return events

    # --- thread pengirim ----------------------------------------------
    def _worker_loop(self, stop, jobs, events):
        while not stop.is_set():
            try:
                job = jobs.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._run_job(job, stop, events)
            finally:
                with self._lock:
                    if job.is_file:
                        if self._active_file is job:
                            self._active_file = None
                    else:
                        self._pending_texts = max(0, self._pending_texts - 1)

    def _wait_status(self, frame, stop, events=None):
        """Tunggu laporan akhir Uno untuk frame ini. None = timeout atau berhenti."""
        deadline = time.monotonic() + STATUS_TIMEOUT_S
        while not stop.is_set():
            try:
                st = self._status_q.get(timeout=0.2)
            except queue.Empty:
                if time.monotonic() > deadline:
                    return None
                continue
            if (
                len(st.payload) < 3
                or st.msg_id != frame.msg_id
                or st.seq != frame.seq
                or st.payload[1] != frame.type
            ):
                continue  # laporan basi dari frame lain, abaikan
            if st.payload[0] == proto.ST_KIRIM:
                deadline = time.monotonic() + STATUS_TIMEOUT_S  # Uno masih bekerja
                if events is not None:
                    events.put(SendAttempt(frame.msg_id, frame.seq, frame.total, st.payload[2]))
                continue
            return st.payload[0]
        return None

    def _run_job(self, job, stop, events):
        baud = self.transport.baud or 9600
        next_time = time.monotonic()
        sent = 0
        # Teks juga melapor progres (byte isi), supaya tampilan bisa menyalakan jejak bit.
        text_size = sum(len(f.payload) for f in job.frames if f.type == proto.T_TEXT)
        try:
            for frame in job.frames:
                if stop.is_set():
                    return
                if job.cancel.is_set():
                    self.transport.write(
                        proto.encode_frame(proto.Frame(proto.T_CANCEL, job.msg_id))
                    )
                    events.put(SendCancelled(job.msg_id))
                    return

                raw = proto.encode_frame(frame)
                if not self._needs_status:
                    # Mode uji loop:// (tanpa Uno): jangan menulis lebih cepat dari
                    # kecepatan baud. Dengan Uno, tempo diatur oleh frame STATUS.
                    delay = next_time - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                self.transport.write(raw)
                next_time = max(next_time, time.monotonic() - 0.05) + len(raw) * 10 / baud

                if self._needs_status and frame.type != proto.T_PING:
                    code = self._wait_status(frame, stop, events)
                    if code is None:
                        if not stop.is_set():
                            events.put(SendFailed(
                                job.msg_id, "Arduino tidak memberi kabar (timeout)."
                            ))
                        return
                    if code == proto.ST_RUSAK:
                        events.put(SendFailed(
                            job.msg_id, "Data rusak di kabel USB. Coba kirim ulang."
                        ))
                        return
                    if code == proto.ST_GAGAL:
                        events.put(SendFailed(
                            job.msg_id,
                            "Tidak ada ACK dari posko setelah beberapa percobaan.",
                        ))
                        return

                if job.is_file and frame.type == proto.T_FILE_DATA:
                    sent += len(frame.payload)
                    events.put(SendProgress(job.msg_id, sent, job.size))
                elif frame.type == proto.T_TEXT:
                    sent += len(frame.payload)
                    events.put(SendProgress(job.msg_id, sent, text_size))
        except SendTimeoutError as exc:
            events.put(SendFailed(job.msg_id, str(exc)))
            return
        except NotConnectedError:
            return
        except ConnectionLostError as exc:
            events.put(SendFailed(job.msg_id, "Koneksi terputus saat mengirim."))
            events.put(LinkLost(str(exc)))
            return
        if job.frames[0].type != proto.T_PING:
            events.put(SendFinished(job.msg_id))
