"""
transport.py - Lapisan komunikasi Linkora (USB Serial).

Modul ini TIDAK mengimpor GUI. Tugasnya hanya membuka port, menulis byte, dan
membaca byte menjadi frame di thread terpisah. Nanti saat AFSK/radio tersedia,
cukup kelas ini yang diganti.

Event diambil lewat SerialTransport.poll():
    ("frame", Frame)         -> satu frame utuh dan CRC-nya cocok
    ("line", "teks")         -> satu baris teks (mode Morse, lihat morse.line_transport)
    ("lost", "detail error") -> koneksi putus saat berjalan
"""

import queue
import threading

try:
    import serial
    from serial.tools import list_ports

    if not hasattr(serial, "Serial"):
        raise ImportError("Paket 'serial' yang terpasang bukan pyserial")
except ImportError as exc:  # pesan ramah ditampilkan oleh GUI
    raise ImportError(
        "pySerial belum terpasang dengan benar. Jalankan: "
        "pip uninstall serial  lalu  pip install pyserial"
    ) from exc

from errors import ConnectionLostError, LinkoraError, NotConnectedError, SendTimeoutError
from protocol import FrameParser

LOOPBACK_URL = "loop://"
READ_TIMEOUT = 0.1
WRITE_TIMEOUT = 3.0
ARDUINO_HINTS = ("arduino", "ch340", "usb serial", "usb-serial", "ftdi", "cp210")


def list_serial_ports() -> list:
    """Daftar (device, deskripsi, mirip_arduino) diurutkan menurut nama device."""
    result = []
    for p in sorted(list_ports.comports(), key=lambda p: p.device):
        info = f"{p.description} {p.manufacturer or ''}".lower()
        result.append((p.device, p.description, any(h in info for h in ARDUINO_HINTS)))
    return result


class SerialTransport:
    def __init__(self, parser_factory=FrameParser, event_kind="frame"):
        """parser_factory: kelas dengan feed(bytes) -> list dan atribut bad_frames.
        Bawaan FrameParser (mode OOK). Mode Morse memakai pembaca baris (morse.LineParser)."""
        self._parser_factory = parser_factory
        self._event_kind = event_kind
        self._ser = None
        self._thread = None
        self._parser = parser_factory()
        self._stop = threading.Event()
        self._events = queue.Queue()
        self.baud = 0

    @property
    def is_open(self) -> bool:
        return self._ser is not None

    @property
    def bad_frames(self) -> int:
        """Jumlah frame rusak yang dibuang sejak koneksi dibuka."""
        return self._parser.bad_frames

    def connect(self, device: str, baud: int):
        """Buka port. Raise LinkoraError kalau gagal."""
        if self._ser is not None:
            raise LinkoraError("Sudah terhubung.")
        try:
            # serial_for_url menerima nama port biasa (COM3) maupun loop://
            ser = serial.serial_for_url(
                device, baudrate=baud, timeout=READ_TIMEOUT, write_timeout=WRITE_TIMEOUT
            )
        except (serial.SerialException, OSError, ValueError) as exc:
            raise LinkoraError(
                f"Gagal membuka {device}: {exc}. Pastikan port tidak dipakai "
                "program lain (misalnya Serial Monitor Arduino IDE)."
            ) from exc

        self._ser = ser
        self.baud = baud
        self._parser = self._parser_factory()
        self._events = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._reader_loop,
            args=(ser, self._stop, self._parser, self._events, self._event_kind),
            daemon=True,
        )
        self._thread.start()

    def disconnect(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._thread = None
        if self._ser is not None:
            try:
                self._ser.close()
            except (serial.SerialException, OSError):
                pass
        self._ser = None

    def write(self, data: bytes):
        """Tulis byte ke port. Hanya dipanggil dari satu thread pengirim."""
        ser = self._ser
        if ser is None:
            raise NotConnectedError("Belum terhubung ke Arduino.")
        try:
            ser.write(data)
        except serial.SerialTimeoutException as exc:
            raise SendTimeoutError("Port tidak menerima data (timeout).") from exc
        except (serial.SerialException, OSError) as exc:
            raise ConnectionLostError(str(exc)) from exc

    def poll(self) -> list:
        """Ambil semua event yang menunggu."""
        events = []
        try:
            while True:
                events.append(self._events.get_nowait())
        except queue.Empty:
            return events

    @staticmethod
    def _reader_loop(ser, stop_event, parser, events, kind="frame"):
        """Thread pembaca. JANGAN sentuh widget GUI dari sini."""
        while not stop_event.is_set():
            try:
                chunk = ser.read(ser.in_waiting or 1)
            except (serial.SerialException, OSError, TypeError, AttributeError) as exc:
                if not stop_event.is_set():
                    events.put(("lost", str(exc)))
                return
            if chunk:
                for item in parser.feed(chunk):
                    events.put((kind, item))
