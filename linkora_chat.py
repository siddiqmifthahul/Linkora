"""
Linkora Chat v0.6 - Teks, file, dan gambar lewat Arduino Uno yang mengirim data sebagai bunyi.

Uno meneruskan setiap frame lewat bunyi (kabel jumper di tahap 1, HT di tahap 2),
dengan ACK dan kirim ulang, lalu melapor ke aplikasi lewat frame STATUS.
Modul ini hanya berisi tampilan. Komunikasi ada di link.py dan transport.py.

Tiga mode (dipilih di kartu koneksi, disimpan di ~/LinkoraChat/setelan.json):
  - Linkora (OOK)     : firmware linkora_tahap1, frame biner + STATUS + ACK (link.py)
  - Morse (linkora_ht): firmware linkora_ht, teks per baris, tanpa ACK (morse.py)
  - Linkora FILE      : firmware linkora_file, chat + file, tanpa ACK (filelink.py)

Tampilan v0.6 (mode gelap, hitam + toska):
  - tata letak ala aplikasi chat desktop: sidebar (posko + koneksi) dan area chat
  - "pita sinyal" di bawah header: gelombang OOK dari bit asli frame yang dipancarkan
  - setiap pesan tetap punya "jejak bit" kecil, menyala sesuai kemajuan kirim
  - font Archivo (UI) dan Chakra Petch (tulisan Linkora) dari assets/fonts, lisensi OFL

Dependensi: pip install -r requirements.txt
Jalankan  : python linkora_chat.py
"""

import json
import math
import queue
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

try:
    import customtkinter as ctk
    from PIL import ImageTk

    import filelink as fl
    import icons
    import link as lk
    import media
    import morse as mo
    import protocol as proto
    import transport as tp
    from errors import ConnectionLostError, LinkoraError
except ImportError as exc:
    _root = tk.Tk()
    _root.withdraw()
    messagebox.showerror(
        "Linkora Chat",
        f"Komponen belum lengkap:\n{exc}\n\nJalankan di terminal:\n"
        "    pip install -r requirements.txt",
    )
    sys.exit(1)

try:
    import winsound
except ImportError:  # bukan Windows
    winsound = None


# ----------------------------------------------------------------------
# Konfigurasi
# ----------------------------------------------------------------------
APP_NAME = "Linkora Chat"
APP_VERSION = "0.6.0"
BAUD_RATES = ["9600", "19200", "38400", "57600", "115200"]
DEFAULT_BAUD = "9600"  # harus sama dengan SERIAL_BAUD di config.h firmware
BOOT_WAIT_MS = 2000  # Arduino Uno reset otomatis saat port dibuka
PING_TIMEOUT_MS = 2500
POLL_MS = 50  # interval cek data masuk; sekaligus membatasi laju update progress
ANIM_MS = 110  # kecepatan animasi jejak bit dan pita sinyal
MAX_ROWS = 500  # batasi jumlah item chat supaya tetap ringan
MAX_RADIO_ATTEMPTS = 3  # sama dengan batas kirim ulang di firmware
LOOPBACK_LABEL = "Mode uji tanpa Arduino"
PEER_NAME = "Posko seberang"
PEER_INITIALS = "PS"

MODE_OOK, MODE_MORSE, MODE_FILE = "ook", "morse", "file"
MODE_LABELS = {"Linkora (OOK)": MODE_OOK, "Morse (linkora_ht)": MODE_MORSE,
               "Linkora FILE": MODE_FILE}
LINE_MODES = (MODE_MORSE, MODE_FILE)  # firmware bicara teks per baris, punya panel perintah
SETTINGS_FILE = media.RECEIVE_DIR.parent / "setelan.json"
TOAST_MS = 7000
LOG_MAX_LINES = 400
MORSE_ATTACH_TIP = "Tidak tersedia di mode Morse"
FILE_ATTACH_TIP = "Kirim file. Gambar nonaktif di mode ini: terlalu lama lewat Morse"
LONG_SEND_S = 300  # file lebih lama dari ini diberi peringatan
LONG_CHAT_S = 120  # chat lebih lama dari ini minta konfirmasi
FAST_POLL_MS = 10  # selama mode Linkora FILE memancar, supaya jeda antar baris !k tetap pendek
PTT_HIDE_MS = 6000
RESEND_LABEL = "Kirim ulang blok"
PATH_HT, PATH_DIRECT = "Lewat HT", "Tanpa HT"

BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
FONT_DIR = BASE_DIR / "assets" / "fonts"
ICON_FILE = BASE_DIR / "assets" / "linkora.ico"

# Nama font; diganti oleh setup_fonts() kalau font di assets/fonts berhasil dimuat.
F = {"body": "Segoe UI", "semi": "Segoe UI Semibold", "brand": "Segoe UI Semibold"}

# Palet: hitam sebagai warna utama, toska (dari logo) sebagai warna kedua.
P = {
    "black": "#000000",
    "raised": "#141416",  # gelembung masuk, input, kartu
    "raised2": "#1C1C1F",  # hover
    "line": "#26262A",  # garis pembatas
    "text": "#EDEDED",
    "muted": "#9A9AA2",
    "dim": "#5A5A62",
    "teal": "#00C4AE",  # tombol utama
    "teal_hover": "#2DE0C8",
    "teal_text": "#2DE0C8",  # teks/ikon toska di atas hitam
    "teal_deep": "#0B332F",  # gelembung keluar
    "teal_tile": "#12463F",
    "out_meta": "#8FD9CF",
    "out_line": "#1F5F57",
    "bit_out_on": "#5EEAD4",
    "bit_out_off": "#1F5F57",
    "bit_in_on": "#8A8A93",
    "bit_in_off": "#2E2E33",
    "wave_rest": "#3A3A40",
    "wave_idle": "#5A5A62",
    "error": "#FF4757",
    "error_soft": "#2A0E12",
    "warn": "#FBBF24",
}

# Kunci warna status untuk item chat.
C_OK, C_ERROR, C_WARN, C_MUTED, C_ACCENT = "ok", "error", "warn", "muted", "accent"
STATUS_KEYS = {C_OK: "teal_text", C_ACCENT: "teal_text", C_WARN: "warn", C_ERROR: "error"}

CAN_SEND_STATES = ("checking", "connected", "noreply")
ACTIVE_STATES = ("connecting",) + CAN_SEND_STATES


def col(key: str) -> str:
    """Warna dari palet."""
    return P[key]


def load_settings() -> dict:
    """Setelan aplikasi (mode dan setelan Linkora FILE). Kalau file rusak/tidak ada, pakai bawaan."""
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: dict):
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass  # setelan gagal disimpan tidak boleh menghentikan aplikasi


def short_time(seconds: float) -> str:
    """Perkiraan waktu yang ringkas untuk penghitung: "±45 dtk" atau "±2 mnt 5 dtk"."""
    total = round(seconds)
    if total < 60:
        return f"±{total} dtk"
    return f"±{total // 60} mnt {total % 60} dtk"


def clean_incoming_text(text: str) -> str:
    """Buang karakter kontrol dari teks masuk, kecuali baris baru dan tab."""
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


def bits_of(data: bytes) -> list:
    """Bit-bit data, bit paling kiri (MSB) dulu, sama seperti urutan bunyi OOK."""
    return [(b >> i) & 1 for b in data for i in range(7, -1, -1)]


def bits_window(data: bytes, start: int, count: int) -> list:
    """Sebagian bit dari data (tanpa mengurai seluruh file)."""
    first = start // 8
    bits = bits_of(data[first:(start + count + 7) // 8])
    offset = start - first * 8
    return bits[offset:offset + count]


def fit_text(font, text: str, width: int) -> str:
    """Potong teks satu baris supaya muat, tambahkan elipsis."""
    if font.measure(text) <= width:
        return text
    while text and font.measure(text + "…") > width:
        text = text[:-1]
    return text + "…"


def _has_font(root, family: str) -> bool:
    try:
        return tkfont.Font(root=root, family=family, size=10).actual("family") == family
    except tk.TclError:
        return False


def setup_fonts(root):
    """Muat font dari assets/fonts (khusus Windows). Kalau gagal, tetap pakai Segoe UI."""
    if FONT_DIR.is_dir():
        for path in sorted(FONT_DIR.glob("*.ttf")):
            try:
                ctk.FontManager.load_font(str(path))
            except Exception:  # pylint: disable=broad-except
                pass
    if _has_font(root, "Archivo"):
        F["body"] = "Archivo"
    if _has_font(root, "Archivo SemiBold"):
        F["semi"] = "Archivo SemiBold"
    if _has_font(root, "Chakra Petch SemiBold"):
        F["brand"] = "Chakra Petch SemiBold"


def ctk_icon(fn, color, size):
    """Ikon dari icons.py sebagai CTkImage (digambar 2x supaya tajam di layar HiDPI)."""
    img = fn(size * 2, color)
    return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))


# ----------------------------------------------------------------------
# Item chat
# ----------------------------------------------------------------------
class ChatItem:
    """Satu baris di percakapan: pesan, kartu file, catatan sistem, atau tanggal."""

    _next = 0

    def __init__(self, kind, text="", sender="", is_out=False, name="", size=0, bits=b""):
        ChatItem._next += 1
        self.tag = f"it{ChatItem._next}"
        self.kind = kind  # "msg", "file", "note", "error", "date"
        self.text = text
        self.sender = sender
        self.is_out = is_out
        self.name = name
        self.size = size
        self.bits_src = bits
        self.time = datetime.now().strftime("%H:%M")
        self.status = ""
        self.status_color = C_MUTED
        self.lit = 0.0  # bagian jejak bit yang menyala (0..1)
        self.sweep = False  # animasi "sedang memancarkan"
        self.phase = 0
        self.preview = None
        self.actions = []  # [(label, callback)]
        self.on_click = None
        self.active = True
        self.echo_done = False  # True kalau hasil echo-nya sudah diketahui (mode uji)
        self.removed = False
        self.view = None
        self.y = 0
        self.h = 0
        self.bar_ids = []
        self.bar_on = []
        self._photo = None
        self.left_s = None  # perkiraan sisa waktu kirim (detik)
        self.size_text = ""  # pengganti ukuran, kalau ukuran belum diketahui
        self.blok = ""  # blok yang sedang dipancarkan (mode Linkora FILE)

    def winfo_exists(self) -> bool:
        return not self.removed

    def _refresh(self):
        if self.view is not None and not self.removed:
            self.view.refresh(self)

    def set_status(self, text, color=C_MUTED):
        self.status, self.status_color = text, color
        self._refresh()

    def set_progress(self, done, text, color=C_MUTED):
        self.lit = done / self.size if self.size else 1.0
        self.status, self.status_color = text, color
        self._refresh()

    def finish(self, text, color=C_MUTED, full_bar=True):
        self.active = False
        self.sweep = False
        if full_bar:
            self.lit = 1.0
        self.actions = [a for a in self.actions if a[0] != "Batal"]
        self.set_status(text, color)

    def add_preview(self, image):
        self.preview = image
        self._refresh()

    def add_button(self, text, command):
        self.actions.append((text, command))
        self._refresh()


