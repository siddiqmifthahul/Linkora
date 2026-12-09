"""
Tiga mode isi (dipilih otomatis, yang paling cepat dan tetap sama persis):
  ANGKA (A) : isi hanya 0-9 , . - spasi dan baris baru -> tiap karakter 4 elemen
  TEKS  (T) : Morse internasional lengkap (huruf, angka, semua tanda baca resmi),
              huruf kecil lewat kode GANTI, baris baru lewat kode BARIS,
              karakter lain disisipkan sebagai biner lewat kode SISIP
  BINER (B) : tiap byte 8 elemen (titik = 0, garis = 1)

Satu kiriman terdiri dari beberapa BLOK. Tiap blok dikirim terpisah dengan nada
pembuka, dan berisi:
  [tipe] [nomor blok: 2 kelompok 4 elemen] [isi ...] [CRC-8: 2 kelompok 4 elemen]
Blok 0 = kepala (tipe H): "namafile/mode/jumlahblok/crlf/panjang" dalam mode TEKS.

Jalankan `python lf_kode.py` untuk uji mandiri (tanpa hardware).
"""

import os
import random

# ---------------------------------------------------------------------------
# Tabel Morse internasional (ITU) + kode khusus Linkora
# ---------------------------------------------------------------------------
MORSE = {
    'A': '.-', 'B': '-...', 'C': '-.-.', 'D': '-..', 'E': '.', 'F': '..-.',
    'G': '--.', 'H': '....', 'I': '..', 'J': '.---', 'K': '-.-', 'L': '.-..',
    'M': '--', 'N': '-.', 'O': '---', 'P': '.--.', 'Q': '--.-', 'R': '.-.',
    'S': '...', 'T': '-', 'U': '..-', 'V': '...-', 'W': '.--', 'X': '-..-',
    'Y': '-.--', 'Z': '--..',
    '0': '-----', '1': '.----', '2': '..---', '3': '...--', '4': '....-',
    '5': '.....', '6': '-....', '7': '--...', '8': '---..', '9': '----.',
    '.': '.-.-.-', ',': '--..--', '?': '..--..', "'": '.----.', '!': '-.-.--',
    '/': '-..-.', '(': '-.--.', ')': '-.--.-', '&': '.-...', ':': '---...',
    ';': '-.-.-.', '=': '-...-', '+': '.-.-.', '-': '-....-', '_': '..--.-',
    '"': '.-..-.', '$': '...-..-', '@': '.--.-.',
}
KODE_BARIS = '.-.-'    # baris baru (\n)
KODE_GANTI = '..--'    # ganti huruf besar <-> kecil
KODE_SISIP = '---.'    # kelompok berikutnya = 1 byte biner (8 elemen)
KODE_SPASI = '..-..'   # spasi tambahan (spasi pertama memakai jeda kata)
JEDA_KATA = '_'        # penanda jeda kata dalam daftar kelompok

BALIK_MORSE = {v: k for k, v in MORSE.items()}
for _k in (KODE_BARIS, KODE_GANTI, KODE_SISIP, KODE_SPASI):
    assert _k not in BALIK_MORSE

ALFABET_ANGKA = '0123456789,.-\n '          # indeks 0-14 (15 tidak dipakai)
TIPE = {'H': '....', 'A': '.-', 'T': '-', 'B': '-...'}
BALIK_TIPE = {v: k for k, v in TIPE.items()}

UKURAN_BLOK = {'A': 18, 'T': 20, 'B': 10}    # isi maksimal per blok (byte), kira-kira 1 menit per blok di unit 250
MAKS_BLOK = 255


class BlokRusak(Exception):
    pass


# ---------------------------------------------------------------------------
# Dasar
# ---------------------------------------------------------------------------
def ke_elemen(nilai, bit):
    return ''.join('-' if (nilai >> (bit - 1 - i)) & 1 else '.' for i in range(bit))


def dari_elemen(kel, bit):
    if len(kel) != bit or any(c not in '.-' for c in kel):
        raise BlokRusak(f'kelompok "{kel}" bukan {bit} elemen')
    n = 0
    for c in kel:
        n = (n << 1) | (c == '-')
    return n


