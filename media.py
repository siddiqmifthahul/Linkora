"""
media.py - Membaca, mengompres, dan menyimpan file/gambar. Tanpa GUI dan tanpa serial.

Keamanan: nama dan isi file masuk berasal dari pihak lawan, jadi tidak dipercaya.
Nama dibersihkan, file tidak pernah menimpa file lain dan tidak pernah dibuka otomatis.
"""

import io
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from errors import MediaError
from protocol import MAX_FILE_BYTES

TARGET_IMAGE_BYTES = 16 * 1024
MAX_SEND_SIDE = 640
MIN_SEND_SIDE = 160
MAX_PREVIEW_PIXELS = 4_000_000  # gambar masuk lebih besar dari ini tidak dipratinjau
PREVIEW_FORMATS = ("JPEG", "PNG", "GIF", "BMP", "WEBP")
IMAGE_FILETYPES = "*.jpg *.jpeg *.png *.bmp *.gif *.webp"

RECEIVE_DIR = Path.home() / "LinkoraChat" / "Diterima"

_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RISKY_EXT = {
    ".exe", ".bat", ".cmd", ".com", ".scr", ".pif", ".msi", ".ps1", ".vbs",
    ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".lnk", ".reg", ".jar",
}
_IMAGE_ERRORS = (
    UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError,
    SyntaxError, EOFError,
)


def human_size(size: int) -> str:
    return f"{size} byte" if size < 1024 else f"{size / 1024:.1f} KB"


def human_time(seconds: float) -> str:
    if seconds < 1:
        return "kurang dari 1 detik"
    if seconds < 60:
        return f"sekitar {round(seconds)} detik"
    return f"sekitar {seconds / 60:.1f} menit"


# ----------------------------------------------------------------------
# Membaca untuk dikirim
# ----------------------------------------------------------------------
def load_file(path) -> bytes:
    """Baca file untuk dikirim, atau raise MediaError dengan pesan yang jelas."""
    path = Path(path)
    try:
        size = path.stat().st_size
        if size == 0:
            raise MediaError(f"File {path.name} kosong.")
        if size > MAX_FILE_BYTES:
            raise MediaError(
                f"File {path.name} terlalu besar ({human_size(size)}). "
                f"Batas {human_size(MAX_FILE_BYTES)}."
            )
        return path.read_bytes()
    except OSError as exc:
        raise MediaError(f"Tidak bisa membaca {path.name}: {exc}") from exc


@dataclass(frozen=True)
class PreparedImage:
    name: str  # nama asli
    original_size: int
    original: bytes  # None kalau melebihi batas kirim
    compressed: bytes  # None kalau gambar asli sudah cukup kecil
    compressed_name: str
    width: int  # ukuran versi kompres
    height: int


def _flatten(image: Image.Image) -> Image.Image:
    """Ubah ke RGB; bagian transparan menjadi putih karena JPEG tidak mengenal transparansi."""
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def compress_image(source, target: int = TARGET_IMAGE_BYTES) -> tuple:
    """
    Kecilkan gambar menjadi JPEG yang sebisa mungkin <= target byte.
    Mengembalikan (data, lebar, tinggi). EXIF, termasuk lokasi GPS, ikut terbuang.
    """
    try:
        with Image.open(source) as opened:
            opened.draft("RGB", (MAX_SEND_SIDE * 2, MAX_SEND_SIDE * 2))
            base = _flatten(ImageOps.exif_transpose(opened))
    except _IMAGE_ERRORS as exc:
        raise MediaError(f"File bukan gambar yang didukung: {exc}") from exc

    side = min(MAX_SEND_SIDE, max(base.size))
    while True:
        scaled = base.copy()
        scaled.thumbnail((side, side), Image.LANCZOS)
        for quality in (70, 55, 40, 30):
            buffer = io.BytesIO()
            scaled.save(buffer, "JPEG", quality=quality, optimize=True)
            if buffer.tell() <= target:
                return buffer.getvalue(), scaled.width, scaled.height
        if side <= MIN_SEND_SIDE:
            return buffer.getvalue(), scaled.width, scaled.height
        side = max(MIN_SEND_SIDE, int(side * 0.75))


def prepare_image(path) -> PreparedImage:
    """Siapkan gambar untuk dikirim. Bisa makan waktu, jalankan di luar thread GUI."""
    path = Path(path)
    try:
        size = path.stat().st_size
        original = path.read_bytes() if size <= MAX_FILE_BYTES else None
    except OSError as exc:
        raise MediaError(f"Tidak bisa membaca {path.name}: {exc}") from exc
    if size == 0:
        raise MediaError(f"File {path.name} kosong.")

    data, width, height = compress_image(path)
    if original is not None and size <= TARGET_IMAGE_BYTES:
        return PreparedImage(path.name, size, original, None, "", width, height)
    return PreparedImage(
        path.name, size, original, data, path.stem + ".jpg", width, height
    )


def make_preview(data: bytes, max_side: int = 240):
    """Buat thumbnail dari byte tak dipercaya. Mengembalikan None kalau tidak aman/gagal."""
    try:
        with Image.open(io.BytesIO(data), formats=PREVIEW_FORMATS) as image:
            if image.width * image.height > MAX_PREVIEW_PIXELS:
                return None
            thumbnail = _flatten(ImageOps.exif_transpose(image))
    except _IMAGE_ERRORS:
        return None
    thumbnail.thumbnail((max_side, max_side), Image.LANCZOS)
    return thumbnail


# ----------------------------------------------------------------------
# Menyimpan file masuk
# ----------------------------------------------------------------------
def sanitize_filename(name: str) -> str:
    """Bersihkan nama dari pihak lawan: tanpa path, karakter terlarang, atau nama reserved."""
    base = re.split(r"[\\/]", name)[-1]
    base = _FORBIDDEN.sub("_", base).strip(" .")
    if not base:
        return "file"
    if base.split(".")[0].upper() in _RESERVED:
        base = "_" + base
    return base[:100]


def is_risky(name: str) -> bool:
    """True untuk jenis file yang bisa menjalankan program kalau dibuka."""
    return Path(name).suffix.lower() in _RISKY_EXT


def save_received(name: str, data: bytes, folder=None) -> Path:
    """Simpan file masuk tanpa pernah menimpa file yang sudah ada."""
    folder = Path(folder or RECEIVE_DIR)
    clean = Path(sanitize_filename(name))
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for number in range(0, 10000):
            suffix = f" ({number})" if number else ""
            target = folder / f"{clean.stem}{suffix}{clean.suffix}"
            try:
                with open(target, "xb") as handle:
                    handle.write(data)
                return target
            except FileExistsError:
                continue
    except OSError as exc:
        raise MediaError(f"Gagal menyimpan file: {exc}") from exc
    raise MediaError("Gagal menyimpan file: terlalu banyak file dengan nama sama.")


def open_folder(folder=None):
    """Buka folder di file explorer. File di dalamnya tidak pernah dibuka otomatis."""
    folder = Path(folder or RECEIVE_DIR)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)  # noqa: S606 - selalu folder, bukan file
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    except OSError as exc:
        raise MediaError(f"Tidak bisa membuka folder: {exc}") from exc