class ChatView(ctk.CTkFrame):
    """Percakapan yang digambar di satu kanvas hitam."""

    def __init__(self, parent):
        super().__init__(parent, fg_color=P["black"], corner_radius=0)
        self.s = ctk.ScalingTracker.get_widget_scaling(self)
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg=col("black"),
                            yscrollincrement=self.px(24))
        self.sb = ctk.CTkScrollbar(self, command=self.cv.yview, fg_color="transparent",
                                   button_color=P["line"], button_hover_color=P["dim"])
        self.cv.configure(yscrollcommand=self.sb.set)
        self.cv.pack(side="left", fill="both", expand=True)
        self.sb.pack(side="right", fill="y", padx=(0, 2), pady=4)

        # Ukuran negatif = piksel; dikalikan skala layar supaya sama dengan widget customtkinter.
        self.f_body = tkfont.Font(family=F["body"], size=-self.px(15))
        self.f_semi = tkfont.Font(family=F["semi"], size=-self.px(14))
        self.f_meta = tkfont.Font(family=F["body"], size=-self.px(12))
        self.f_pill = tkfont.Font(family=F["semi"], size=-self.px(12))

        self.items = []
        self.bottom = self.px(16)
        self.cv_w = 1
        self._resize_job = None
        # Semua timer didaftarkan di jendela utama, supaya on_close bisa membatalkannya
        # tanpa meninggalkan perintah Tcl yatim (bisa bikin error saat jendela ditutup).

        self.cv.bind("<Configure>", self._on_resize)
        self.cv.bind("<Enter>", lambda _e: self._bind_wheel(True))
        self.cv.bind("<Leave>", lambda _e: self._bind_wheel(False))
        self.winfo_toplevel().after(ANIM_MS, self._animate)

    def px(self, value) -> int:
        return int(round(value * self.s))

    # --- scroll ------------------------------------------------------
    def _bind_wheel(self, on: bool):
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            if on:
                self.cv.bind_all(seq, self._on_wheel)
            else:
                self.cv.unbind_all(seq)

    def _on_wheel(self, event):
        if event.num == 4:
            step = -1
        elif event.num == 5:
            step = 1
        else:
            step = -1 if event.delta > 0 else 1
        self.cv.yview_scroll(step * 2, "units")

    def scroll_bottom(self):
        def go():
            try:
                self.cv.update_idletasks()
                self.cv.yview_moveto(1.0)
            except tk.TclError:
                pass

        go()
        self.winfo_toplevel().after(60, go)

    # --- tata letak --------------------------------------------------
    def _on_resize(self, event):
        if abs(event.width - self.cv_w) > 2:
            if self._resize_job is not None:
                self.winfo_toplevel().after_cancel(self._resize_job)
            self._resize_job = self.winfo_toplevel().after(120, self.relayout)
        else:
            self._update_region()

    def relayout(self):
        """Gambar ulang semuanya (dipakai saat lebar jendela berubah)."""
        self._resize_job = None
        self.cv_w = max(self.cv.winfo_width(), 1)
        self.cv.delete("all")
        y = self.px(16)
        for item in self.items:
            item.y = y
            item.h = self._draw_item(item, y)
            y += item.h + self._gap(item)
        self.bottom = y
        self._update_region()

    def _gap(self, item) -> int:
        return self.px(8)

    def add(self, item: ChatItem) -> ChatItem:
        item.view = self
        self.items.append(item)
        item.y = self.bottom
        item.h = self._draw_item(item, item.y)
        self.bottom += item.h + self._gap(item)
        if len(self.items) > MAX_ROWS:
            self._drop_first()
        self._update_region()
        self.scroll_bottom()
        return item

    def _drop_first(self):
        first = self.items.pop(0)
        first.removed = True
        self.cv.delete(first.tag)
        shift = self.items[0].y - self.px(16)
        self.cv.move("msg", 0, -shift)
        for item in self.items:
            item.y -= shift
        self.bottom -= shift

    def refresh(self, item: ChatItem):
        """Gambar ulang satu item; geser item di bawahnya kalau tingginya berubah."""
        self.cv.delete(item.tag)
        old_h = item.h
        item.h = self._draw_item(item, item.y)
        delta = item.h - old_h
        if delta:
            after = False
            for other in self.items:
                if after:
                    self.cv.move(other.tag, 0, delta)
                    other.y += delta
                elif other is item:
                    after = True
            self.bottom += delta
            self._update_region()

    def _update_region(self):
        total = max(self.bottom + self.px(16), self.cv.winfo_height())
        self.cv.configure(scrollregion=(0, 0, self.cv_w, total))

    # --- menggambar --------------------------------------------------
    def _round_rect(self, x1, y1, x2, y2, radii, **kw):
        tl, tr, br, bl = (min(r, (x2 - x1) / 2, (y2 - y1) / 2) for r in radii)
        pts = [
            x1 + tl, y1, x1 + tl, y1, x2 - tr, y1, x2 - tr, y1, x2, y1, x2, y1 + tr,
            x2, y1 + tr, x2, y2 - br, x2, y2 - br, x2, y2, x2 - br, y2, x2 - br, y2,
            x1 + bl, y2, x1 + bl, y2, x1, y2, x1, y2 - bl, x1, y2 - bl, x1, y1 + tl,
            x1, y1 + tl, x1, y1,
        ]
        return self.cv.create_polygon(pts, smooth=True, **kw)

    def _draw_item(self, item, y) -> int:
        if item.kind in ("note", "error", "date"):
            return self._draw_note(item, y)
        return self._draw_bubble(item, y)

    def _draw_note(self, item, y) -> int:
        """Catatan sistem (teks redup), error (pil merah), atau tanggal (pil abu)."""
        tags = (item.tag, "msg")
        err = item.kind == "error"
        text = self.cv.create_text(
            self.cv_w / 2, y + self.px(5), text=item.text, anchor="n", justify="center",
            width=max(self.px(200), int(self.cv_w * 0.7)), font=self.f_meta,
            fill=col("error" if err else "muted"), tags=tags,
        )
        x1, y1, x2, y2 = self.cv.bbox(text)
        if item.kind in ("error", "date"):
            r = self.px(10)
            pill = self._round_rect(
                x1 - self.px(12), y1 - self.px(4), x2 + self.px(12), y2 + self.px(4),
                (r, r, r, r), fill=col("error_soft" if err else "raised"), outline="", tags=tags,
            )
            self.cv.tag_lower(pill)
        return y2 + self.px(4) - y

    def _status_color(self, item) -> str:
        if item.status_color == C_MUTED:
            return col("out_meta" if item.is_out else "muted")
        return col(STATUS_KEYS.get(item.status_color, "muted"))

    def _doc_glyph(self, cx, cy, tags):
        s = self.s
        w = max(1.5, 1.8 * s)
        body = [(-5, -7), (2, -7), (6, -3), (6, 7), (-5, 7), (-5, -7)]
        fold = [(2, -7), (2, -3), (6, -3)]
        for pts in (body, fold):
            flat = [v for x, y in pts for v in (cx + x * s, cy + y * s)]
            self.cv.create_line(*flat, fill=col("teal_text"), width=w, joinstyle="round",
                                capstyle="round", tags=tags)

    def _ticks(self, x, y, tags):
        """Centang dua (diterima posko seberang); x,y = pojok kiri atas, ukuran 16x10."""
        s = self.s
        w = max(1.0, 1.6 * s)
        for pts in (((1, 5.5), (3.8, 8.3), (9.5, 1.5)), ((6.5, 8.3), (15, 1.5))):
            flat = [v for px, py in pts for v in (x + px * s, y + py * s)]
            self.cv.create_line(*flat, fill=col("teal_text"), width=w, joinstyle="round",
                                capstyle="round", tags=tags)

    def _pill_style(self, label, is_out):
        """(isi, garis, teks). Isi tidak boleh kosong: Tk hanya menangkap klik di area berisi."""
        if label == "Pancarkan ulang":
            return col("error_soft"), "", col("error")
        fill = col("teal_deep" if is_out else "raised")
        outline = col("out_line" if is_out else "line")
        if label == "Batal":
            return fill, outline, col("out_meta" if is_out else "muted")
        return fill, outline, col("teal_text")

    def _pill_width(self, label) -> int:
        return self.f_pill.measure(label) + 2 * self.px(12)

    def _draw_pill(self, item, index, x, y, label, callback):
        cv = self.cv
        h = self.px(28)
        w = self._pill_width(label)
        fill, outline, color = self._pill_style(label, item.is_out)
        tag = f"{item.tag}_a{index}"
        tags = (item.tag, "msg", tag)
        self._round_rect(x, y, x + w, y + h, (h / 2,) * 4, fill=fill, outline=outline,
                         width=1, tags=tags)
        cv.create_text(x + w / 2, y + h / 2, text=label, font=self.f_pill, fill=color, tags=tags)
        cv.tag_bind(tag, "<Button-1>", lambda _e, cb=callback: cb())
        cv.tag_bind(tag, "<Enter>", lambda _e: cv.configure(cursor="hand2"))
        cv.tag_bind(tag, "<Leave>", lambda _e: cv.configure(cursor=""))

    def _draw_bubble(self, item, y) -> int:
        cv, s = self.cv, self.px
        tags = (item.tag, "msg")
        out = item.is_out
        pad = s(12)
        inner_max = max(s(180), int(self.cv_w * 0.6)) - 2 * pad
        fg = col("text")
        meta_c = col("out_meta" if out else "muted")
        widths = [s(80)]
        cy = y + s(9)

        if item.preview is not None:
            item._photo = ImageTk.PhotoImage(item.preview, master=cv)
            cv.create_image(0, cy, image=item._photo, anchor="nw", tags=tags)
            widths.append(item.preview.width)
            cy += item.preview.height + s(8)

        if item.kind == "file":
            tile = 0 if item.preview is not None else s(40)
            tx = tile + s(10) if tile else 0
            name = fit_text(self.f_semi, item.name or "(tanpa nama)", inner_max - tx)
            size = item.size_text or media.human_size(item.size)
            if tile:
                self._round_rect(0, cy, tile, cy + tile, (s(10),) * 4,
                                 fill=col("teal_tile" if out else "teal_deep"), outline="",
                                 tags=tags)
                self._doc_glyph(tile / 2, cy + tile / 2, tags)
                cv.create_text(tx, cy + tile / 2, text=name, anchor="sw", font=self.f_semi,
                               fill=fg, tags=tags)
                cv.create_text(tx, cy + tile / 2 + s(2), text=size, anchor="nw",
                               font=self.f_meta, fill=meta_c, tags=tags)
                cy += tile
            else:
                cv.create_text(0, cy, text=name, anchor="nw", font=self.f_semi, fill=fg, tags=tags)
                cy += self.f_semi.metrics("linespace")
                cv.create_text(0, cy, text=size, anchor="nw", font=self.f_meta, fill=meta_c,
                               tags=tags)
                cy += self.f_meta.metrics("linespace")
            widths.append(tx + max(self.f_semi.measure(name), self.f_meta.measure(size)))
        else:
            body = cv.create_text(0, cy, text=item.text, anchor="nw", width=inner_max,
                                  font=self.f_body, fill=fg, tags=tags)
            bb = cv.bbox(body)
            widths.append(bb[2] - bb[0])
            cy = bb[3]

        # Jejak bit: bit asli isi pesan, batang tinggi = 1 (nada), pendek = 0 (hening).
        bits = bits_of(item.bits_src[:32])
        step, bar_w, hi, lo = s(4), max(2, s(2)), s(8), s(3)
        span = min(inner_max, max(max(widths), s(150)))
        count = min(len(bits), max(8, (span + step - bar_w) // step))
        item.bar_ids, item.bar_on = [], bits[:count]
        if count:
            cy += s(8)
            for i in range(count):
                h = hi if bits[i] else lo
                item.bar_ids.append(cv.create_rectangle(
                    i * step, cy + hi - h, i * step + bar_w, cy + hi, width=0, tags=tags))
            widths.append(count * step - (step - bar_w))
            cy += hi

        # Baris meta: status di kiri, jam (+ centang) di kanan.
        delivered = out and not item.active and item.status_color == C_ACCENT
        status, status_c = ("" if delivered else item.status), self._status_color(item)
        if not status and not out and item.sender and item.sender != PEER_NAME:
            status, status_c = item.sender, meta_c
        tick_w = s(20) if delivered else 0
        time_w = self.f_meta.measure(item.time) + tick_w
        gap = s(12)
        if status:
            status = fit_text(self.f_meta, status, inner_max - time_w - gap)
            widths.append(self.f_meta.measure(status) + gap + time_w)
        else:
            widths.append(time_w)
        if item.actions:
            widths.append(sum(self._pill_width(a[0]) for a in item.actions)
                          + s(8) * (len(item.actions) - 1))

        inner = min(max(widths), inner_max)
        cy += s(7)
        line = self.f_meta.metrics("linespace")
        if status:
            cv.create_text(0, cy, text=status, anchor="nw", font=self.f_meta, fill=status_c,
                           tags=tags)
        if delivered:
            self._ticks(inner - s(16), cy + line / 2 - s(5), tags)
        cv.create_text(inner - tick_w, cy, text=item.time, anchor="ne", font=self.f_meta,
                       fill=meta_c, tags=tags)
        cy += line

        if item.actions:
            cy += s(8)
            total = sum(self._pill_width(a[0]) for a in item.actions) + s(8) * (len(item.actions) - 1)
            ax = inner - total if out else 0
            for index, (label, callback) in enumerate(item.actions):
                self._draw_pill(item, index, ax, cy, label, callback)
                ax += self._pill_width(label) + s(8)
            cy += s(28)
        cy += s(8)

        width = inner + 2 * pad
        x1 = self.cv_w - s(28) - width if out else s(28)
        cv.move(item.tag, x1 + pad, 0)
        big, small = s(14), s(4)
        radii = (big, big, small, big) if out else (big, big, big, small)
        bubble = self._round_rect(x1, y, x1 + width, cy, radii,
                                  fill=col("teal_deep" if out else "raised"), outline="", tags=tags)
        cv.tag_lower(bubble)
        self._paint_bits(item)

        if item.on_click is not None:
            cv.tag_bind(item.tag, "<Button-1>", lambda _e, cb=item.on_click: cb())
            cv.tag_bind(item.tag, "<Enter>", lambda _e: cv.configure(cursor="hand2"))
            cv.tag_bind(item.tag, "<Leave>", lambda _e: cv.configure(cursor=""))
        return cy - y

    def _paint_bits(self, item):
        if not item.bar_ids:
            return
        if item.is_out:
            on, off = col("bit_out_on"), col("bit_out_off")
        else:
            on, off = col("bit_in_on"), col("bit_in_off")
        count = len(item.bar_ids)
        lit = int(round(count * max(0.0, min(1.0, item.lit))))
        for i, bar in enumerate(item.bar_ids):
            glowing = i < lit or (item.sweep and (i - item.phase) % 24 < 6)
            self.cv.itemconfigure(bar, fill=on if glowing else off)

    def _animate(self):
        try:
            for item in self.items:
                if item.sweep and not item.removed:
                    item.phase += 1
                    self._paint_bits(item)
        except tk.TclError:
            return
        self.winfo_toplevel().after(ANIM_MS, self._animate)


# ----------------------------------------------------------------------
# Pita sinyal
# ----------------------------------------------------------------------
class SignalStrip(ctk.CTkFrame):
    """Strip di bawah header: gelombang OOK dari bit asli frame yang sedang dipancarkan.

    mode "active": gelombang kotak, bagian terkirim berwarna, ada penanda posisi
    mode "idle"  : garis datar yang sedikit bergetar (mendengar)
    mode "off"   : garis putus-putus (radio belum terhubung)
    """

    SLOT, HI, LO, MID, HEIGHT = 4, 4, 24, 14, 28  # dalam px sebelum diskalakan

    def __init__(self, parent):
        super().__init__(parent, fg_color=P["black"], corner_radius=0, height=52)
        self.s = ctk.ScalingTracker.get_widget_scaling(self)
        self.grid_propagate(False)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

        left = ctk.CTkFrame(self, fg_color="transparent", width=160, height=40)
        left.grid(row=0, column=0, padx=(24, 16), sticky="w")
        left.pack_propagate(False)
        self.title = ctk.CTkLabel(left, text="", font=(F["semi"], 13), height=20, anchor="w")
        self.title.pack(fill="x")
        self.sub = ctk.CTkLabel(left, text="", font=(F["body"], 12), height=16, anchor="w",
                                text_color=P["muted"])
        self.sub.pack(fill="x")

        self.cv = tk.Canvas(self, height=self.px(self.HEIGHT), bg=col("black"),
                            highlightthickness=0, bd=0)
        self.cv.grid(row=0, column=1, sticky="ew")

        right = ctk.CTkFrame(self, fg_color="transparent")
        right.grid(row=0, column=2, padx=(16, 24), sticky="e")
        self.right1 = ctk.CTkLabel(right, text="", font=(F["semi"], 13), height=20, anchor="e")
        self.right1.pack(anchor="e")
        self.right2 = ctk.CTkLabel(right, text="", font=(F["body"], 12), height=16, anchor="e",
                                   text_color=P["muted"])
        self.right2.pack(anchor="e")

        self.mode = "off"
        self.color = col("muted")
        self.data = b""
        self.pos = 0.0
        self.phase = 0
        self.cv.bind("<Configure>", lambda _e: self.draw())

    def px(self, value) -> float:
        return value * self.s

    def show(self, mode, color, title, sub, right1="", right2="", data=b"", pos=0.0):
        self.mode, self.color, self.data, self.pos = mode, color, data or b"", pos
        self.title.configure(text=title, text_color=color)
        self.sub.configure(text=sub)
        self.right1.configure(text=right1)
        self.right2.configure(text=right2)
        self.draw()

    def tick(self):
        self.phase += 1
        if self.mode in ("idle", "active"):
            self.draw()

    def _square(self, bits, a, b, slot):
        pts, y = [], None
        for i in range(a, b):
            ny = self.px(self.HI if bits[i] else self.LO)
            x = i * slot
            if y is None:
                pts += [x, ny]
            elif ny != y:
                pts += [x, y, x, ny]
            y = ny
        return pts + [b * slot, y]

    def draw(self):
        cv = self.cv
        try:
            w = cv.winfo_width()
            cv.delete("all")
        except tk.TclError:
            return
        if w <= 1:
            return
        lw = max(1, round(self.px(2)))
        mid = self.px(self.MID)
        total = len(self.data) * 8

        if self.mode == "idle":
            pts, x = [], 0.0
            step = self.px(4)
            while x <= w:
                u = x / self.s + self.phase * 3
                jitter = math.sin(u * 0.9) * 1.2 + math.sin(u * 2.3) * 0.8
                pts += [x, mid + self.px(0.7 * jitter)]
                x += step
            cv.create_line(*pts, fill=col("wave_idle"), width=lw)
            return
        if self.mode != "active" or total == 0:
            cv.create_line(0, mid, w, mid, fill=col("wave_rest"), width=lw, dash=(4, 6))
            return

        slot = self.px(self.SLOT)
        count = max(1, int(w // slot))
        p = int(round(max(0.0, min(1.0, self.pos)) * total))
        start = max(0, min(p - int(count * 0.6), total - count))
        n = min(count, total - start)
        win = bits_window(self.data, start, n)
        sent = max(0, min(p - start, n))
        if sent < n:
            cv.create_line(*self._square(win, sent, n, slot), fill=col("wave_rest"), width=lw)
        if sent > 0:
            cv.create_line(*self._square(win, 0, sent, slot), fill=self.color, width=lw)
        hx = sent * slot
        cv.create_line(hx, self.px(2), hx, self.px(self.HEIGHT - 2), fill=self.color, width=lw)
        r = self.px(2.5 if self.phase % 6 < 4 else 1.5)
        cv.create_oval(hx - r, self.px(2) - r, hx + r, self.px(2) + r, fill=self.color, width=0)


# ----------------------------------------------------------------------
# Tooltip
# ----------------------------------------------------------------------
class Tooltip:
    """Teks kecil saat kursor di atas widget. text_fn() -> "" berarti tidak tampil."""

    def __init__(self, widget, text_fn):
        self.widget = widget
        self.text_fn = text_fn
        self.tip = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _event=None):
        text = self.text_fn()
        if not text or self.tip is not None:
            return
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tk.Label(tip, text=text, bg=P["raised2"], fg=P["text"], font=(F["body"], 10),
                 padx=8, pady=4, bd=0).pack()
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() - 34
        tip.wm_geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.tip = tip

    def _hide(self, _event=None):
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


# ----------------------------------------------------------------------
# Dialog
# ----------------------------------------------------------------------
class ConfirmDialog(ctk.CTkToplevel):
    """Dialog konfirmasi sebelum mengirim. Hasil ada di .result (None = batal)."""

    def __init__(self, parent, title, lines, choices, preview=None):
        super().__init__(parent)
        self.result = None
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.configure(fg_color=P["raised"])
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _e: self.destroy())

        if preview is not None:
            image = ctk.CTkImage(light_image=preview, dark_image=preview, size=preview.size)
            ctk.CTkLabel(self, text="", image=image).pack(padx=20, pady=(18, 4))

        ctk.CTkLabel(
            self, text="\n".join(lines), font=(F["body"], 14), justify="left", wraplength=420,
            text_color=P["text"],
        ).pack(anchor="w", padx=20, pady=(14, 10))

        for label, value in choices:
            ctk.CTkButton(
                self, text=label, height=40, font=(F["semi"], 14), corner_radius=20,
                fg_color=P["teal"], hover_color=P["teal_hover"], text_color=P["black"],
                command=lambda v=value: self._choose(v),
            ).pack(fill="x", padx=20, pady=3)
        ctk.CTkButton(
            self, text="Batal", height=40, font=(F["body"], 14), corner_radius=20,
            fg_color="transparent", border_width=1, border_color=P["line"],
            text_color=P["text"], hover_color=P["raised2"], command=self.destroy,
        ).pack(fill="x", padx=20, pady=(3, 18))

        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        # CTkToplevel di Windows perlu jeda sebentar sebelum bisa difokuskan.
        self.after(150, self._take_focus)

    def _take_focus(self):
        if self.winfo_exists():
            self.lift()
            self.focus_force()
            self.grab_set()

    def _choose(self, value):
        self.result = value
        self.destroy()


class FileSettingsDialog(ctk.CTkToplevel):
    """Setelan pancar mode Linkora FILE. Hasil ada di .result (None = batal)."""

    def __init__(self, parent, link, online):
        super().__init__(parent)
        self.result = None
        self.link = link
        self.online = online
        self.folder = str(link.folder)
        self.title("Setelan Linkora FILE")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(fg_color=P["raised"])
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Return>", lambda _e: self._save())

        def label(text, color="text", top=14):
            widget = ctk.CTkLabel(self, text=text, font=(F["body"], 13), justify="left",
                                  wraplength=360, text_color=P[color], anchor="w")
            widget.pack(fill="x", padx=20, pady=(top, 4))
            return widget

        label("Jalur")
        self.path_seg = ctk.CTkSegmentedButton(
            self, values=[PATH_HT, PATH_DIRECT], height=32, font=(F["body"], 13),
            fg_color=P["black"], selected_color=P["teal_deep"],
            selected_hover_color=P["teal_tile"], unselected_color=P["black"],
            unselected_hover_color=P["raised2"], text_color=P["text"],
            command=self._on_path,
        )
        self.path_seg.set(PATH_HT if link.pakai_ht else PATH_DIRECT)
        self.path_seg.pack(fill="x", padx=20)
        self.path_note = label("", "muted", 2)

        label("Kecepatan (wajib sama di kedua posko)")
        self.speeds = {f"{name} ({u}/{t})": (u, t) for name, (u, t) in fl.SPEEDS_TANPA_HT.items()}
        self.speed_seg = ctk.CTkSegmentedButton(
            self, values=list(self.speeds), height=32, font=(F["body"], 13), fg_color=P["black"],
            selected_color=P["teal_deep"], selected_hover_color=P["teal_tile"],
            unselected_color=P["black"], unselected_hover_color=P["raised2"],
            text_color=P["text"], state="normal" if online else "disabled",
        )
        self.before = (link.unit_ms, link.tahan_ms)
        if online:
            self.speed_seg.set(next((k for k, v in self.speeds.items() if v == self.before), ""))
        self.speed_seg.pack(fill="x", padx=20)
        label(f"Sekarang di Uno: unit {link.unit_ms}, tahan {link.tahan_ms}." if online
              else "Hubungkan Uno dulu untuk mengganti kecepatan.", "muted", 2)

        label("TOT HT dalam detik (0 = HT tanpa TOT)")
        self.tot_entry = ctk.CTkEntry(self, height=34, font=(F["body"], 14), fg_color=P["black"],
                                      border_color=P["line"], border_width=1,
                                      text_color=P["text"])
        self.tot_entry.insert(0, f"{link.tot_detik:g}")
        self.tot_entry.pack(fill="x", padx=20)
        label("Ukur dulu: tahan PTT, hitung detik sampai HT berhenti memancar.", "muted", 2)

        self.klik = ctk.CTkCheckBox(
            self, text="Tunggu klik sebelum tiap blok (bukan hitung mundur)",
            font=(F["body"], 13), text_color=P["text"], fg_color=P["teal"],
            hover_color=P["teal_hover"], checkmark_color=P["black"],
        )
        if link.tunggu_klik:
            self.klik.select()
        self.klik.pack(anchor="w", padx=20, pady=(14, 4))
        self._show_path()

        self.folder_label = label("", "muted")
        ctk.CTkButton(
            self, text="Pilih folder hasil", height=34, corner_radius=17, font=(F["body"], 13),
            fg_color="transparent", border_width=1, border_color=P["line"], text_color=P["text"],
            hover_color=P["raised2"], command=self._pick_folder,
        ).pack(fill="x", padx=20)
        self._show_folder()

        self.error = label("", "error", 8)
        ctk.CTkButton(
            self, text="Simpan", height=40, font=(F["semi"], 14), corner_radius=20,
            fg_color=P["teal"], hover_color=P["teal_hover"], text_color=P["black"],
            command=self._save,
        ).pack(fill="x", padx=20, pady=3)
        ctk.CTkButton(
            self, text="Batal", height=40, font=(F["body"], 14), corner_radius=20,
            fg_color="transparent", border_width=1, border_color=P["line"],
            text_color=P["text"], hover_color=P["raised2"], command=self.destroy,
        ).pack(fill="x", padx=20, pady=(3, 18))

        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.after(150, self._take_focus)

    def _take_focus(self):
        if self.winfo_exists():
            self.lift()
            self.focus_force()
            self.grab_set()

    def _show_path(self):
        """Setelan yang hanya berguna lewat HT dimatikan di jalur Tanpa HT."""
        ht = self.path_seg.get() == PATH_HT
        self.path_note.configure(
            text="Dengan aba-aba PTT dan batas TOT." if ht else
            "Buzzer ditempel ke mic. Tanpa aba-aba PTT, TOT diabaikan (angkanya tetap disimpan).")
        self.speed_seg.configure(values=[k for k, v in self.speeds.items()
                                         if not ht or v in fl.SPEEDS.values()])
        self.tot_entry.configure(state="normal" if ht else "disabled",
                                 text_color=P["text" if ht else "dim"])
        self.klik.configure(state="normal" if ht else "disabled")

    def _on_path(self, _value):
        self._show_path()
        if self.online and self.path_seg.get() == PATH_HT:
            self.speed_seg.set(next(k for k, v in self.speeds.items() if v == fl.SPEEDS["Aman"]))

    def _show_folder(self):
        self.folder_label.configure(text=f"Folder hasil: {self.folder}")

    def _pick_folder(self):
        path = filedialog.askdirectory(parent=self, title="Folder hasil Linkora FILE",
                                       initialdir=self.folder)
        if path:
            self.folder = path
            self._show_folder()

    def _save(self):
        speed = self.speeds.get(self.speed_seg.get())
        try:
            tot = float(self.tot_entry.get().strip().replace(",", ".") or 0)
            if not 0 <= tot <= 3600:
                raise ValueError
        except ValueError:
            self.error.configure(text="TOT harus angka 0 sampai 3600.")
            return
        ht = self.path_seg.get() == PATH_HT
        if tot and ht:
            try:
                fl.batas_unit_tot(tot, (speed or self.before)[0], self.link.cadangan)
            except LinkoraError as exc:
                self.error.configure(text=str(exc))
                return
        self.result = {"ht": ht, "speed": speed if speed != self.before else None, "tot": tot,
                       "klik": bool(self.klik.get()), "folder": self.folder}
        self.destroy()


# ----------------------------------------------------------------------
# Aplikasi
# ----------------------------------------------------------------------
class LinkoraChatApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        # Jangan beri nama self.state, self.size, atau self.focus: itu method milik jendela.
        self.ook_link = lk.Link()
        self.morse_link = mo.MorseLink()
        self.file_link = fl.FileLink()
        self.links = {MODE_OOK: self.ook_link, MODE_MORSE: self.morse_link,
                      MODE_FILE: self.file_link}
        self.settings = load_settings()
        self._load_file_settings()
        mode = self.settings.get("mode")
        self.mode = mode if mode in self.links else MODE_OOK
        self.link = self.links[self.mode]
        self.port_map = {}
        self.conn_state = "disconnected"
        self.connect_token = 0  # untuk membatalkan callback yang sudah basi
        self.is_loopback = False
        self.device = ""
        self.baud = int(DEFAULT_BAUD)
        self.rtt_ms = None
        self._cards_out = {}  # msg_id -> ChatItem (pesan atau file keluar)
        self._cards_in = {}  # msg_id -> ChatItem (file masuk)
        self._tx_info = {}  # msg_id -> (bagian, jumlah, percobaan)
        self._preparing = False
        self._has_messages = False
        self._ui_queue = queue.Queue()
        self._poll_job = None
        self._conn_open = True
        self._toast_job = None
        self._morse_pct = None
        self._rx_card = None  # kartu file masuk (mode Linkora FILE)
        self._ptt_job = None
        self._ptt_left = None
        self._tx_text = ""
        self._tot_asked = False  # peringatan TOT kosong cukup sekali per sesi koneksi
        self._asking = False  # dialog sebelum memancar sedang terbuka
        self._hint_text = ""
        self.s = ctk.ScalingTracker.get_widget_scaling(self)

        setup_fonts(self)
        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.geometry("1120x720")
        self.minsize(900, 600)
        self.configure(fg_color=P["black"])
        if ICON_FILE.is_file():
            try:
                self.iconbitmap(str(ICON_FILE))
            except tk.TclError:
                pass

        self._build_ui()
        self.refresh_ports(announce=False)
        self._set_state("disconnected")
        self.chat.add(ChatItem("date", text="Hari ini"))

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._poll_job = self.after(POLL_MS, self._poll)
        self.after(ANIM_MS, self._animate_air)

    def report_callback_exception(self, exc, val, tb):
        """Tampilkan error tak terduga di chat, supaya tetap terlihat di versi .exe."""
        try:
            self.add_error(f"Kesalahan internal: {val}")
        except tk.TclError:
            pass

    def px(self, value) -> int:
        return int(round(value * self.s))

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def _ghost_button(self, parent, text, command, text_color=None, **kw):
        return ctk.CTkButton(
            parent, text=text, command=command, height=kw.pop("height", 34),
            corner_radius=kw.pop("corner_radius", 17), font=(F["body"], 13),
            fg_color="transparent", border_width=1, border_color=P["line"],
            text_color=text_color or P["text"], hover_color=P["raised2"], **kw,
        )

    def _icon_button(self, parent, image, command, size=36, border=False):
        return ctk.CTkButton(
            parent, text="", image=image, command=command, width=size, height=size,
            corner_radius=size // 2, fg_color="transparent", hover_color=P["raised2"],
            border_width=1 if border else 0, border_color=P["line"],
        )

    def _divider(self, parent, row, column=0, vertical=False):
        if vertical:
            ctk.CTkFrame(parent, width=1, fg_color=P["line"], corner_radius=0).grid(
                row=row, column=column, sticky="ns")
        else:
            ctk.CTkFrame(parent, height=1, fg_color=P["line"], corner_radius=0).grid(
                row=row, column=column, sticky="ew")

    def _avatar(self, parent, size, bg):
        cv = tk.Canvas(parent, width=self.px(size), height=self.px(size), bg=bg,
                       highlightthickness=0, bd=0)
        cv.avatar_size = size
        cv.avatar_bg = bg
        return cv

    def _paint_avatar(self, cv, dot=None):
        size, s = cv.avatar_size, self.s
        cv.delete("all")
        cv.create_oval(0, 0, size * s, size * s, fill=col("teal_deep"), width=0)
        cv.create_text(size * s / 2, size * s / 2, text=PEER_INITIALS, fill=col("teal_text"),
                       font=(F["semi"], -round(size * 0.34 * s)))
        if dot:
            r, b = 6 * s, 2 * s
            cx = cy = size * s - r
            cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=dot, outline=cv.avatar_bg,
                           width=b)

    def _build_ui(self):
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.img_send = ctk_icon(icons.send, P["black"], 20)
        self.img_send_off = ctk_icon(icons.send, P["dim"], 20)
        self.img_attach = ctk_icon(icons.attach, P["muted"], 20)
        self.img_folder = ctk_icon(icons.folder, P["text"], 18)
        self.img_refresh = ctk_icon(icons.refresh, P["text"], 16)
        self.img_gear = ctk_icon(icons.gear, P["muted"], 20)

        self._build_sidebar()
        self._divider(self, 0, column=1, vertical=True)
        self._build_main()

    def _build_sidebar(self):
        side = ctk.CTkFrame(self, width=280, fg_color=P["black"], corner_radius=0)
        side.grid(row=0, column=0, sticky="ns")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(4, weight=1)

        # --- merek ---------------------------------------------------
        brand = ctk.CTkFrame(side, fg_color="transparent", height=76)
        brand.grid(row=0, column=0, sticky="ew", padx=20)
        brand.pack_propagate(False)
        logo = icons.logo(96)
        self.img_logo = ctk.CTkImage(light_image=logo, dark_image=logo, size=(38, 32))
        ctk.CTkLabel(brand, text="", image=self.img_logo, width=38).pack(side="left")
        ctk.CTkLabel(brand, text="Linkora", font=(F["brand"], 19), text_color=P["text"]).pack(
            side="left", padx=(10, 0))

        # --- kartu posko ---------------------------------------------
        peer = ctk.CTkFrame(side, fg_color=P["raised"], corner_radius=12)
        peer.grid(row=1, column=0, sticky="ew", padx=10, pady=(4, 0))
        self.peer_avatar = self._avatar(peer, 44, col("raised"))
        self.peer_avatar.grid(row=0, column=0, rowspan=2, padx=10, pady=10)
        ctk.CTkLabel(peer, text=PEER_NAME, font=(F["semi"], 15), height=20,
                     text_color=P["text"], anchor="w").grid(row=0, column=1, sticky="sw",
                                                            pady=(12, 0))
        self.peer_sub = ctk.CTkLabel(peer, text="", font=(F["body"], 13), height=18,
                                     text_color=P["muted"], anchor="w")
        self.peer_sub.grid(row=1, column=1, sticky="nw", pady=(0, 12))

        # --- koneksi --------------------------------------------------
        self.conn_box = ctk.CTkFrame(side, fg_color=P["black"], corner_radius=12,
                                     border_width=1, border_color=P["line"])
        self.conn_box.grid(row=2, column=0, sticky="ew", padx=10, pady=(16, 0))

        self.conn_summary = ctk.CTkFrame(self.conn_box, fg_color="transparent")
        self.conn_title = ctk.CTkLabel(self.conn_summary, text="", font=(F["semi"], 14),
                                       height=20, anchor="w", text_color=P["text"])
        self.conn_title.pack(fill="x")
        self.conn_detail = ctk.CTkLabel(self.conn_summary, text="", font=(F["body"], 13),
                                        anchor="w", justify="left", wraplength=220,
                                        text_color=P["muted"])
        self.conn_detail.pack(fill="x")
        row = ctk.CTkFrame(self.conn_summary, fg_color="transparent")
        row.pack(fill="x", pady=(10, 0))
        row.grid_columnconfigure((0, 1), weight=1)
        self._ghost_button(row, "Ganti port", self._change_port, width=0).grid(
            row=0, column=0, sticky="ew", padx=(0, 4))
        self._ghost_button(row, "Putuskan", self.toggle_connection, text_color=P["error"],
                           width=0).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        self.conn_form = ctk.CTkFrame(self.conn_box, fg_color="transparent")
        self.conn_form.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self.conn_form, text="Mode firmware", font=(F["body"], 13), height=18,
                     text_color=P["muted"], anchor="w").grid(row=0, column=0, columnspan=2,
                                                             sticky="w")
        self.mode_seg = ctk.CTkOptionMenu(
            self.conn_form, values=list(MODE_LABELS), command=self._on_mode_change, height=36,
            corner_radius=18, font=(F["body"], 13), dropdown_font=(F["body"], 13),
            fg_color=P["raised"], button_color=P["raised2"], button_hover_color=P["line"],
            text_color=P["text"], dropdown_fg_color=P["raised"],
            dropdown_hover_color=P["teal_deep"], dropdown_text_color=P["text"],
        )
        self.mode_seg.set(next(k for k, v in MODE_LABELS.items() if v == self.mode))
        self.mode_seg.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 12))
        ctk.CTkLabel(self.conn_form, text="Port Arduino", font=(F["body"], 13), height=18,
                     text_color=P["muted"], anchor="w").grid(row=2, column=0, columnspan=2,
                                                             sticky="w")
        self.port_combo = ctk.CTkComboBox(
            self.conn_form, values=[""], state="readonly", height=36, corner_radius=18,
            font=(F["body"], 13), dropdown_font=(F["body"], 13), border_width=1,
            border_color=P["line"], button_color=P["raised2"], button_hover_color=P["line"],
            fg_color=P["raised"], text_color=P["text"], dropdown_fg_color=P["raised"],
            dropdown_hover_color=P["teal_deep"], dropdown_text_color=P["text"],
        )
        self.port_combo.grid(row=3, column=0, sticky="ew", pady=(6, 12))
        self.refresh_btn = self._icon_button(self.conn_form, self.img_refresh, self.refresh_ports,
                                             border=True)
        self.refresh_btn.grid(row=3, column=1, padx=(6, 0), pady=(6, 12))
        ctk.CTkLabel(self.conn_form, text="Kecepatan (baud)", font=(F["body"], 13), height=18,
                     text_color=P["muted"], anchor="w").grid(row=4, column=0, columnspan=2,
                                                             sticky="w")
        self.baud_menu = ctk.CTkOptionMenu(
            self.conn_form, values=BAUD_RATES, height=36, corner_radius=18,
            font=(F["body"], 13), dropdown_font=(F["body"], 13), fg_color=P["raised"],
            button_color=P["raised2"], button_hover_color=P["line"], text_color=P["text"],
            dropdown_fg_color=P["raised"], dropdown_hover_color=P["teal_deep"],
            dropdown_text_color=P["text"],
        )
        self.baud_menu.set(DEFAULT_BAUD)
        self.baud_menu.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(6, 14))
        self.connect_btn = ctk.CTkButton(
            self.conn_form, text="Hubungkan", command=self.toggle_connection, height=40,
            corner_radius=20, font=(F["semi"], 14), fg_color=P["teal"],
            hover_color=P["teal_hover"], text_color=P["black"],
        )
        self.connect_btn.grid(row=6, column=0, columnspan=2, sticky="ew")

        # --- panel perintah (mode Morse dan Linkora FILE) ---------------
        self._build_morse_panel(side)

        # --- bawah ----------------------------------------------------
        self.side_hint = ctk.CTkLabel(
            side, text="", font=(F["body"], 13), text_color=P["muted"], wraplength=240,
            justify="left", anchor="w",
        )
        self.side_hint.grid(row=5, column=0, sticky="ew", padx=20, pady=(0, 14))
        self._divider(side, 6)
        self.folder_btn = ctk.CTkButton(
            side, text="Buka folder file diterima", image=self.img_folder, compound="left",
            anchor="w", command=self._open_receive_folder, height=42, corner_radius=10,
            font=(F["body"], 14), fg_color="transparent", hover_color=P["raised"],
            text_color=P["text"],
        )
        self.folder_btn.grid(row=7, column=0, sticky="ew", padx=10, pady=10)

    def _build_morse_panel(self, side):
        """Tombol perintah Uno + log balasannya, supaya tidak perlu Serial Monitor.
        Dipakai mode Morse dan Linkora FILE (perintahnya hampir sama)."""
        panel = ctk.CTkFrame(side, fg_color=P["black"], corner_radius=12, border_width=1,
                             border_color=P["line"])
        panel.grid(row=4, column=0, sticky="nsew", padx=10, pady=(12, 12))
        panel.grid_columnconfigure((0, 1), weight=1)
        panel.grid_rowconfigure(4, weight=1)
        self.morse_panel = panel
        self.panel_title = ctk.CTkLabel(panel, text="Panel Morse", font=(F["semi"], 14),
                                        height=20, anchor="w", text_color=P["text"])
        self.panel_title.grid(row=0, column=0, columnspan=2, sticky="ew", padx=14, pady=(12, 6))
        self.morse_widgets = []
        for i, cmd in enumerate(("!info", "!lihat", "!nada", "!kal")):
            btn = self._ghost_button(panel, cmd, lambda c=cmd: self._send_command(c),
                                     width=0, height=30, corner_radius=15)
            left = i % 2 == 0
            btn.grid(row=1 + i // 2, column=i % 2, sticky="ew", pady=3,
                     padx=(14, 4) if left else (4, 14))
            self.morse_widgets.append(btn)

        self.cmd_combo = ctk.CTkComboBox(
            panel, values=["!ambang ", "!unit ", "!tahan ", "!mode ", "!ulang "], height=32,
            corner_radius=16, font=(F["body"], 13), dropdown_font=(F["body"], 13),
            border_width=1, border_color=P["line"], button_color=P["raised2"],
            button_hover_color=P["line"], fg_color=P["raised"], text_color=P["text"],
            dropdown_fg_color=P["raised"], dropdown_hover_color=P["teal_deep"],
            dropdown_text_color=P["text"],
        )
        self.cmd_combo.set("")
        self.cmd_combo.grid(row=3, column=0, columnspan=2, sticky="ew", padx=14, pady=(6, 8))
        self.cmd_combo.bind("<Return>", lambda _e: self._send_command_entry())
        Tooltip(self.cmd_combo, lambda: "Pilih perintah, ketik angkanya, lalu Enter "
                                        "(contoh: !ambang 40, !unit 250, !tahan 120)")
        self.morse_widgets.append(self.cmd_combo)

        self.morse_log = ctk.CTkTextbox(
            panel, height=90, font=("Consolas", 11), fg_color=P["raised"], text_color=P["muted"],
            corner_radius=8, border_width=0, wrap="word", activate_scrollbars=True,
        )
        self.morse_log.grid(row=4, column=0, columnspan=2, sticky="nsew", padx=14, pady=(0, 12))
        self.morse_log.configure(state="disabled")

        # Setelan pancar Linkora FILE: jalur, TOT, kecepatan, tunggu klik, folder hasil. Sengaja di
        # luar panel: panel menyusut kalau jendela pendek, tombol ini harus selalu terlihat.
        self.tx_btn = self._ghost_button(side, "", self._open_file_settings, width=0, height=34,
                                         text_color=P["teal_text"])
        self.tx_btn.grid(row=3, column=0, sticky="ew", padx=10, pady=(10, 0))

    def _build_main(self):
        main = ctk.CTkFrame(self, fg_color=P["black"], corner_radius=0)
        main.grid(row=0, column=2, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(4, weight=1)

        # --- header ---------------------------------------------------
        header = ctk.CTkFrame(main, fg_color=P["black"], corner_radius=0, height=76)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.grid_rowconfigure((0, 1), weight=1)
        header.grid_columnconfigure(1, weight=1)
        self.head_avatar = self._avatar(header, 40, col("black"))
        self.head_avatar.grid(row=0, column=0, rowspan=2, padx=(24, 12))
        ctk.CTkLabel(header, text=PEER_NAME, font=(F["semi"], 16), height=20,
                     text_color=P["text"], anchor="w").grid(row=0, column=1, sticky="sw")
        self.head_sub = ctk.CTkLabel(header, text="", font=(F["body"], 13), height=18,
                                     text_color=P["muted"], anchor="w")
        self.head_sub.grid(row=1, column=1, sticky="nw")
        self._icon_button(header, self.img_gear, self._toggle_settings, size=40).grid(
            row=0, column=2, rowspan=2, padx=(0, 16))
        self._divider(main, 1)

        # --- pita sinyal ----------------------------------------------
        self.signal = SignalStrip(main)
        self.signal.grid(row=2, column=0, sticky="ew")
        self._divider(main, 3)

        # --- area chat ------------------------------------------------
        wrap = ctk.CTkFrame(main, fg_color=P["black"], corner_radius=0)
        wrap.grid(row=4, column=0, sticky="nsew")
        self._build_ptt_banner(wrap)
        self.chat = ChatView(wrap)
        self.chat.pack(fill="both", expand=True)
        self._build_empty(wrap)
        self.toast = ctk.CTkFrame(wrap, fg_color=P["raised"], corner_radius=12, border_width=1,
                                  border_color=P["warn"])
        self.toast_label = ctk.CTkLabel(self.toast, text="", font=(F["body"], 13),
                                        text_color=P["warn"], wraplength=520, justify="left")
        self.toast_label.pack(padx=16, pady=10)
        self.toast.bind("<Button-1>", lambda _e: self._hide_toast())
        self.toast_label.bind("<Button-1>", lambda _e: self._hide_toast())
        self._divider(main, 5)

        # --- kolom ketik ----------------------------------------------
        bar = ctk.CTkFrame(main, fg_color=P["black"], corner_radius=0)
        bar.grid(row=6, column=0, sticky="ew")
        bar.grid_columnconfigure(0, weight=1)
        pill = ctk.CTkFrame(bar, fg_color=P["raised"], corner_radius=24, height=48)
        pill.grid(row=0, column=0, sticky="ew", padx=(16, 10), pady=12)
        pill.grid_columnconfigure(1, weight=1)

        self.attach_btn = self._icon_button(pill, self.img_attach, self._open_attach_menu, size=38)
        self.attach_btn.grid(row=0, column=0, padx=(6, 2), pady=5)
        Tooltip(self.attach_btn, lambda: {MODE_MORSE: MORSE_ATTACH_TIP,
                                          MODE_FILE: FILE_ATTACH_TIP}.get(self.mode, ""))
        self.attach_menu = tk.Menu(
            self, tearoff=0, bg=P["raised"], fg=P["text"], activebackground=P["teal_deep"],
            activeforeground=P["text"], bd=0, font=(F["body"], 10),
        )
        self.attach_menu.add_command(label="Kirim gambar", command=self.choose_image)
        self.attach_menu.add_command(label="Kirim file", command=self.choose_file)

        self.entry = ctk.CTkEntry(
            pill, placeholder_text=f"Tulis pesan untuk {PEER_NAME}", height=36,
            font=(F["body"], 15), border_width=0, fg_color=P["raised"], text_color=P["text"],
            placeholder_text_color=P["muted"],
        )
        self.entry.grid(row=0, column=1, sticky="ew", padx=4)
        self.entry.bind("<Return>", self.send_message)
        self.entry.bind("<KeyRelease>", self._update_counter)
        self.counter_label = ctk.CTkLabel(pill, text="", font=(F["body"], 12),
                                          text_color=P["muted"])
        self.counter_label.grid(row=0, column=2, padx=(0, 16))
        self._update_counter()

        self.send_btn = ctk.CTkButton(
            bar, text="", image=self.img_send, command=self.send_message, width=48, height=48,
            corner_radius=24, fg_color=P["teal"], hover_color=P["teal_hover"],
        )
        self.send_btn.grid(row=0, column=1, padx=(0, 16), pady=12)

        self._paint_avatars()

    def _build_ptt_banner(self, parent):
        """Aba-aba PTT besar di atas chat (mode Linkora FILE). Muncul hanya saat diperlukan."""
        self.ptt = ctk.CTkFrame(parent, fg_color=P["teal"], corner_radius=0)
        self.ptt_title = ctk.CTkLabel(self.ptt, text="", font=(F["semi"], 30), height=38)
        self.ptt_title.pack(pady=(14, 0))
        self.ptt_sub = ctk.CTkLabel(self.ptt, text="", font=(F["body"], 15), height=22)
        self.ptt_sub.pack(pady=(0, 14))
        self.ptt_click = ctk.CTkButton(
            self.ptt, text="PTT sudah ditekan, mulai", height=40, corner_radius=20,
            font=(F["semi"], 14), fg_color=P["black"], hover_color=P["raised2"],
            text_color=P["teal_text"], command=self.file_link.ptt_siap,
        )

    def _build_empty(self, parent):
        """Tampilan kosong di tengah chat, sampai pesan pertama muncul."""
        self.empty = ctk.CTkFrame(parent, fg_color=P["black"], corner_radius=0)
        circle = ctk.CTkFrame(self.empty, width=128, height=128, corner_radius=64,
                              fg_color=P["raised"])
        circle.pack()
        circle.pack_propagate(False)
        logo = icons.logo(160)
        self.img_logo_big = ctk.CTkImage(light_image=logo, dark_image=logo, size=(96, 80))
        ctk.CTkLabel(circle, text="", image=self.img_logo_big).place(relx=0.5, rely=0.5,
                                                                      anchor="center")
        self.empty_title = ctk.CTkLabel(self.empty, text="", font=(F["semi"], 22),
                                        text_color=P["text"])
        self.empty_title.pack(pady=(18, 6))
        self.empty_text = ctk.CTkLabel(self.empty, text="", font=(F["body"], 14),
                                       text_color=P["muted"], wraplength=420, justify="center")
        self.empty_text.pack()

    def _update_empty(self):
        if self._has_messages:
            self.empty.place_forget()
            return
        if self.conn_state in CAN_SEND_STATES and self.mode == MODE_MORSE:
            self.empty_title.configure(text="Belum ada pesan")
            self.empty_text.configure(
                text="Mode Morse: tulis pesan pendek (maks 60 karakter) lalu tekan tombol "
                     "pancarkan. Huruf yang dipancarkan: A-Z, 0-9, spasi, dan . , ? ! - /")
        elif self.conn_state in CAN_SEND_STATES and self.mode == MODE_FILE:
            self.empty_title.configure(text="Belum ada pesan")
            self.empty_text.configure(
                text="Mode Linkora FILE: tulis pesan bebas, atau kirim file kecil lewat tombol "
                     "klip kertas. " + ("Ikuti aba-aba TEKAN dan LEPAS PTT yang muncul di sini."
                                        if self.file_link.pakai_ht else
                                        "Jalur Tanpa HT: tempelkan buzzer ke mic posko seberang."))
        elif self.conn_state in CAN_SEND_STATES:
            self.empty_title.configure(text="Belum ada pesan")
            self.empty_text.configure(
                text="Tulis pesan di bawah lalu tekan tombol pancarkan. "
                     "Setiap 48 byte butuh sekitar 9 detik di udara.")
        else:
            self.empty_title.configure(text="Hubungkan radio untuk mulai")
            self.empty_text.configure(
                text="Pilih port Arduino di panel kiri, lalu tekan Hubungkan. Belum ada "
                     "Arduino? Pilih Mode uji untuk mencoba tanpa radio.")
        self.empty.place(relx=0.5, rely=0.5, anchor="center")

    def _paint_avatars(self):
        if self.conn_state == "noreply":
            dot = col("warn")
        elif self.conn_state in ACTIVE_STATES:
            dot = col("teal")
        else:
            dot = col("dim")
        self._paint_avatar(self.peer_avatar, dot)
        self._paint_avatar(self.head_avatar)

    def _animate_air(self):
        try:
            self.signal.tick()
        except tk.TclError:
            return
        self.after(ANIM_MS, self._animate_air)

    def _toggle_settings(self, show=None):
        """Tombol gerigi: tampilkan/sembunyikan kartu koneksi di sidebar."""
        self._conn_open = (not self._conn_open) if show is None else show
        if self._conn_open:
            self.conn_box.grid()
        else:
            self.conn_box.grid_remove()

    def _show_conn_form(self, form: bool):
        if form:
            self.conn_summary.pack_forget()
            self.conn_form.pack(fill="x", padx=14, pady=14)
        else:
            self.conn_form.pack_forget()
            self.conn_summary.pack(fill="x", padx=14, pady=14)

    def _open_attach_menu(self):
        if not self._can_attach():
            return
        x = self.attach_btn.winfo_rootx()
        y = self.attach_btn.winfo_rooty() - self.px(60)
        try:
            self.attach_menu.tk_popup(x, y)
        finally:
            self.attach_menu.grab_release()

    # ------------------------------------------------------------------
    # Mode Morse dan Linkora FILE (firmware teks per baris)
    # ------------------------------------------------------------------
    def _on_mode_change(self, label):
        mode = MODE_LABELS.get(label, MODE_OOK)
        if self.conn_state in ACTIVE_STATES:
            # Seharusnya tidak terjadi (tombol nonaktif saat terhubung); kembalikan pilihan.
            self.mode_seg.set(next(k for k, v in MODE_LABELS.items() if v == self.mode))
            return
        self.mode = mode
        self.link = self.links[mode]
        self.settings["mode"] = mode
        save_settings(self.settings)
        self._apply_mode_ui()

    def _apply_mode_ui(self):
        morse = self.mode == MODE_MORSE
        is_file = self.mode == MODE_FILE
        if self.mode in LINE_MODES:
            self.morse_panel.grid()
        else:
            self.morse_panel.grid_remove()
        if morse:
            self.folder_btn.grid_remove()
        else:
            self.folder_btn.grid()
        self.panel_title.configure(text="Panel Linkora FILE" if is_file else "Panel Morse")
        self.cmd_combo.configure(values=["!ambang ", "!unit ", "!tahan ", "!mode ",
                                         "!frek " if is_file else "!ulang "])
        if is_file:
            self.tx_btn.grid()
        else:
            self.tx_btn.grid_remove()
            self._hide_ptt()
        self.attach_menu.entryconfigure(
            0, state="disabled" if is_file else "normal",
            label="Kirim gambar (terlalu lama lewat Morse)" if is_file else "Kirim gambar")
        can_send = self.conn_state in CAN_SEND_STATES
        # Kartu koneksi yang terbuka memakan tempat; perkiraan waktu belum dibutuhkan saat itu.
        if is_file and not can_send:
            self.side_hint.grid_remove()
        else:
            self.side_hint.grid()
        for widget in self.morse_widgets:
            widget.configure(state="normal" if can_send else "disabled")
        self.attach_btn.configure(state="normal" if can_send and not morse else "disabled")
        self.mode_seg.configure(state="disabled" if self.conn_state in ACTIVE_STATES
                                else "normal")
        self._update_counter()
        self._update_hint()
        self._update_empty()

    def _update_hint(self):
        if self.mode == MODE_MORSE:
            secs = mo.transmit_seconds("HALO POSKO", self.morse_link.unit_ms,
                                       self.morse_link.repeat)
            text = (f"Morse, unit {self.morse_link.unit_ms} ms: \"HALO POSKO\" butuh "
                    f"sekitar {round(secs)} detik. Tanpa ACK, jadi \"Dipancarkan\" belum "
                    "tentu diterima.")
        elif self.mode == MODE_FILE:
            link = self.file_link
            if link.pakai_ht:
                path = f"HT, TOT {link.tot_detik:g} s" if link.tot_detik else "HT, TOT kosong"
            else:
                path = "Tanpa HT"
            speed = f"unit {link.unit_ms}/{link.tahan_ms}"
            if self._tx_text != path + speed:
                self._tx_text = path + speed
                self.tx_btn.configure(text=f"Setelan: {path}")
                self._update_counter()  # perkiraan waktu ikut jalur, TOT, dan kecepatan
            try:
                secs = link.plan_chat("halo").seconds
                text = (f"Linkora FILE, {speed}: \"halo\" butuh sekitar {round(secs)} detik. "
                        "Tanpa ACK, jadi \"Dipancarkan\" belum tentu diterima.")
            except LinkoraError as exc:
                text = str(exc)
        else:
            text = "Setiap 48 byte butuh sekitar 9 detik di udara. Teks pendek lebih cepat sampai."
        if text != self._hint_text:
            self._hint_text = text
            self.side_hint.configure(text=text)

    def _log(self, line: str):
        box = self.morse_log
        box.configure(state="normal")
        box.insert("end", line + "\n")
        lines = int(box.index("end-1c").split(".")[0])
        if lines > LOG_MAX_LINES:
            box.delete("1.0", f"{lines - LOG_MAX_LINES}.0")
        box.configure(state="disabled")
        box.see("end")

    def _send_command(self, command: str):
        if self.conn_state not in CAN_SEND_STATES:
            self.add_error("Belum terhubung ke Arduino.")
            return False
        try:
            self.link.send_command(command)
        except LinkoraError as exc:
            self.add_error(str(exc))
            return False
        self._log("> " + " ".join(command.split()))
        return True

    def _send_command_entry(self):
        command = self.cmd_combo.get().strip()
        if command and self._send_command(command):
            self.cmd_combo.set("")

    def _toast(self, text: str, color: str = "warn"):
        if self._toast_job is not None:
            self.after_cancel(self._toast_job)
        self.toast.configure(border_color=P[color])
        self.toast_label.configure(text=text, text_color=P[color])
        self.toast.place(relx=0.5, y=self.px(12), anchor="n")
        self.toast.lift()
        self._toast_job = self.after(TOAST_MS, self._hide_toast)

    def _hide_toast(self):
        self._toast_job = None
        self.toast.place_forget()

    # --- Linkora FILE: setelan ---------------------------------------
    def _load_file_settings(self):
        tot = self.settings.get("file_tot")
        if isinstance(tot, (int, float)) and 0 <= tot <= 3600:
            self.file_link.tot_detik = float(tot)
        self.file_link.pakai_ht = self.settings.get("file_ht") is not False
        self.file_link.tunggu_klik = self.settings.get("file_klik") is True
        folder = self.settings.get("file_folder")
        if isinstance(folder, str) and folder:
            self.file_link.set_folder(folder)

    def _open_file_settings(self):
        if self.file_link.busy:
            self.add_error("Tunggu pancaran selesai dulu sebelum mengubah setelan.")
            return
        online = self.conn_state in CAN_SEND_STATES and self.file_link.verified
        dialog = FileSettingsDialog(self, self.file_link, online)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        link, result = self.file_link, dialog.result
        link.pakai_ht = result["ht"]
        if not link.pakai_ht:
            self._hide_ptt()  # sisa "LEPAS PTT" dari kiriman sebelumnya
        link.tot_detik, link.tunggu_klik = result["tot"], result["klik"]
        link.set_folder(result["folder"])
        self.settings.update(file_ht=result["ht"], file_tot=result["tot"], file_klik=result["klik"],
                             file_folder=result["folder"])
        save_settings(self.settings)
        if result["speed"]:
            unit, tahan = result["speed"]
            try:
                link.set_speed(unit, tahan)
                self.add_system(f"Kecepatan diubah ke unit {unit}, tahan {tahan}. Samakan juga di "
                                "posko seberang. Nilai semula dikembalikan saat koneksi diputus.")
            except LinkoraError as exc:
                self.add_error(str(exc))
        self._update_hint()
        self._update_counter()
        self._update_empty()

    def _ready_to_transmit(self) -> bool:
        """Peringatan TOT kosong di jalur Lewat HT. False = jangan memancar dulu."""
        link = self.file_link
        if not link.pakai_ht or link.tot_detik > 0 or self._tot_asked:
            return True
        answer = self._ask("TOT belum diisi", [
            "TOT HT belum diisi. HT bisa berhenti memancar di tengah pengiriman. Lanjut?",
        ], [("Isi TOT", "isi"), ("Lanjut", "lanjut")])
        if answer == "isi":
            self._open_file_settings()
            return not link.pakai_ht or link.tot_detik > 0
        if answer == "lanjut":
            self._tot_asked = True
        return answer == "lanjut"

    def _ask(self, title, lines, choices):
        """ConfirmDialog yang tidak bisa terbuka dobel (misalnya Enter ditekan dua kali)."""
        if self._asking:
            return None
        self._asking = True
        try:
            dialog = ConfirmDialog(self, title, lines, choices)
            self.wait_window(dialog)
            return dialog.result
        finally:
            self._asking = False

    # --- Linkora FILE: aba-aba PTT -------------------------------------
    def _beep(self):
        if winsound is not None:
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        else:
            self.bell()

    def _show_ptt(self, title, sub, bg, fg, click=False):
        if self._ptt_job is not None:
            self.after_cancel(self._ptt_job)
            self._ptt_job = None
        self.ptt.configure(fg_color=P[bg])
        self.ptt_title.configure(text=title, text_color=P[fg])
        self.ptt_sub.configure(text=sub, text_color=P[fg])
        if click:
            self.ptt_click.pack(pady=(0, 14))
        else:
            self.ptt_click.pack_forget()
        self.ptt.pack(fill="x", side="top", before=self.chat)

    def _show_ptt_release(self, sub):
        self._show_ptt("LEPAS PTT", sub, "warn", "black")
        self._beep()

    def _hide_ptt(self):
        if self._ptt_job is not None:
            self.after_cancel(self._ptt_job)
            self._ptt_job = None
        self.ptt.pack_forget()

    def _tick_file(self):
        """Hitung mundur PTT dan kemajuan jejak bit."""
        link = self.file_link
        left = link.hitung_mundur()
        shown = None if left is None or link.tunggu_klik else math.ceil(left)
        if shown is not None and shown != self._ptt_left:
            self.ptt_sub.configure(text=f"Bunyi mulai {shown} detik lagi")
        self._ptt_left = shown
        prog = link.progress()
        if prog is None:
            self._morse_pct = None
            return
        msg_id, frac, secs = prog
        card = self._cards_out.get(msg_id)
        pct = int(frac * 100)
        if card is None or not card.active or (msg_id, pct) == self._morse_pct:
            return
        self._morse_pct = (msg_id, pct)
        card.lit = frac
        card.left_s = secs
        if card.sweep:
            card.set_status(f"Memancarkan ({card.blok}) {pct}%", C_MUTED)
        self._update_txbar()

    # --- Linkora FILE: event --------------------------------------------
    def _handle_file_event(self, event) -> bool:
        """Event dari filelink.py. False kalau bukan event Linkora FILE."""
        if isinstance(event, fl.FileReady):
            self._on_file_ready(event)
        elif isinstance(event, fl.PttTekan):
            click = event.detik == 0
            self._show_ptt(
                "TEKAN & TAHAN PTT",
                f"Blok {event.label}: tekan PTT, lalu klik tombol di bawah" if click
                else f"Bunyi mulai {math.ceil(event.detik)} detik lagi",
                "teal", "black", click)
            self._beep()
            card = self._cards_out.get(event.msg_id)
            if card is not None:
                card.sweep = False
                card.set_status("Menunggu PTT ditekan", C_MUTED)
        elif isinstance(event, fl.PttLepas):
            self._show_ptt_release("Pancaran berakhir" if event.selesai
                                   else "Sebentar saja, supaya hitungan TOT direset")
            card = self._cards_out.get(event.msg_id)
            if event.selesai:
                self._ptt_job = self.after(PTT_HIDE_MS, self._hide_ptt)
            elif card is not None:
                card.sweep = False
                card.set_status(f"Jeda PTT, {card.blok} selesai", C_MUTED)
        elif isinstance(event, fl.BlokMulai):
            if self.file_link.ptt_ditekan:
                self._show_ptt("TAHAN PTT", f"Memancarkan blok {event.label}", "teal_deep",
                               "teal_text")
            card = self._cards_out.get(event.msg_id)
            if card is not None:
                card.blok = f"blok {event.urutan}/{event.jumlah}"
                card.sweep = True
                card.set_status(f"Memancarkan ({card.blok})", C_MUTED)
        elif isinstance(event, fl.TxSelesai):
            card = self._cards_out.get(event.msg_id)
            if card is not None:
                card.finish(f"Dipancarkan, {round(event.detik)} detik", C_OK)
                if card.kind == "file":
                    self._add_resend(card, event.msg_id)
        elif isinstance(event, fl.TxGagal):
            self._on_lf_failed(event)
        elif isinstance(event, fl.TxBatal):
            card = self._cards_out.get(event.msg_id)
            if card is not None:
                card.finish("Dibatalkan", C_WARN, full_bar=False)
                if card.kind == "file":
                    self._add_resend(card, event.msg_id)
        else:
            return self._handle_file_incoming(event)
        return True

    def _on_lf_failed(self, event):
        card = self._cards_out.get(event.msg_id)
        if card is not None:
            card.finish("Gagal dipancarkan", C_ERROR, full_bar=False)
            if card.kind == "file":
                self._add_resend(card, event.msg_id)
            else:
                text = card.text
                card.add_button("Pancarkan ulang", lambda: self._resend(card, text))
        self.add_error(event.alasan)

    def _on_file_ready(self, event):
        if self.conn_state not in ("checking", "noreply"):
            return
        self._set_state("connected")
        link = self.file_link
        who = "Uno tiruan (mode uji)" if self.is_loopback else "Firmware linkora_file"
        self.add_system(f"{who} {event.version} terdeteksi: unit {link.unit_ms}, "
                        f"tahan {link.tahan_ms}, mode {link.mode}, ambang {link.ambang}.")
        if link.tahan_ms > link.unit_ms - 40:
            self.add_error(f"tahan {link.tahan_ms} terlalu besar untuk unit {link.unit_ms}. Pilih "
                           "kecepatan Aman atau Normal di setelan panel.")
        safe = fl.SPEEDS["Aman"][0]
        if link.pakai_ht and link.unit_ms != safe and not self.is_loopback:
            text = (f"Uno masih memakai unit {link.unit_ms}, bukan {safe}. Kalau itu sisa uji "
                    "Tanpa HT, pilih kecepatan Aman di Setelan sebelum memancar lewat HT.")
            self.add_system(text)
            self._toast(text)

    def _file_sender(self) -> str:
        return "Mode uji (pantulan)" if self.is_loopback else PEER_NAME

    def _file_card_in(self):
        """Kartu file masuk yang sedang berjalan (dibuat kalau belum ada)."""
        if self._rx_card is None or self._rx_card.removed:
            self._rx_card = self._add_card(False, self._file_sender(), "File masuk", 0)
            self._rx_card.size_text = "menunggu info blok 1"
            self._cards_in["linkora_file"] = self._rx_card
        return self._rx_card

    def _handle_file_incoming(self, event) -> bool:
        if isinstance(event, fl.ChatMasuk):
            text = clean_incoming_text(event.teks)
            self.add_message("in", self._file_sender(), text, bits=fl.chat_bits(event.teks))
        elif isinstance(event, fl.ChatBersambung):
            self._toast("Pesan panjang sedang masuk, menunggu bagian berikutnya.", "teal_text")
        elif isinstance(event, fl.Ulang):
            self._log(f"[ULANG] {event.keterangan}")
            if "chat" in event.keterangan:
                self.add_system("Pesan yang sama persis masuk lagi, dianggap kiriman ulang.")
        elif isinstance(event, fl.SimpanGagal):
            self.add_error(event.alasan)
        elif isinstance(event, fl.SetelanKembali):
            if event.pasti:
                self.add_system(f"Setelan Uno dikembalikan: unit {event.unit}, tahan {event.tahan}.")
            else:
                self.add_error(f"Setelan Uno belum pasti kembali ke unit {event.unit}, tahan "
                               f"{event.tahan}. Cek dengan !info setelah terhubung lagi.")
        elif isinstance(event, fl.FileInfo):
            card = self._file_card_in()
            card.name = f"File {event.ext}" if event.ext else "File masuk"
            card.size_text = f"mode {event.mode}, {event.jumlah} blok"
            card.set_status("Menerima...", C_MUTED)
        elif isinstance(event, fl.BlokOk):
            self._on_block_ok(event)
        elif isinstance(event, fl.BlokRusak):
            self._log(f"[RUSAK] {event.alasan}")
            if event.derau:
                return True  # bunyi "bip" HT saat PTT ditekan/dilepas
            kurang = self.file_link.blok_kurang()
            if self._rx_card is not None and self._rx_card.active and kurang:
                self._show_missing(self._rx_card, kurang)
            self.add_system(f"Ada blok rusak: {event.alasan}. Minta pengirim tekan "
                            f"\"{RESEND_LABEL}\" di kartu filenya, atau kirim ulang pesannya.")
        elif isinstance(event, fl.FileSelesai):
            self._finish_rx(event)
        elif isinstance(event, fl.FileSebagian):
            card, self._rx_card = self._file_card_in(), None
            card.name, card.size_text = Path(event.path).name, "belum lengkap"
            blok = ", ".join(map(str, event.kurang))
            card.finish(f"Disimpan sebagian, kurang blok {blok}", C_WARN, full_bar=False)
            card.add_button("Buka folder", self._open_receive_folder)
        else:
            return False
        return True

    def _on_block_ok(self, event):
        self._log(f"[OK] blok {event.nomor}/{event.total or '?'}")
        card = self._file_card_in()
        kurang = self.file_link.blok_kurang()
        if event.total:
            card.lit = 1 - len(kurang) / event.total
        terlewat = [n for n in kurang if n < event.nomor]
        if terlewat:
            self._show_missing(card, terlewat)
        else:
            card.set_status(f"Blok {event.nomor} dari {event.total or '?'} masuk", C_MUTED)

    def _show_missing(self, card, kurang):
        daftar = ", ".join(map(str, kurang[:8])) + ("..." if len(kurang) > 8 else "")
        card.set_status(f"Kurang blok {daftar}, minta kirim ulang", C_WARN)

    def _finish_rx(self, event):
        card, self._rx_card = self._file_card_in(), None
        path = Path(event.path)
        card.name, card.size, card.size_text = path.name, event.byte, ""
        if media.is_risky(path.name):
            card.finish("Tersimpan. Hati-hati, file ini bisa menjalankan program", C_WARN)
        else:
            card.finish("Tersimpan, CRC semua blok cocok", C_OK)
        card.add_button("Buka folder", self._open_receive_folder)
        self._scroll_bottom()

    # --- Linkora FILE: kirim ---------------------------------------------
    def _send_file_chat(self, text: str) -> bool:
        try:
            self.file_link.plan_chat(text)  # teks yang tidak bisa dikirim ditolak sebelum ditanya
            if self._asking or not self._ready_to_transmit():
                return False
            seconds = self.file_link.plan_chat(text).seconds
            if seconds > LONG_CHAT_S and not self._ask("Pesan panjang", [
                f"Pesan ini butuh {short_time(seconds)} di udara. Pancarkan?",
            ], [("Pancarkan", True)]):
                return False
            msg_id, plan = self.file_link.send_text(text)
        except LinkoraError as exc:
            self.add_error(str(exc))
            return False
        item = self.add_message("out", "", plan.text,
                                bits=fl.keying_bits(b for _, b in plan.blocks))
        item.left_s = plan.seconds
        item.actions.append(("Batal", lambda: self.file_link.cancel(msg_id)))
        item.set_status(f"Antre, {media.human_time(plan.seconds)}")
        self._cards_out[msg_id] = item
        self._update_txbar()
        return True

    def _confirm_lf_file(self, name: str, data: bytes):
        """Dialog sebelum memancarkan file di mode Linkora FILE."""
        link = self.file_link
        if not self._ready_to_transmit():
            return
        try:
            plan = link.plan_file(name, data)
        except LinkoraError as exc:
            self.add_error(str(exc))
            return
        lines = [
            f"File: {name}",
            f"Ukuran: {media.human_size(len(data))}",
            f"Mode: {plan.mode_name}, {plan.count} blok",
            f"Perkiraan waktu: {media.human_time(plan.seconds)}",
        ]
        if link.tot_aktif:
            lines.append(f"TOT {link.tot_detik:g} detik: PTT ditekan {len(plan.blocks)} kali, "
                         "ikuti aba-aba di layar.")
        if plan.seconds > LONG_SEND_S:
            lines.append("PERINGATAN: lebih dari 5 menit. Yakin mau dipancarkan?")
        choices = [("Pancarkan", plan)]
        if not plan.sends_name:
            try:
                named = link.plan_file(name, data, kirim_nama=True)
                choices.append((f"Pancarkan, nama asli ikut ({media.human_time(named.seconds)})",
                                named))
            except LinkoraError:
                pass  # nama terlalu panjang untuk TOT: pilihan ini tidak ditawarkan
        dialog = ConfirmDialog(self, "Pancarkan file", lines, choices)
        self.wait_window(dialog)
        if dialog.result is not None:
            self._start_lf_file(dialog.result)

    def _start_lf_file(self, plan):
        try:
            msg_id = self.file_link.send_file(plan)
        except LinkoraError as exc:
            self.add_error(str(exc))
            return
        card = self._add_card(True, "", plan.name, plan.size,
                              on_cancel=lambda: self.file_link.cancel(msg_id),
                              bits=fl.keying_bits(plan.blocks[n] for n in sorted(plan.blocks)))
        card.left_s = plan.seconds
        card.set_status(f"Antre, {media.human_time(plan.seconds)}")
        self._cards_out[msg_id] = card
        self._update_txbar()

    def _add_resend(self, card, msg_id):
        card.add_button(RESEND_LABEL, lambda: self._ask_resend(card, msg_id))

    def _ask_resend(self, card, msg_id):
        dialog = ctk.CTkInputDialog(
            title=RESEND_LABEL, font=(F["body"], 14), fg_color=P["raised"],
            text_color=P["text"], button_fg_color=P["teal"], button_hover_color=P["teal_hover"],
            button_text_color=P["black"], entry_fg_color=P["black"], entry_text_color=P["text"],
            entry_border_color=P["line"],
            text="Nomor blok yang diminta penerima, pisahkan dengan koma. Contoh: 2,5",
        )
        answer = dialog.get_input()
        if not answer or not answer.strip():
            return
        try:
            nomor = [int(x) for x in answer.replace(" ", ",").split(",") if x]
        except ValueError:
            self.add_error("Isi nomor blok dengan angka, contoh: 2,5")
            return
        self._resend_blocks(card, msg_id, nomor)

    def _resend_blocks(self, card, msg_id, nomor):
        if not self._ready_to_transmit():
            return
        try:
            new_id = self.file_link.resend_blocks(msg_id, nomor)
        except LinkoraError as exc:
            self.add_error(str(exc))
            return
        # Kartu yang sama dipakai lagi dengan nomor kiriman baru.
        self._cards_out.pop(msg_id, None)
        self._cards_out[new_id] = card
        card.active, card.lit, card.blok = True, 0.0, ""
        card.actions = [("Batal", lambda: self.file_link.cancel(new_id))]
        card.set_status("Antre, kirim ulang blok " + ", ".join(map(str, sorted(set(nomor)))))
        self._update_txbar()

    # --- Morse -------------------------------------------------------------
    def _tick_morse_progress(self):
        """Nyalakan jejak bit gelembung sesuai perkiraan lama pancaran."""
        prog = self.morse_link.progress()
        if prog is None:
            self._morse_pct = None
            return
        msg_id, frac, left = prog
        card = self._cards_out.get(msg_id)
        pct = int(frac * 100)
        if card is None or not card.active or (msg_id, pct) == self._morse_pct:
            return
        self._morse_pct = (msg_id, pct)
        card.lit = frac
        card.left_s = left
        card.set_status(f"Memancarkan {pct}%", C_MUTED)
        self._update_txbar()

    def _handle_morse_event(self, event) -> bool:
        """Event dari morse.py. False kalau bukan event Morse."""
        if isinstance(event, mo.UnoLine):
            self._log(event.text)
            self._update_hint()
        elif isinstance(event, mo.MorseReady):
            if self.conn_state in ("checking", "noreply"):
                self._set_state("connected")
                who = "Uno tiruan (mode uji)" if self.is_loopback else "Firmware linkora_ht"
                self.add_system(f"{who} {event.version} terdeteksi. Siap memancarkan Morse.")
        elif isinstance(event, mo.MorseWrongFirmware):
            if self.conn_state in ACTIVE_STATES:
                self.disconnect()
                self._set_state("error")
                self.add_error(event.detail)
        elif isinstance(event, mo.MorseLost):
            self._handle_connection_lost(event.detail)
        elif isinstance(event, mo.TxStarted):
            card = self._cards_out.get(event.msg_id)
            if card is not None and card.active:
                card.sweep = True
                card.left_s = event.seconds
                card.set_status("Memancarkan...", C_MUTED)
        elif isinstance(event, mo.TxDone):
            card = self._cards_out.get(event.msg_id)
            if card is not None:
                card.finish(f"Dipancarkan, {event.ms / 1000:.1f} detik", C_OK)
        elif isinstance(event, mo.TxTimeout):
            card = self._cards_out.get(event.msg_id)
            if card is not None:
                text = card.text
                card.actions = [("Pancarkan ulang", lambda: self._resend(card, text))]
                card.finish("Tanpa balasan", C_ERROR, full_bar=False)
            self.add_error(f"Tanpa balasan dari Uno: {event.reason}")
        elif isinstance(event, mo.TextIn):
            sender = "Mode uji (pantulan)" if self.is_loopback else PEER_NAME
            self.add_message("in", sender, event.text, bits=mo.keying_bits(event.text))
            self._scroll_bottom()
        elif isinstance(event, mo.UnoWarning):
            self._toast(f"Peringatan Uno: {event.text}")
        else:
            return False
        return True

    # ------------------------------------------------------------------
    # Chat helpers (hanya dari thread GUI)
    # ------------------------------------------------------------------
    def _scroll_bottom(self):
        self.chat.scroll_bottom()

    def _mark_has_messages(self):
        if not self._has_messages:
            self._has_messages = True
            self._update_empty()

    def add_message(self, kind: str, sender: str, text: str, bits=None) -> ChatItem:
        """kind: 'out' atau 'in'. bits: isi jejak bit (bawaan: byte teks)."""
        is_out = kind == "out"
        item = ChatItem("msg", text=text, sender="" if is_out else sender, is_out=is_out,
                        bits=text.encode("utf-8") if bits is None else bits)
        if not is_out:
            item.lit = 1.0
        self._mark_has_messages()
        return self.chat.add(item)

    def _add_card(self, is_out, sender, name, size, on_cancel=None, bits=b"") -> ChatItem:
        item = ChatItem("file", sender="" if is_out else sender, is_out=is_out, name=name,
                        size=size, bits=bits or name.encode("utf-8"))
        if on_cancel is not None:
            item.actions.append(("Batal", on_cancel))
        self._mark_has_messages()
        return self.chat.add(item)

    def add_system(self, text: str):
        self.chat.add(ChatItem("note", text=text))

    def add_error(self, text: str):
        self.chat.add(ChatItem("error", text=text))

    def _peer_name(self, msg_id: int) -> str:
        base = "Loopback" if self.is_loopback else PEER_NAME
        return f"{base} (echo)" if self.link.is_echo(msg_id) else base

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------
    def _set_state(self, state: str):
        self.conn_state = state
        active = state in ACTIVE_STATES

        self.port_combo.configure(state="disabled" if active else "readonly")
        self.baud_menu.configure(state="disabled" if active else "normal")
        self.refresh_btn.configure(state="disabled" if active else "normal")
        self.connect_btn.configure(state="disabled" if active else "normal")
        self._show_conn_form(not active)
        if not active:
            self._toggle_settings(True)
        self._update_conn_text()

        can_send = state in CAN_SEND_STATES
        widget_state = "normal" if can_send else "disabled"
        self.entry.configure(state=widget_state)
        self.send_btn.configure(
            state=widget_state, image=self.img_send if can_send else self.img_send_off,
            fg_color=P["teal"] if can_send else P["raised"],
        )
        if can_send:
            self.entry.focus_set()

        self._paint_avatars()
        self._apply_mode_ui()
        self._update_txbar()

    def _update_conn_text(self):
        state = self.conn_state
        where = "mode uji" if self.is_loopback else self.device
        if self.is_loopback:
            self.conn_title.configure(text="Mode uji tanpa Arduino")
        else:
            self.conn_title.configure(text=f"{self.device}, {self.baud} baud")
        detail, color = {
            "connecting": ("Menunggu Arduino siap...", P["muted"]),
            "checking": ("Mengecek Arduino...", P["muted"]),
            "noreply": ("Port terbuka, tapi Arduino belum membalas.", P["warn"]),
        }.get(state, ("", P["muted"]))
        morse = self.mode == MODE_MORSE
        is_file = self.mode == MODE_FILE
        if morse and state == "checking":
            detail = "Mengecek firmware linkora_ht..."
        if is_file and state == "checking":
            detail = "Mengecek firmware linkora_file..."
        if state == "connected" and morse:
            version = self.morse_link.version
            detail = ("Mode Morse, Uno tiruan" if self.is_loopback
                      else f"Mode Morse, linkora_ht {version}".rstrip())
        elif state == "connected" and is_file:
            detail = ("Linkora FILE, Uno tiruan" if self.is_loopback
                      else f"Linkora FILE {self.file_link.version}".rstrip())
        elif state == "connected":
            if self.is_loopback:
                detail = "Data dipantulkan aplikasi sendiri"
            elif self.rtt_ms is not None:
                detail = f"Arduino membalas dalam {self.rtt_ms} ms"
            else:
                detail = "Arduino siap"
        self.conn_detail.configure(text=detail, text_color=color)

        head = {
            "disconnected": "Belum terhubung",
            "connecting": f"Menghubungkan ke {where}",
            "checking": f"Mengecek Arduino di {where}",
            "connected": "Mode uji tanpa Arduino" if self.is_loopback
            else f"Terhubung lewat {self.device}",
            "noreply": f"{where} terbuka, Arduino belum membalas",
            "error": "Koneksi bermasalah",
        }[state]
        self.head_sub.configure(text=head)

    def _update_txbar(self):
        """Perbarui pita sinyal dan status posko sesuai keadaan kirim/terima."""
        active = [(mid, c) for mid, c in self._cards_out.items() if c.active and not c.removed]
        incoming = [c for c in self._cards_in.values() if c.active and not c.removed]
        strip = self.signal
        peer, peer_color = "Tidak terhubung", P["muted"]

        if self.conn_state not in ACTIVE_STATES:
            strip.show("off", col("muted"), "Radio mati", "Belum terhubung")
        elif self.conn_state in ("connecting", "checking"):
            peer = "Menghubungkan..."
            strip.show("off", col("muted"), "Menyiapkan",
                       "Menunggu Arduino" if self.conn_state == "connecting"
                       else "Mengecek Arduino")
        elif active:
            msg_id, item = active[0]
            info = self._tx_info.get(msg_id)
            attempt = info[2] if info else 1
            retry = attempt >= 2
            color = col("warn") if retry else col("teal_text")
            if self.mode == MODE_MORSE:
                title = "Memancarkan" if item.sweep else "Menunggu Uno"
            elif self.mode == MODE_FILE:
                title = "Memancarkan" if item.sweep else (
                    "Menunggu PTT" if self.file_link.pakai_ht else "Menunggu Uno")
            elif self.is_loopback:
                title = "Mengirim ulang" if retry else "Mengirim"
            else:
                title = "Memancarkan ulang" if retry else "Memancarkan"
            what = "Morse" if self.mode == MODE_MORSE else (
                "File" if item.kind == "file" else "Pesan")
            sub = "ACK belum datang" if retry else f"{what} ke {PEER_NAME}"
            left = getattr(item, "left_s", None)
            right1 = f"Sisa {media.human_time(left)}" if left is not None else ""
            parts = []
            if info:
                parts.append(f"bagian {info[0]} dari {info[1]}")
                parts.append(f"percobaan {attempt} dari {MAX_RADIO_ATTEMPTS}")
            if item.blok:
                parts.append(item.blok)
            waiting = len(active) - 1
            if waiting:
                parts.append(f"{waiting} lagi mengantre")
            right2 = ", ".join(parts)
            right2 = right2[:1].upper() + right2[1:]
            strip.show("active", color, title, sub, right1, right2, item.bits_src, item.lit)
            peer, peer_color = "Mengudara", color
        elif incoming:
            item = incoming[0]
            name = fit_text(self.chat.f_meta, item.name, self.px(150))
            strip.show("active", col("teal_text"), "Menerima", name,
                       f"{int(round(item.lit * 100))}%",
                       item.size_text or media.human_size(item.size),
                       item.bits_src, item.lit)
            peer, peer_color = "Menerima", P["teal_text"]
        elif self.conn_state == "noreply":
            strip.show("idle", col("warn"), "Tanpa balasan", "Cek firmware dan baud")
            peer = "Arduino belum membalas"
        else:
            strip.show("idle", col("muted"), "Mendengar", "Siap menerima", "Antrean kosong", "")
            peer = "Mendengar"
        self.peer_sub.configure(text=peer, text_color=peer_color)

    # ------------------------------------------------------------------
    # Port
    # ------------------------------------------------------------------
    def refresh_ports(self, announce: bool = True):
        ports = tp.list_serial_ports()
        self.port_map = {f"{dev} - {desc}": dev for dev, desc, _ in ports}
        real_ports = list(self.port_map)
        self.port_map[LOOPBACK_LABEL] = tp.LOOPBACK_URL
        self.port_combo.configure(values=list(self.port_map))

        if self.port_combo.get() not in self.port_map:
            # Mode uji sengaja tidak dipilih otomatis, supaya tidak dikira Arduino sungguhan.
            choice = ""
            for dev, desc, looks_arduino in ports:
                if looks_arduino:
                    choice = f"{dev} - {desc}"
                    break
            if not choice and real_ports:
                choice = real_ports[0]
            self.port_combo.set(choice)

        if announce:
            if real_ports:
                self.add_system(f"{len(real_ports)} port serial terdeteksi.")
            else:
                self.add_system(
                    "Tidak ada port serial terdeteksi. Colok Arduino lalu cari ulang port."
                )

    # ------------------------------------------------------------------
    # Koneksi
    # ------------------------------------------------------------------
    def toggle_connection(self):
        if self.conn_state in ACTIVE_STATES:
            self.disconnect()
            self.add_system("Koneksi diputus.")
        else:
            self.connect()

    def _change_port(self):
        if self.conn_state in ACTIVE_STATES:
            self.disconnect()
            self.add_system("Koneksi diputus. Pilih port lain lalu tekan Hubungkan.")

    def connect(self):
        device = self.port_map.get(self.port_combo.get())
        if not device:
            self.add_error("Pilih port COM dulu (tekan tombol cari ulang kalau belum muncul).")
            return
        baud = int(self.baud_menu.get())
        self.is_loopback = device == tp.LOOPBACK_URL
        self.device = device
        self.baud = baud
        self.rtt_ms = None

        self.link = self.links[self.mode]
        self._rx_card = None
        self._tot_asked = False
        self._set_state("connecting")
        self.update_idletasks()
        try:
            self.link.connect(device, baud)
        except LinkoraError as exc:
            self._set_state("error")
            self.add_error(str(exc))
            return

        self.connect_token += 1
        token = self.connect_token
        if self.mode == MODE_MORSE:
            # MorseLink sendiri yang menunggu Uno siap lalu mengirim !info (lihat morse.py).
            if self.is_loopback:
                self.add_system("Mode uji Morse: Uno tiruan di aplikasi, pesan dipantulkan kembali.")
            else:
                self.add_system(f"Port {device} terbuka. Mengecek firmware linkora_ht...")
            self._set_state("checking")
            return
        if self.mode == MODE_FILE:
            # Sama seperti Morse: FileLink sendiri yang mengirim !info (lihat filelink.py).
            if self.is_loopback:
                self.add_system("Mode uji Linkora FILE: Uno tiruan mendengar bunyinya sendiri, "
                                "jadi kiriman memantul kembali.")
            else:
                self.add_system(f"Port {device} terbuka. Mengecek firmware linkora_file...")
            self._set_state("checking")
            return
        if self.is_loopback:
            self.add_system(
                "Mode uji aktif: data dipantulkan oleh aplikasi sendiri, tanpa Arduino."
            )
            self.after(100, lambda: self._on_boot_done(token, device, baud))
        else:
            self.add_system(f"Port {device} terbuka. Menunggu Arduino siap...")
            self.after(BOOT_WAIT_MS, lambda: self._on_boot_done(token, device, baud))

    def _on_boot_done(self, token: int, device: str, baud: int):
        if token != self.connect_token or self.conn_state != "connecting":
            return
        self._set_state("checking")
        try:
            self.link.send_ping()
        except LinkoraError as exc:
            self.add_error(str(exc))
            return
        self.after(PING_TIMEOUT_MS, lambda: self._on_ping_timeout(token, device, baud))

    def _on_ping_timeout(self, token: int, device: str, baud: int):
        if token != self.connect_token or self.conn_state != "checking":
            return
        self._set_state("noreply")
        self.add_error(
            f"Port {device} terbuka, tetapi Arduino tidak membalas. Pastikan firmware "
            f"linkora_tahap1 sudah di-upload dan SERIAL_BAUD-nya {baud}."
        )

    def disconnect(self):
        self.connect_token += 1
        ptt_held = self.file_link.ptt_ditekan
        self.link.disconnect()
        self._fail_active_cards("Terhenti, koneksi diputus")
        self._set_state("disconnected")
        if ptt_held:
            self._show_ptt_release("Koneksi terputus, pancaran terhenti")
            self._ptt_job = self.after(PTT_HIDE_MS, self._hide_ptt)

    def _fail_active_cards(self, text: str):
        for card in list(self._cards_out.values()) + list(self._cards_in.values()):
            if card.winfo_exists() and card.active:
                card.finish(text, C_ERROR, full_bar=False)

    def _handle_connection_lost(self, detail: str):
        if self.conn_state not in ACTIVE_STATES:
            return
        self.disconnect()
        self._set_state("error")
        self.add_error(f"Koneksi terputus: {detail}. Cek kabel USB lalu hubungkan ulang.")

    # ------------------------------------------------------------------
    # Event dari thread lain
    # ------------------------------------------------------------------
    def _poll(self):
        try:
            self._drain_ui_queue()
            self._handle_events(self.link.poll())
            if self.link is self.morse_link:
                self._tick_morse_progress()
            elif self.link is self.file_link:
                self._tick_file()
        except Exception as exc:  # pylint: disable=broad-except
            self.add_error(f"Kesalahan internal: {exc}")
        finally:
            fast = self.link is self.file_link and self.file_link.busy
            self._poll_job = self.after(FAST_POLL_MS if fast else POLL_MS, self._poll)

    def _drain_ui_queue(self):
        try:
            while True:
                self._ui_queue.get_nowait()()
        except queue.Empty:
            pass

    def _handle_events(self, events):
        # Gabungkan progress: dari satu giliran poll, hanya progress terakhir yang digambar.
        last_progress = {}
        for index, event in enumerate(events):
            if isinstance(event, (lk.SendProgress, proto.FileProgress)):
                last_progress[(type(event), event.msg_id)] = index

        changed = False
        for index, event in enumerate(events):
            if isinstance(event, (lk.SendProgress, proto.FileProgress)):
                if last_progress[(type(event), event.msg_id)] != index:
                    continue
            self._handle_event(event)
            changed = True
        if changed:
            self._update_txbar()

    def _handle_event(self, event):
        if self._handle_morse_event(event) or self._handle_file_event(event):
            return
        if isinstance(event, lk.LinkLost):
            self._handle_connection_lost(event.detail)
        elif isinstance(event, lk.PingReply):
            self._on_ping_reply(event)
        elif isinstance(event, lk.SendAttempt):
            self._on_send_attempt(event)
        elif isinstance(event, lk.SendProgress):
            self._on_send_progress(event)
        elif isinstance(event, lk.SendFinished):
            self._on_send_finished(event)
        elif isinstance(event, lk.SendCancelled):
            card = self._cards_out.get(event.msg_id)
            if card is not None:
                card.finish("Dibatalkan", C_WARN, full_bar=False)
        elif isinstance(event, lk.SendFailed):
            self._on_send_failed(event)
        elif isinstance(event, proto.TextReceived):
            self.add_message(
                "in", self._peer_name(event.msg_id), clean_incoming_text(event.text)
            )
        elif isinstance(event, proto.TextFailed):
            self.add_error(f"Pesan masuk gagal: {event.reason}")
        elif isinstance(event, proto.FileStarted):
            card = self._add_card(
                False, self._peer_name(event.msg_id), media.sanitize_filename(event.name),
                event.size,
            )
            card.set_status("Menerima...")
            self._cards_in[event.msg_id] = card
        elif isinstance(event, proto.FileProgress):
            card = self._cards_in.get(event.msg_id)
            if card is not None:
                done = math.ceil(event.received / proto.MAX_PAYLOAD)
                total = max(1, math.ceil(event.size / proto.MAX_PAYLOAD))
                card.set_progress(event.received, f"Menerima {done} dari {total} bagian")
        elif isinstance(event, proto.FileCompleted):
            self._on_file_completed(event)
        elif isinstance(event, proto.FileFailed):
            self._on_file_failed(event)

    def _on_ping_reply(self, event):
        if self.conn_state not in ("checking", "noreply"):
            return
        self.rtt_ms = event.rtt_ms
        self._set_state("connected")
        who = "Mode uji siap" if self.is_loopback else "Arduino membalas"
        self.add_system(f"{who} ({event.rtt_ms} ms). Siap memancarkan pesan.")

    def _on_send_attempt(self, event):
        self._tx_info[event.msg_id] = (event.seq + 1, event.total, event.attempt)
        card = self._cards_out.get(event.msg_id)
        if card is not None and card.active and event.attempt >= 2:
            card.set_status(
                f"Memancarkan ulang, percobaan {event.attempt} dari {MAX_RADIO_ATTEMPTS}",
                C_WARN,
            )

    def _on_send_progress(self, event):
        card = self._cards_out.get(event.msg_id)
        if card is None:
            return
        left = self._seconds(event.size - event.sent, card.kind == "file")
        card.left_s = left
        verb = "Mengirim" if self.is_loopback else "Memancarkan"
        if card.kind == "file":
            done = math.ceil(event.sent / proto.MAX_PAYLOAD)
            total = max(1, math.ceil(event.size / proto.MAX_PAYLOAD))
            card.set_progress(event.sent, f"{verb} {done} dari {total} bagian", C_MUTED)
        else:
            card.lit = event.sent / event.size if event.size else 1.0
            pct = int(round(card.lit * 100))
            card.set_status(f"{verb} {pct}%", C_MUTED)
        info = self._tx_info.get(event.msg_id)
        if info and info[2] >= 2 and card.active:
            card.set_status(f"{card.status}, percobaan {info[2]}", C_WARN)

    def _on_send_finished(self, event):
        card = self._cards_out.get(event.msg_id)
        self._tx_info.pop(event.msg_id, None)
        if card is None:
            return
        if self.is_loopback:
            # Echo bisa saja tiba lebih dulu; jangan timpa hasil yang sudah pasti.
            if not card.echo_done:
                card.finish("Terkirim (mode uji)", C_MUTED)
        else:
            # C_ACCENT = diterima posko seberang; digambar sebagai centang dua.
            card.finish(f"Diterima {PEER_NAME.lower()}", C_ACCENT)

    def _on_send_failed(self, event):
        self._tx_info.pop(event.msg_id, None)
        card = self._cards_out.get(event.msg_id)
        if card is None:
            self.add_error(f"Pesan gagal dikirim: {event.reason}")
            return
        if card.kind == "msg":
            text = card.text
            card.actions = [("Pancarkan ulang", lambda: self._resend(card, text))]
            card.finish("Gagal terkirim", C_ERROR, full_bar=False)
        else:
            card.finish("Gagal terkirim", C_ERROR, full_bar=False)
        self.add_error(event.reason)

    def _resend(self, card, text):
        if not card.actions:
            return
        card.actions = []
        card.set_status("Dipancarkan ulang di bawah", C_MUTED)
        self._send_text(text)

    def _on_file_completed(self, event):
        card = self._cards_in.get(event.msg_id)
        if card is None:
            card = self._add_card(
                False, self._peer_name(event.msg_id), media.sanitize_filename(event.name),
                len(event.data),
            )
            self._cards_in[event.msg_id] = card
        try:
            path = media.save_received(event.name, event.data)
        except LinkoraError as exc:
            card.finish(str(exc), C_ERROR, full_bar=False)
            return

        saved = "Tersimpan" if path.name == card.name else f"Tersimpan sebagai {path.name}"
        if media.is_risky(path.name):
            card.finish(f"{saved}. Hati-hati, file ini bisa menjalankan program", C_WARN)
        else:
            card.finish(f"{saved} utuh, CRC32 cocok", C_OK)
        card.add_button("Buka folder", self._open_receive_folder)

        if event.kind == proto.KIND_IMAGE:
            preview = media.make_preview(event.data)
            if preview is not None:
                card.add_preview(preview)

        out_card = self._cards_out.get(event.msg_id)
        if out_card is not None and out_card.winfo_exists():
            out_card.echo_done = True
            out_card.finish("Echo kembali utuh (mode uji)", C_OK)
        self._scroll_bottom()

    def _on_file_failed(self, event):
        card = self._cards_in.get(event.msg_id)
        if event.reason == proto.REASON_CANCELLED:
            if card is not None:
                card.finish(event.reason, C_WARN, full_bar=False)
            return

        out_card = self._cards_out.get(event.msg_id)
        if out_card is not None and out_card.winfo_exists():
            out_card.echo_done = True
            out_card.finish("Echo tidak kembali utuh", C_ERROR, full_bar=False)

        extra = f" Frame rusak yang dibuang: {self.link.bad_frames}." if self.link.bad_frames else ""
        if card is not None:
            card.finish("Gagal diterima", C_ERROR, full_bar=False)
            self.add_error(f"{card.name}: {event.reason}{extra}")
        else:
            label = media.sanitize_filename(event.name) if event.name else "file"
            self.add_error(f"File masuk ({label}) gagal: {event.reason}{extra}")

    # ------------------------------------------------------------------
    # Kirim teks
    # ------------------------------------------------------------------
    def _update_counter(self, _event=None):
        if self.mode == MODE_MORSE:
            clean = mo.clean_text(self.entry.get())
            text = f"{len(clean.text)} / {mo.MAX_CHARS} huruf"
            color = P["muted"]
            if clean.dropped:
                text += f" · {len(clean.dropped)} dibuang"
                color = P["warn"]
            if clean.truncated:
                text += " · dipotong"
                color = P["error"]
            self.counter_label.configure(text=text, text_color=color)
            return
        if self.mode == MODE_FILE:
            self._update_file_counter()
            return
        size = len(self.entry.get().encode("utf-8"))
        over = size > proto.MAX_TEXT_BYTES
        self.counter_label.configure(
            text=f"{size} / {proto.MAX_TEXT_BYTES} byte",
            text_color=P["error"] if over else P["muted"],
        )

    def _update_file_counter(self):
        text = self.entry.get().strip()
        if not text:
            self.counter_label.configure(text=f"maks {fl.MAX_CHAT_BYTES} byte",
                                         text_color=P["muted"])
            return
        size = len(text.encode("utf-8", "replace"))
        try:
            plan = self.file_link.plan_chat(text)
            info = f"{short_time(plan.seconds)} · {len(plan.blocks)} bagian"
            color = P["warn" if plan.seconds > LONG_CHAT_S else "muted"]
        except LinkoraError:
            info = "terlalu panjang" if size > fl.MAX_CHAT_BYTES else "tidak muat TOT"
            color = P["error"]
        self.counter_label.configure(text=f"{size}/{fl.MAX_CHAT_BYTES} byte · {info}",
                                     text_color=color)

    def send_message(self, _event=None):
        if self.conn_state not in CAN_SEND_STATES:
            self.add_error("Belum terhubung ke Arduino.")
            return
        text = self.entry.get().strip()
        if not text:
            return
        if self._send_text(text):
            self.entry.delete(0, "end")
            self._update_counter()

    def _send_text(self, text: str) -> bool:
        if self.mode == MODE_MORSE:
            return self._send_morse(text)
        if self.mode == MODE_FILE:
            return self._send_file_chat(text)
        try:
            msg_id = self.link.send_text(text)
        except ConnectionLostError as exc:
            self._handle_connection_lost(str(exc))
            return False
        except LinkoraError as exc:
            self.add_error(str(exc))
            return False
        item = self.add_message("out", "", text)
        item.sweep = True
        item.left_s = self._seconds(len(text.encode("utf-8")), False)
        item.set_status("Mengirim..." if self.is_loopback else "Memancarkan...")
        self._cards_out[msg_id] = item
        self._update_txbar()
        return True

    def _send_morse(self, text: str) -> bool:
        try:
            msg_id, clean = self.morse_link.send_text(text)
        except ConnectionLostError as exc:
            self._handle_connection_lost(str(exc))
            return False
        except LinkoraError as exc:
            self.add_error(str(exc))
            return False
        if clean.dropped:
            shown = " ".join(c if c.strip() else repr(c) for c in clean.dropped)
            self.add_system(f"Karakter tidak didukung Morse dibuang: {shown}")
        if clean.truncated:
            self.add_system(f"Pesan dipotong jadi {mo.MAX_CHARS} karakter.")
        item = self.add_message("out", "", clean.text, bits=mo.keying_bits(clean.text))
        item.left_s = self.morse_link.estimate_seconds(clean.text)
        item.set_status("Antre")
        self._cards_out[msg_id] = item
        self._update_txbar()
        return True

    # ------------------------------------------------------------------
    # Kirim file dan gambar
    # ------------------------------------------------------------------
    def _can_attach(self) -> bool:
        if self.mode == MODE_MORSE:
            self.add_error(f"{MORSE_ATTACH_TIP}. Kirim file lewat tools/linkora_file/.")
        elif self.conn_state not in CAN_SEND_STATES:
            self.add_error("Belum terhubung ke Arduino.")
        elif self.mode == MODE_FILE and self.link.busy:
            # Dialog dan hitungan blok bisa menahan GUI, jadi jangan dibuka saat memancar.
            self.add_error("Masih ada yang dipancarkan. Tunggu selesai atau tekan Batal dulu.")
        elif self.link.busy:
            self.add_error("File lain sedang dikirim. Tunggu selesai atau tekan Batal dulu.")
        elif self._preparing:
            self.add_error("Gambar sebelumnya masih diproses, tunggu sebentar.")
        else:
            return True
        return False

    def _seconds(self, size: int, is_file: bool = True) -> float:
        if self.is_loopback:
            return proto.transfer_seconds(size, self.link.transport.baud or 9600)
        return proto.radio_transfer_seconds(size, is_file)

    def _estimate(self, size: int) -> str:
        return media.human_time(self._seconds(size))

    def choose_file(self):
        if not self._can_attach():
            return
        path = filedialog.askopenfilename(
            parent=self, title="Pilih file untuk dikirim", filetypes=[("Semua file", "*.*")],
        )
        if not path:
            return
        path = Path(path)
        try:
            data = media.load_file(path)
        except LinkoraError as exc:
            self.add_error(str(exc))
            return
        if self.mode == MODE_FILE:
            self._confirm_lf_file(path.name, data)
            return

        dialog = ConfirmDialog(
            self, "Pancarkan file",
            [
                f"File: {path.name}",
                f"Ukuran: {media.human_size(len(data))}",
                f"Perkiraan waktu: {self._estimate(len(data))}",
                "(perkiraan lewat bunyi, belum termasuk kirim ulang)",
            ],
            [("Pancarkan", True)],
        )
        self.wait_window(dialog)
        if dialog.result:
            self.start_file_send(path.name, data, proto.KIND_FILE)

    def choose_image(self):
        if self.mode == MODE_FILE or not self._can_attach():
            return
        path = filedialog.askopenfilename(
            parent=self, title="Pilih gambar untuk dikirim",
            filetypes=[("Gambar", media.IMAGE_FILETYPES), ("Semua file", "*.*")],
        )
        if not path:
            return
        self._preparing = True
        self.add_system(f"Memproses gambar {Path(path).name}...")
        threading.Thread(target=self._prepare_image_worker, args=(path,), daemon=True).start()

    def _prepare_image_worker(self, path):
        """Thread pemroses gambar. JANGAN sentuh widget dari sini; hasil lewat _ui_queue."""
        try:
            prepared = media.prepare_image(path)
        except LinkoraError as exc:
            message = str(exc)
            self._ui_queue.put(lambda: self._on_prepare_failed(message))
            return
        self._ui_queue.put(lambda: self._on_image_prepared(prepared))

    def _on_prepare_failed(self, message):
        self._preparing = False
        self.add_error(message)

    def _on_image_prepared(self, prepared):
        self._preparing = False
        # Lewat after(): dialog menahan alur kode, jadi tidak boleh ditahan di dalam _poll.
        self.after(0, lambda: self._confirm_image(prepared))

    def _confirm_image(self, prepared):
        name = prepared.name
        lines = [f"Gambar: {name}", f"Ukuran asli: {media.human_size(prepared.original_size)}"]
        choices = []
        if prepared.compressed is not None:
            size = len(prepared.compressed)
            lines.append(
                f"Versi kompres: {media.human_size(size)}, {prepared.width}x{prepared.height} piksel"
            )
            choices.append(
                (f"Pancarkan versi kompres ({self._estimate(size)})", "compressed")
            )
            if prepared.original is None:
                lines.append(
                    f"Gambar asli melebihi batas {media.human_size(proto.MAX_FILE_BYTES)}, "
                    "jadi hanya versi kompres yang bisa dikirim."
                )
        if prepared.original is not None:
            choices.append(
                (f"Pancarkan gambar asli ({self._estimate(prepared.original_size)})", "original")
            )

        data_for_preview = prepared.compressed or prepared.original
        dialog = ConfirmDialog(
            self, "Pancarkan gambar", lines, choices,
            preview=media.make_preview(data_for_preview, max_side=200),
        )
        self.wait_window(dialog)
        if dialog.result == "compressed":
            self.start_file_send(prepared.compressed_name, prepared.compressed, proto.KIND_IMAGE)
        elif dialog.result == "original":
            self.start_file_send(name, prepared.original, proto.KIND_IMAGE)

    def start_file_send(self, name: str, data: bytes, kind: int):
        """Mulai mengirim file dan buat kartunya di percakapan."""
        try:
            msg_id = self.link.send_file(name, data, kind)
        except ConnectionLostError as exc:
            self._handle_connection_lost(str(exc))
            return
        except LinkoraError as exc:
            self.add_error(str(exc))
            return

        card = self._add_card(
            True, "", name, len(data), on_cancel=lambda: self.link.cancel(msg_id), bits=data,
        )
        card.sweep = True
        card.left_s = self._seconds(len(data))
        card.set_status(f"Mengantre, perkiraan {self._estimate(len(data))}")
        self._cards_out[msg_id] = card
        if kind == proto.KIND_IMAGE:
            preview = media.make_preview(data)
            if preview is not None:
                card.add_preview(preview)
                self._scroll_bottom()
        self._update_txbar()

    def _open_receive_folder(self):
        try:
            media.open_folder(self.file_link.folder if self.mode == MODE_FILE else None)
        except LinkoraError as exc:
            self.add_error(str(exc))

    # ------------------------------------------------------------------
    def on_close(self):
        self.link.disconnect()
        # Batalkan semua timer yang tersisa supaya tidak berjalan setelah jendela hancur.
        # Lewat Tcl langsung: after_cancel() ikut menghapus perintah Tcl milik widget lain
        # (misalnya CTkTextbox), sehingga destroy() widget itu gagal.
        for job in self.tk.splitlist(self.tk.call("after", "info")):
            self.tk.call("after", "cancel", job)
        self.destroy()


def main():
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    LinkoraChatApp().mainloop()


if __name__ == "__main__":
    main()