def crc8(data):
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


# ---------------------------------------------------------------------------
# Mode ANGKA
# ---------------------------------------------------------------------------
def bisa_angka(data):
    return all(chr(b) in ALFABET_ANGKA for b in data)


def enkode_angka(data):
    return [ke_elemen(ALFABET_ANGKA.index(chr(b)), 4) for b in data]


def dekode_angka(kelompok):
    out = bytearray()
    for k in kelompok:
        if k == JEDA_KATA:
            raise BlokRusak('jeda kata di mode ANGKA')
        i = dari_elemen(k, 4)
        if i >= len(ALFABET_ANGKA):
            raise BlokRusak('kode angka tidak dikenal')
        out.append(ord(ALFABET_ANGKA[i]))
    return bytes(out)


# ---------------------------------------------------------------------------
# Mode TEKS
# ---------------------------------------------------------------------------
def enkode_teks(data):
    out = []
    kecil = False                      # setiap blok mulai dari huruf besar
    for b in data:
        c = chr(b)
        if c == ' ':
            if out and out[-1] != JEDA_KATA:
                out.append(JEDA_KATA)
            else:
                out.append(KODE_SPASI)
            continue
        if c == '\n':
            out.append(KODE_BARIS)
            continue
        if c.isascii() and c.isalpha():
            mau_kecil = c.islower()
            if mau_kecil != kecil:
                out.append(KODE_GANTI)
                kecil = mau_kecil
            out.append(MORSE[c.upper()])
            continue
        if c in MORSE and b < 128:
            out.append(MORSE[c])
            continue
        out.append(KODE_SISIP)
        out.append(ke_elemen(b, 8))
    return out


def dekode_teks(kelompok):
    out = bytearray()
    kecil = False
    i = 0
    while i < len(kelompok):
        k = kelompok[i]
        i += 1
        if k == JEDA_KATA or k == KODE_SPASI:
            out.append(0x20)
        elif k == KODE_BARIS:
            out.append(0x0A)
        elif k == KODE_GANTI:
            kecil = not kecil
        elif k == KODE_SISIP:
            if i >= len(kelompok):
                raise BlokRusak('SISIP tanpa byte')
            out.append(dari_elemen(kelompok[i], 8))
            i += 1
        elif k in BALIK_MORSE:
            c = BALIK_MORSE[k]
            if kecil and c.isalpha():
                c = c.lower()
            out.append(ord(c))
        else:
            raise BlokRusak(f'kode Morse "{k}" tidak dikenal')
    return bytes(out)


# ---------------------------------------------------------------------------
# Mode BINER
# ---------------------------------------------------------------------------
def enkode_biner(data):
    return [ke_elemen(b, 8) for b in data]


def dekode_biner(kelompok):
    out = bytearray()
    for k in kelompok:
        if k == JEDA_KATA:
            raise BlokRusak('jeda kata di mode BINER')
        out.append(dari_elemen(k, 8))
    return bytes(out)


ENKODE = {'A': enkode_angka, 'T': enkode_teks, 'B': enkode_biner, 'H': enkode_teks}
DEKODE = {'A': dekode_angka, 'T': dekode_teks, 'B': dekode_biner, 'H': dekode_teks}


# ---------------------------------------------------------------------------
# Blok
# ---------------------------------------------------------------------------
def susun_blok(tipe, nomor, isi):
    crc = crc8(bytes([ord(tipe), nomor]) + isi)
    return ([TIPE[tipe], ke_elemen(nomor >> 4, 4), ke_elemen(nomor & 15, 4)]
            + ENKODE[tipe](isi)
            + [ke_elemen(crc >> 4, 4), ke_elemen(crc & 15, 4)])


