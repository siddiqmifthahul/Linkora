"""
Logo dan ikon Linkora, digambar dengan Pillow (tanpa file gambar).

Semua digambar di kanvas yang SS kali lebih besar lalu diperkecil, supaya tepinya halus.
Ikon garis memakai grid 24x24, sama seperti set ikon garis pada umumnya.
Logo memakai koordinat dari gambar sumber (Item/33513164_8064609.jpg, skala 1932 px),
dipotong rapat ke batas simbolnya: x 696..1236, y 578..1026.
"""

import math

from PIL import Image, ImageDraw

SS = 4  # faktor supersampling

LOGO_BOX = (696, 578, 540, 448)  # x, y, lebar, tinggi di koordinat sumber
LOGO_ORANGE = "#FF7A59"
LOGO_TEAL = "#00C4AE"
LOGO_RED = "#FF4757"


# ----------------------------------------------------------------------
# Ikon garis (grid 24x24)
# ----------------------------------------------------------------------
class _Pen:
    """Menggambar garis berujung bulat di grid 24x24."""

    def __init__(self, img, size, color, stroke=2.0):
        self.d = ImageDraw.Draw(img)
        self.k = size * SS / 24
        self.c = color
        self.w = stroke * self.k

    def p(self, x, y):
        return (x * self.k, y * self.k)

    def dot(self, x, y, r=None):
        r = self.w / 2 if r is None else r * self.k
        cx, cy = self.p(x, y)
        self.d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=self.c)

    def line(self, *pts):
        self.d.line([self.p(x, y) for x, y in pts], fill=self.c, width=round(self.w),
                    joint="curve")
        for x, y in pts:  # ujung dan sambungan dibuat bulat
            self.dot(x, y)

    def arc(self, cx, cy, r, start, end):
        k, h = self.k, self.w / 2
        box = (cx * k - r * k - h, cy * k - r * k - h, cx * k + r * k + h, cy * k + r * k + h)
        self.d.arc(box, start, end, fill=self.c, width=round(self.w))
        for a in (start, end):
            self.dot(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))


def _new(size):
    return Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))


def _done(img, size):
    return img.resize((size, size), Image.LANCZOS)


def send(size, color):
    """Pesawat kertas (tombol pancarkan)."""
    img = _new(size)
    pen = _Pen(img, size, color, 2.2)
    pen.line((22, 2), (15, 22), (11, 13), (2, 9), (22, 2))
    pen.line((22, 2), (11, 13))
    return _done(img, size)


def attach(size, color):
    """Klip kertas (lampirkan gambar/file)."""
    img = _new(size)
    pen = _Pen(img, size, color)
    pen.line((8, 6), (8, 16))
    pen.arc(12, 16, 4, 0, 180)
    pen.line((16, 16), (16, 6))
    pen.arc(13.5, 6, 2.5, 180, 360)
    pen.line((11, 6), (11, 15))
    img = img.rotate(-45, resample=Image.BICUBIC)
    return _done(img, size)


def folder(size, color):
    img = _new(size)
    pen = _Pen(img, size, color)
    pen.line((3, 18), (3, 6), (9, 6), (11, 8), (21, 8), (21, 18), (3, 18))
    return _done(img, size)


def refresh(size, color):
    img = _new(size)
    pen = _Pen(img, size, color)
    pen.arc(12, 12, 9, 0, 315)
    pen.line((21, 3), (21, 8), (16, 8))
    return _done(img, size)


def gear(size, color):
    img = _new(size)
    pen = _Pen(img, size, color)
    pen.arc(12, 12, 3, 0, 360)
    pen.arc(12, 12, 7, 0, 360)
    for i in range(8):
        a = math.radians(i * 45)
        pen.line((12 + 7 * math.cos(a), 12 + 7 * math.sin(a)),
                 (12 + 9.5 * math.cos(a), 12 + 9.5 * math.sin(a)))
    return _done(img, size)


# ----------------------------------------------------------------------
# Logo
# ----------------------------------------------------------------------
def _quad(p0, p1, p2, steps=6):
    """Titik-titik kurva Bezier kuadrat (untuk ekor gelembung)."""
    pts = []
    for i in range(steps + 1):
        t = i / steps
        pts.append((
            (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
            (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1],
        ))
    return pts


def logo(height, ink="#EDEDED"):
    """Logo Linkora (gelembung + sinyal), latar transparan, dipotong rapat."""
    bx, by, bw, bh = LOGO_BOX
    width = round(height * bw / bh)
    img = Image.new("RGBA", (width * SS, height * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = width * SS / bw

    def t(x, y):
        return ((x - bx) * s, (y - by) * s)

    def disc(x, y, r, color):
        cx, cy = t(x, y)
        d.ellipse((cx - r * s, cy - r * s, cx + r * s, cy + r * s), fill=color)

    def arc(cx, cy, r, w, start, end, color):
        x, y = t(cx, cy)
        o = (r + w / 2) * s
        d.arc((x - o, y - o, x + o, y + o), start, end, fill=color, width=round(w * s))
        for a in (start, end):
            disc(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)), w / 2,
                 color)

    # Gelembung: busur kiri + dua garis datar, tebal 52
    arc(908, 789, 182, 52, 90, 270, ink)
    for yy in (607, 971):
        d.line([t(904, yy), t(1038, yy)], fill=ink, width=round(52 * s))
        disc(1038, yy, 26, ink)
    tail = [(752, 918), (724, 996)] + _quad((724, 996), (718, 1022), (746, 1018))[1:] + [(830, 978)]
    d.polygon([t(x, y) for x, y in tail], fill=ink)

    # Sinyal: titik oranye, busur toska, busur merah
    disc(1038, 789, 32, LOGO_ORANGE)
    arc(1019.4, 789, 100, 46, -54.1, 54.1, LOGO_TEAL)
    arc(1022.3, 789, 183, 52, -58.5, 58.5, LOGO_RED)

    return img.resize((width, height), Image.LANCZOS)


def app_icon(size, ink="#EDEDED", tile="#000000"):
    """Ikon aplikasi persegi: logo di atas ubin hitam bersudut bulat."""
    img = Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size * SS - 1, size * SS - 1), radius=size * SS * 0.22, fill=tile)
    mark = logo(round(size * SS * 0.62), ink)
    img.alpha_composite(mark, ((img.width - mark.width) // 2, (img.height - mark.height) // 2))
    return img.resize((size, size), Image.LANCZOS)