def baca_blok(kelompok):
    """kelompok -> (tipe, nomor, isi). Melempar BlokRusak kalau rusak."""
    k = list(kelompok)
    while k and k[-1] == JEDA_KATA:          # jeda kata di ujung tidak berarti
        k.pop()
    if len(k) < 5:
        raise BlokRusak(f'terlalu pendek ({len(k)} kelompok)')
    if 'X' in k:
        raise BlokRusak('ada kelompok terlalu panjang')
    tipe = BALIK_TIPE.get(k[0])
    if tipe is None:
        raise BlokRusak(f'tipe blok "{k[0]}" tidak dikenal')
    nomor = (dari_elemen(k[1], 4) << 4) | dari_elemen(k[2], 4)
    crc = (dari_elemen(k[-2], 4) << 4) | dari_elemen(k[-1], 4)
    isi = DEKODE[tipe](k[3:-2])
    if crc8(bytes([ord(tipe), nomor]) + isi) != crc:
        raise BlokRusak(f'CRC salah (blok {nomor})')
    return tipe, nomor, isi


# ---------------------------------------------------------------------------
# Pola untuk Uno (!k ...) dan perkiraan waktu
# ---------------------------------------------------------------------------
def unit_kelompok(k):
    if k == JEDA_KATA:
        return 4
    return sum(1 if c == '.' else 3 for c in k) + (len(k) - 1) + 3


def unit_blok(kelompok):
    return 9 + sum(unit_kelompok(k) for k in kelompok) + 14   # pembuka + isi + hening akhir


def perintah_blok(kelompok, maks=60):
    """Pecah satu blok jadi baris '!k ...' (masing-masing <= maks karakter)."""
    token = ['P '] + [('_' if k == JEDA_KATA else k + ' ') for k in kelompok]
    baris, sekarang = [], '!k '
    for t in token:
        if len(sekarang) + len(t) > maks:
            baris.append(sekarang.rstrip(' ') + ' ')
            sekarang = '!k '
        sekarang += t
    if sekarang.strip() != '!k':
        baris.append(sekarang)
    return baris


def potong(data, ukuran, di_baris):
    potongan, i = [], 0
    while i < len(data):
        j = min(i + ukuran, len(data))
        if di_baris and j < len(data):
            nl = data.rfind(b'\n', i, j)
            if nl >= i + ukuran // 3:
                j = nl + 1
        potongan.append(data[i:j])
        i = j
    return potongan


class Rencana:
    def __init__(self, nama, mode, data_asli, crlf, blok, perkiraan_unit):
        self.nama = nama
        self.mode = mode
        self.data_asli = data_asli
        self.crlf = crlf
        self.blok = blok                     # list of list kelompok (blok 0 = kepala)
        self.perkiraan_unit = perkiraan_unit  # {mode: total unit}

    def detik(self, unit_ms, mode=None):
        return self.perkiraan_unit[mode or self.mode] * unit_ms / 1000.0


NAMA_MODE = {'A': 'ANGKA', 'T': 'TEKS', 'B': 'BINER'}


def _susun_semua(nama, mode, data_kirim, crlf, panjang_asli):
    potongan = potong(data_kirim, UKURAN_BLOK[mode], di_baris=(mode != 'B'))
    if len(potongan) > MAKS_BLOK:
        return None
    kepala = f'{nama}/{mode}/{len(potongan)}/{crlf}/{panjang_asli}'.encode('utf-8')
    blok = [susun_blok('H', 0, kepala)]
    for i, p in enumerate(potongan, start=1):
        blok.append(susun_blok(mode, i, p))
    return blok


def rencana(data, nama, mode='auto'):
    nama = os.path.basename(nama).replace('/', '_') or 'file'
    crlf = 0
    data_teks = data
    if b'\r\n' in data and data.count(b'\r') == data.count(b'\r\n'):
        crlf = 1
        data_teks = data.replace(b'\r\n', b'\n')

    calon = {}
    if bisa_angka(data_teks):
        calon['A'] = _susun_semua(nama, 'A', data_teks, crlf, len(data))
    calon['T'] = _susun_semua(nama, 'T', data_teks, crlf, len(data))
    calon['B'] = _susun_semua(nama, 'B', data, 0, len(data))
    calon = {m: b for m, b in calon.items() if b is not None}
    if not calon:
        raise ValueError('file terlalu besar (lebih dari 255 blok)')

    perkiraan = {m: sum(unit_blok(k) for k in b) for m, b in calon.items()}
    if mode == 'auto':
        mode = min(perkiraan, key=perkiraan.get)
    elif mode not in calon:
        raise ValueError(f'mode {mode} tidak bisa dipakai untuk file ini')
    return Rencana(nama, mode, data, crlf if mode != 'B' else 0, calon[mode], perkiraan)


def format_waktu(detik):
    detik = int(round(detik))
    if detik < 60:
        return f'{detik} detik'
    if detik < 3600:
        return f'{detik // 60} menit {detik % 60} detik'
    return f'{detik // 3600} jam {(detik % 3600) // 60} menit'


# ---------------------------------------------------------------------------
# Penerima: laporan @P/@G/@S/@E dari Uno -> file
# ---------------------------------------------------------------------------
class Penerima:
    def __init__(self, folder='.', log=print):
        self.folder = folder
        self.log = log
        self.kelompok = None
        self.reset_file()
        self.tersimpan = []                 # path file yang sudah disimpan
        self.selesai_terakhir = None        # kepala file yang terakhir lengkap
        self.abaikan = False                # sedang menerima kiriman ulang file yang sudah lengkap

    def reset_file(self):
        self.kepala = None                  # dict: nama, mode, jumlah, crlf, panjang
        self.data = {}                      # nomor -> bytes

    def proses(self, baris):
        baris = baris.strip()
        if baris == '@P':
            if self.kelompok:
                self._akhir_blok()
            self.kelompok = []
        elif baris.startswith('@G'):
            if self.kelompok is None:
                self.kelompok = []
            self.kelompok.append(baris[2:].strip())
        elif baris == '@S':
            if self.kelompok is not None:
                self.kelompok.append(JEDA_KATA)
        elif baris == '@E':
            self._akhir_blok()

    def _akhir_blok(self):
        k, self.kelompok = self.kelompok, None
        if not k:
            return
        try:
            tipe, nomor, isi = baca_blok(k)
        except BlokRusak as e:
            self.log(f'[RUSAK] {e}')
            return
        if tipe == 'H':
            self._kepala(isi)
        elif self.abaikan:
            self.log(f'[ULANG] blok {nomor} dari file yang sudah lengkap, diabaikan')
            return
        else:
            if self.kepala and self.kepala['mode'] != tipe:
                self.log(f'[ABAI] blok {nomor} mode {tipe}, file ini mode {self.kepala["mode"]}')
                return
            baru = nomor not in self.data
            self.data[nomor] = isi
            total = self.kepala['jumlah'] if self.kepala else '?'
            self.log(f'[OK] blok {nomor}/{total}' + ('' if baru else ' (ulang)'))
        self._cek_lengkap()

    def _kepala(self, isi):
        try:
            nama, mode, jumlah, crlf, panjang = isi.decode('utf-8').rsplit('/', 4)
            kepala = {'nama': nama, 'mode': mode, 'jumlah': int(jumlah),
                      'crlf': int(crlf), 'panjang': int(panjang)}
        except Exception:
            self.log('[RUSAK] isi kepala tidak bisa dibaca')
            return
        if kepala == self.selesai_terakhir:
            if not self.abaikan:
                self.log(f'[ULANG] {kepala["nama"]} sudah lengkap tersimpan, kiriman ulang diabaikan')
            self.abaikan = True
            return
        self.abaikan = False
        if self.kepala and self.kepala != kepala:
            self.log('[INFO] file baru, file sebelumnya belum lengkap')
            self.simpan(sebagian=True)
            self.reset_file()
        if self.kepala != kepala:
            self.kepala = kepala
            self.log(f'[KEPALA] {nama}: mode {NAMA_MODE.get(mode, mode)}, '
                     f'{jumlah} blok, {panjang} byte')

    def kurang(self):
        if not self.kepala:
            return None
        return [i for i in range(1, self.kepala['jumlah'] + 1) if i not in self.data]

    def _cek_lengkap(self):
        if self.kepala and not self.kurang():
            self.simpan()
            self.selesai_terakhir = self.kepala
            self.abaikan = True
            self.reset_file()

    def _rakit(self):
        nomor = sorted(self.data)
        isi = b''.join(self.data[i] for i in nomor)
        if self.kepala and self.kepala['crlf']:
            isi = isi.replace(b'\n', b'\r\n')
        return isi

    def _path_bebas(self, nama):
        os.makedirs(self.folder, exist_ok=True)
        dasar, ext = os.path.splitext(nama)
        path = os.path.join(self.folder, nama)
        n = 1
        while os.path.exists(path):
            path = os.path.join(self.folder, f'{dasar} ({n}){ext}')
            n += 1
        return path

    def simpan(self, sebagian=False):
        if not self.data and not (self.kepala and self.kepala['jumlah'] == 0 and not sebagian):
            return None
        nama = self.kepala['nama'] if self.kepala else 'tanpa_nama.bin'
        isi = self._rakit()
        if sebagian:
            nama += '.sebagian'
        path = self._path_bebas(nama)
        with open(path, 'wb') as f:
            f.write(isi)
        if sebagian:
            self.log(f'[SEBAGIAN] disimpan {path} ; blok kurang: {self.kurang()}')
        else:
            cocok = (self.kepala is None or len(isi) == self.kepala['panjang'])
            self.log(f'[SELESAI] {path} ({len(isi)} byte)' + ('' if cocok else ' PERINGATAN: panjang beda'))
        self.tersimpan.append(path)
        return path


def kejadian_ideal(blok):
    """Simulasi laporan Uno yang sempurna untuk satu blok (untuk uji)."""
    out = ['@P']
    for k in blok:
        out.append('@S' if k == JEDA_KATA else '@G ' + k)
    out.append('@E')
    return out


# ---------------------------------------------------------------------------
# Uji mandiri
# ---------------------------------------------------------------------------
def _uji():
    import tempfile
    contoh = {
        'data.csv': b'28.5,70\n28.7,69\n-1.25,100\n',
        'sensor.csv': b'waktu,suhu,lembap\r\n10:00,28.5,70\r\n10:05,28.7,69\r\n',
        'catatan.txt': b'Halo Dosen!  Ini tes (Linkora) #1: 50% OK? ya_benar ~ selesai.\n',
        'unicode.txt': 'Café ñandú – ok 😀\n'.encode('utf-8'),
        'acak.bin': bytes(random.Random(1).randrange(256) for _ in range(40)),
        'kosong.txt': b'',
    }
    gagal = 0
    with tempfile.TemporaryDirectory() as d:
        for nama, data in contoh.items():
            r = rencana(data, nama)
            p = Penerima(d, log=lambda s: None)
            for b in r.blok:
                for e in kejadian_ideal(b):
                    p.proses(e)
                for baris in perintah_blok(b):
                    assert len(baris) <= 60, baris
            if not data:
                ok = True                     # file kosong: hanya kepala, tidak ada data
            else:
                ok = bool(p.tersimpan) and open(p.tersimpan[-1], 'rb').read() == data
            perk = ', '.join(f'{NAMA_MODE[m]} {format_waktu(u * 0.25)}' for m, u in r.perkiraan_unit.items())
            print(f'{"OK " if ok else "GAGAL"} {nama:12s} mode={NAMA_MODE[r.mode]:5s} blok={len(r.blok)-1:3d} | {perk}')
            gagal += not ok
        # uji rusak: ubah satu elemen, CRC harus menolak
        r = rencana(contoh['data.csv'], 'data.csv')
        b = list(r.blok[1])
        b[4] = ('-' if b[4][0] == '.' else '.') + b[4][1:]
        try:
            baca_blok(b)
            print('GAGAL  blok rusak tidak terdeteksi')
            gagal += 1
        except BlokRusak as e:
            print(f'OK  blok rusak terdeteksi: {e}')
    print('SEMUA LULUS' if not gagal else f'{gagal} GAGAL')
    return gagal == 0


if __name__ == '__main__':
    raise SystemExit(0 if _uji() else 1)
