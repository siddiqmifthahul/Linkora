"""
lf_kode_versi_lebih_cepat.py - Linkora FILE VERSI LEBIH CEPAT (kepala dipersingkat + mode chat).

Butuh lf_kode.py di folder yang sama (tabel Morse, CRC, mode ANGKA/TEKS/BINER dipakai ulang).
Firmware tetap arduino/linkora_file (tidak berubah). Dua laptop harus memakai versi yang sama.

Format blok:
  data : [tipe A/T/B][nomor 2x4][(blok 1 saja) jumlah 2x4, kode 1x4][isi][CRC-8 2x4]
         kode = (indeks ekstensi << 1) | crlf
  nama : [tipe '--'][isi TEKS = nama file][CRC-8 2x4]
  chat : [tipe '..' (bagian terakhir) atau '.--' (bersambung)][isi TEKS][CRC-8 2x4]
         pesan panjang dipecah per 40 byte; penerima menggabungkannya lagi jadi satu pesan.

Jalankan `python lf_kode_versi_lebih_cepat.py` untuk uji mandiri (tanpa hardware).
"""

import os
import random
import time

from lf_kode import (BALIK_TIPE, ENKODE, DEKODE, JEDA_KATA, MAKS_BLOK, NAMA_MODE, UKURAN_BLOK,
                     BlokRusak, bisa_angka, crc8, dari_elemen, dekode_teks, enkode_teks,
                     format_waktu, ke_elemen, kejadian_ideal, perintah_blok, potong, unit_blok)
from lf_kode import TIPE as TIPE_LAMA

TIPE = {'A': TIPE_LAMA['A'], 'T': TIPE_LAMA['T'], 'B': TIPE_LAMA['B']}   # tipe blok data
TIPE_CHAT = '..'
TIPE_CHAT_LANJUT = '.--'
TIPE_NAMA = '--'
for _t in (TIPE_CHAT, TIPE_CHAT_LANJUT, TIPE_NAMA):
    assert _t not in TIPE_LAMA.values()

# indeks 0 = ekstensi lain (nama asli ikut dikirim). Maksimal 8 (3 bit).
EKSTENSI = ['', '.csv', '.txt', '.json', '.log', '.md', '.dat', '.bin']
CHAT_MAKS = 40            # byte per blok chat; pesan lebih panjang dipecah di spasi


# Susun blok
def _crc_kelompok(crc):
    return [ke_elemen(crc >> 4, 4), ke_elemen(crc & 15, 4)]


def susun_data(tipe, nomor, isi, info=None):
    """info = (jumlah, kode) wajib untuk blok 1."""
    k = [TIPE[tipe], ke_elemen(nomor >> 4, 4), ke_elemen(nomor & 15, 4)]
    ekstra = b''
    if nomor == 1:
        jumlah, kode = info
        k += [ke_elemen(jumlah >> 4, 4), ke_elemen(jumlah & 15, 4), ke_elemen(kode, 4)]
        ekstra = bytes([jumlah, kode])
    crc = crc8(bytes([ord(tipe), nomor]) + ekstra + isi)
    return k + ENKODE[tipe](isi) + _crc_kelompok(crc)


def susun_chat(isi, lanjut=False):
    tipe, huruf = (TIPE_CHAT_LANJUT, b'L') if lanjut else (TIPE_CHAT, b'C')
    return [tipe] + enkode_teks(isi) + _crc_kelompok(crc8(huruf + isi))


def susun_nama(nama):
    isi = nama.encode('utf-8')
    return [TIPE_NAMA] + enkode_teks(isi) + _crc_kelompok(crc8(b'N' + isi))


def pecah_chat(teks):
    """Teks -> daftar potongan bytes <= CHAT_MAKS (spasi pemisah ikut di ujung potongan)."""
    data = teks.replace('\r\n', '\n').strip().encode('utf-8')
    hasil = []
    while len(data) > CHAT_MAKS:
        j = data.rfind(b' ', 0, CHAT_MAKS)
        if j >= CHAT_MAKS // 2:
            j += 1                                      # potong sesudah spasi
        else:
            j = CHAT_MAKS
            while j > 0 and (data[j] & 0xC0) == 0x80:   # jangan memotong karakter UTF-8
                j -= 1
        hasil.append(data[:j])
        data = data[j:]
    hasil.append(data)
    return hasil


def blok_chat(teks):
    bagian = pecah_chat(teks)
    return [susun_chat(p, lanjut=(i < len(bagian) - 1)) for i, p in enumerate(bagian)]


# Baca blok
class Blok:
    def __init__(self, jenis, isi, tipe=None, nomor=None, info=None):
        self.jenis = jenis        # 'data' / 'chat' / 'lanjut' / 'nama'
        self.isi = isi
        self.tipe = tipe
        self.nomor = nomor
        self.info = info          # dict jumlah, ext, crlf (blok 1 saja)


def baca(kelompok):
    k = list(kelompok)
    while k and k[-1] == JEDA_KATA:
        k.pop()
    if 'X' in k:
        raise BlokRusak('ada kelompok terlalu panjang')
    if len(k) < 3:
        raise BlokRusak(f'terlalu pendek ({len(k)} kelompok)')
    crc = (dari_elemen(k[-2], 4) << 4) | dari_elemen(k[-1], 4)

    khusus = {TIPE_CHAT: (b'C', 'chat'), TIPE_CHAT_LANJUT: (b'L', 'lanjut'), TIPE_NAMA: (b'N', 'nama')}
    if k[0] in khusus:
        huruf, jenis = khusus[k[0]]
        isi = dekode_teks(k[1:-2])
        if crc8(huruf + isi) != crc:
            raise BlokRusak(f'CRC salah ({jenis})')
        return Blok(jenis, isi)

    tipe = BALIK_TIPE.get(k[0])
    if tipe not in TIPE:
        raise BlokRusak(f'tipe blok "{k[0]}" tidak dikenal')
    if len(k) < 5:
        raise BlokRusak(f'terlalu pendek ({len(k)} kelompok)')
    nomor = (dari_elemen(k[1], 4) << 4) | dari_elemen(k[2], 4)
    if nomor == 0:
        raise BlokRusak('nomor blok 0')
    info, ekstra, awal = None, b'', 3
    if nomor == 1:
        if len(k) < 8:
            raise BlokRusak('blok 1 terlalu pendek')
        jumlah = (dari_elemen(k[3], 4) << 4) | dari_elemen(k[4], 4)
        kode = dari_elemen(k[5], 4)
        ekstra, awal = bytes([jumlah, kode]), 6
        info = {'jumlah': jumlah, 'ext': EKSTENSI[kode >> 1], 'kode_ext': kode >> 1, 'crlf': kode & 1}
    isi = DEKODE[tipe](k[awal:-2])
    if crc8(bytes([ord(tipe), nomor]) + ekstra + isi) != crc:
        raise BlokRusak(f'CRC salah (blok {nomor})')
    if info is not None and info['jumlah'] == 0:
        raise BlokRusak('jumlah blok 0')
    return Blok('data', isi, tipe, nomor, info)


# Rencana kirim file
class Rencana:
    def __init__(self, nama, mode, blok_data, blok_nama, perkiraan_unit, kode_ext):
        self.nama = nama
        self.mode = mode
        self.blok_data = blok_data            # {nomor: kelompok}, nomor mulai 1
        self.blok_nama = blok_nama            # kelompok atau None
        self.perkiraan_unit = perkiraan_unit  # {mode: total unit}
        self.kode_ext = kode_ext

    @property
    def jumlah(self):
        return len(self.blok_data)

    def detik(self, unit_ms, mode=None):
        return self.perkiraan_unit[mode or self.mode] * unit_ms / 1000.0


def _susun_semua(mode, data_kirim, kode_ext, crlf):
    potongan = potong(data_kirim, UKURAN_BLOK[mode], di_baris=(mode != 'B')) or [b'']
    if len(potongan) > MAKS_BLOK:
        return None
    kode = (kode_ext << 1) | crlf
    return {i: susun_data(mode, i, p, (len(potongan), kode))
            for i, p in enumerate(potongan, start=1)}


def rencana(data, nama, mode='auto', kirim_nama=False):
    nama = os.path.basename(nama).replace('/', '_') or 'file'
    ext = os.path.splitext(nama)[1].lower()
    kode_ext = EKSTENSI.index(ext) if ext in EKSTENSI[1:] else 0
    if kode_ext == 0:
        kirim_nama = True                    # ekstensi tidak dikenal: nama asli wajib ikut
    crlf = 0
    data_teks = data
    if b'\r\n' in data and data.count(b'\r') == data.count(b'\r\n'):
        crlf = 1
        data_teks = data.replace(b'\r\n', b'\n')

    calon = {}
    if bisa_angka(data_teks):
        calon['A'] = _susun_semua('A', data_teks, kode_ext, crlf)
    calon['T'] = _susun_semua('T', data_teks, kode_ext, crlf)
    calon['B'] = _susun_semua('B', data, kode_ext, 0)
    calon = {m: b for m, b in calon.items() if b is not None}
    if not calon:
        raise ValueError('file terlalu besar (lebih dari 255 blok)')

    blok_nama = susun_nama(nama) if kirim_nama else None
    tambah = unit_blok(blok_nama) if blok_nama else 0
    perkiraan = {m: tambah + sum(unit_blok(k) for k in b.values()) for m, b in calon.items()}
    if mode == 'auto':
        mode = min(perkiraan, key=perkiraan.get)
    elif mode not in calon:
        raise ValueError(f'mode {mode} tidak bisa dipakai untuk file ini')
    return Rencana(nama, mode, calon[mode], blok_nama, perkiraan, kode_ext)



# Penerima: laporan @P/@G/@S/@E dari Uno -> file / chat
JENDELA_CHAT_ULANG = 90      # detik: pesan chat yang sama persis dalam waktu ini dianggap kiriman ulang


class Penerima:
    def __init__(self, folder='hasil', log=print, simpan_chat=True):
        self.folder = folder
        self.log = log
        self.simpan_chat = simpan_chat
        self.kelompok = None
        self.file = None              # dict: tipe, info, data{nomor: isi}
        self.nama_tunda = None        # nama asli dari blok NAMA
        self.terakhir = None          # file terakhir yang lengkap: dict tipe, data
        self.tersimpan = []           # path file yang sudah disimpan
        self.pesan = []               # chat yang diterima (teks)
        self._chat_terakhir = (None, 0.0)
        self._chat_sambung = []       # bagian chat yang menunggu bagian terakhir
        self._chat_sambung_waktu = 0.0

    # --- laporan Uno ---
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
            b = baca(k)
        except BlokRusak as e:
            self.log(f'[RUSAK] {e}')
            return
        if b.jenis == 'lanjut':
            if time.time() - self._chat_sambung_waktu > 300:
                self._chat_sambung = []
            self._chat_sambung.append(b.isi)
            self._chat_sambung_waktu = time.time()
            self.log('[CHAT] ... (bersambung, menunggu bagian berikutnya)')
        elif b.jenis == 'chat':
            if time.time() - self._chat_sambung_waktu > 300:
                self._chat_sambung = []
            isi = b''.join(self._chat_sambung) + b.isi
            self._chat_sambung = []
            self._chat(isi)
        elif b.jenis == 'nama':
            nama = os.path.basename(b.isi.decode('utf-8', 'replace').replace('/', '_')) or 'file'
            self.nama_tunda = nama
            self.log(f'[NAMA] {nama}')
        else:
            self._data(b)

    # --- chat ---
    def _chat(self, isi):
        teks = isi.decode('utf-8', 'replace')
        sekarang = time.time()
        lama_teks, lama_waktu = self._chat_terakhir
        if teks == lama_teks and sekarang - lama_waktu < JENDELA_CHAT_ULANG:
            self.log('[ULANG] pesan chat yang sama, diabaikan')
            return
        self._chat_terakhir = (teks, sekarang)
        self.pesan.append(teks)
        jam = time.strftime('%H:%M:%S')
        self.log(f'[CHAT {jam}] {teks}')
        if self.simpan_chat:
            os.makedirs(self.folder, exist_ok=True)
            with open(os.path.join(self.folder, 'chat.txt'), 'a', encoding='utf-8') as f:
                f.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")}  {teks}\n')

    # --- file ---
    def _file_baru(self, tipe):
        self.file = {'tipe': tipe, 'info': None, 'data': {}}

    def _ganti_file(self, alasan):
        if self.file and self.file['data']:
            self.log(f'[INFO] {alasan}; file sebelumnya belum lengkap')
            self.simpan(sebagian=True)
        self.file = None

    def _data(self, b):
        # kiriman ulang dari file yang sudah lengkap?
        if (self.terakhir and (self.file is None or not self.file['data'])
                and self.terakhir['tipe'] == b.tipe and self.terakhir['data'].get(b.nomor) == b.isi
                and (b.info is None or b.info == self.terakhir['info'])):
            self.log(f'[ULANG] blok {b.nomor} dari file yang sudah lengkap, diabaikan')
            return
        f = self.file
        if f and f['data'] and f['tipe'] != b.tipe:
            self._ganti_file('file baru (mode beda)')
        elif f and b.nomor == 1 and f['info'] is not None and (
                f['info'] != b.info or f['data'].get(1) != b.isi):
            self._ganti_file('file baru')
        elif f and b.nomor == 1 and f['info'] is None and any(n > b.info['jumlah'] for n in f['data']):
            self._ganti_file('file baru (jumlah blok beda)')
        if self.file is None:
            self._file_baru(b.tipe)
        f = self.file
        if b.nomor == 1 and f['info'] is None:
            f['info'] = b.info
            ext = b.info['ext'] or '(nama ikut dikirim)'
            self.log(f'[INFO] file {ext}, mode {NAMA_MODE[b.tipe]}, {b.info["jumlah"]} blok')
        if f['info'] and b.nomor > f['info']['jumlah']:
            self.log(f'[ABAI] blok {b.nomor}, file ini cuma {f["info"]["jumlah"]} blok')
            return
        baru = b.nomor not in f['data']
        f['data'][b.nomor] = b.isi
        total = f['info']['jumlah'] if f['info'] else '?'
        self.log(f'[OK] blok {b.nomor}/{total}' + ('' if baru else ' (ulang)'))
        if not f['info']:
            self.log('       (blok 1 belum masuk; jumlah blok belum diketahui)')
        self._cek_lengkap()

    @property
    def data(self):
        return self.file['data'] if self.file else {}

    def kurang(self):
        """Daftar nomor blok yang belum masuk; [1] kalau blok 1 (info) belum masuk."""
        if not self.file:
            return []
        if not self.file['info']:
            return [1]
        return [i for i in range(1, self.file['info']['jumlah'] + 1) if i not in self.file['data']]

    def _cek_lengkap(self):
        if self.file and self.file['info'] and not self.kurang():
            self.simpan()
            self.terakhir = {'tipe': self.file['tipe'], 'info': self.file['info'],
                             'data': dict(self.file['data'])}
            self.file = None
            self.nama_tunda = None

    def _nama_simpan(self):
        if self.nama_tunda:
            return self.nama_tunda
        ext = (self.file['info']['ext'] if self.file and self.file['info'] else '') or '.bin'
        return time.strftime('linkora_%d-%m_%H%M') + ext

    def _path_bebas(self, nama):
        os.makedirs(self.folder, exist_ok=True)
        dasar, ext = os.path.splitext(nama)
        if ext == '.sebagian':
            dasar, ext0 = os.path.splitext(dasar)
            ext = ext0 + ext
        path = os.path.join(self.folder, nama)
        n = 1
        while os.path.exists(path):
            path = os.path.join(self.folder, f'{dasar} ({n}){ext}')
            n += 1
        return path

    def simpan(self, sebagian=False):
        if not self.file or not self.file['data']:
            return None
        isi = b''.join(self.file['data'][i] for i in sorted(self.file['data']))
        if self.file['info'] and self.file['info']['crlf']:
            isi = isi.replace(b'\n', b'\r\n')
        nama = self._nama_simpan() + ('.sebagian' if sebagian else '')
        path = self._path_bebas(nama)
        with open(path, 'wb') as f:
            f.write(isi)
        if sebagian:
            self.log(f'[SEBAGIAN] disimpan {path} ; blok kurang: {self.kurang()}')
        else:
            self.log(f'[SELESAI] {path} ({len(isi)} byte)')
        self.tersimpan.append(path)
        return path


# Uji mandiri
def _kirim_ideal(p, blok):
    for e in kejadian_ideal(blok):
        p.proses(e)


def _semua_blok(r):
    return ([r.blok_nama] if r.blok_nama else []) + [r.blok_data[n] for n in sorted(r.blok_data)]


def _uji():
    import tempfile
    from lf_kode import rencana as rencana_lama

    contoh = {
        'tes_angka.csv': b'28.5,70\r\n29.1,68\r\n',
        'data.csv': b'28.5,70\n28.7,69\n-1.25,100\n',
        'sensor.csv': b'waktu,suhu,lembap\r\n10:00,28.5,70\r\n10:05,28.7,69\r\n',
        'catatan.txt': b'Halo Dosen!  Ini tes (Linkora) #1: 50% OK? ya_benar ~ selesai.\n',
        'unicode.txt': 'Café ñandú – ok \U0001F600\n'.encode('utf-8'),
        'acak.bin': bytes(random.Random(1).randrange(256) for _ in range(40)),
        'gambar.xyz': bytes(range(30)),
        'kosong.txt': b'',
    }
    gagal = 0

    def cek(ok, teks):
        nonlocal gagal
        print(('OK    ' if ok else 'GAGAL ') + teks)
        gagal += not ok

    print('--- file (saluran ideal) ---')
    with tempfile.TemporaryDirectory() as d:
        for nama, data in contoh.items():
            r = rencana(data, nama)
            p = Penerima(d, log=lambda s: None)
            for b in _semua_blok(r):
                _kirim_ideal(p, b)
                for baris in perintah_blok(b):
                    assert len(baris) <= 60, baris
            ok = bool(p.tersimpan) and open(p.tersimpan[-1], 'rb').read() == data
            if r.kode_ext:
                ok = ok and p.tersimpan[-1].endswith(os.path.splitext(nama)[1])
            else:
                ok = ok and os.path.basename(p.tersimpan[-1]) == nama
            lama = rencana_lama(data, nama)
            u_lama = lama.perkiraan_unit[lama.mode]
            u_baru = r.perkiraan_unit[r.mode]
            cek(ok, f'{nama:13s} {NAMA_MODE[r.mode]:5s} blok={r.jumlah:2d} | unit 250: lama '
                    f'{format_waktu(u_lama * 0.25):>16s} -> baru {format_waktu(u_baru * 0.25):>16s}')

    print('--- chat ---')
    with tempfile.TemporaryDirectory() as d:
        p = Penerima(d, log=lambda s: None)
        for teks in ['halo', 'Halo, posko B. Kami butuh 5 karung beras.',
                     'Pesan panjang sekali untuk menguji pemecahan blok chat menjadi beberapa bagian ya.',
                     'emoji \U0001F600 ok']:
            for b in blok_chat(teks):
                _kirim_ideal(p, b)
        gabung = ' '.join(p.pesan)
        cek('Halo, posko B. Kami butuh 5 karung beras.' in p.pesan and 'halo' in p.pesan
            and 'menjadi beberapa bagian ya.' in gabung and 'emoji \U0001F600 ok' in p.pesan,
            f'chat diterima: {p.pesan}')
        n = len(p.pesan)
        _kirim_ideal(p, blok_chat('emoji \U0001F600 ok')[0])
        cek(len(p.pesan) == n, 'chat yang dikirim ulang tidak tampil dua kali')
        cek(os.path.exists(os.path.join(d, 'chat.txt')), 'chat tercatat di chat.txt')
        for teks in ['halo', 'Halo, posko B. Kami butuh 5 karung beras.']:
            u = sum(unit_blok(b) for b in blok_chat(teks))
            lama = rencana_lama(teks.encode(), 'pesan.txt')
            print(f'      chat "{teks[:20]}": unit 250 {format_waktu(u * 0.25)} '
                  f'(versi lama sebagai file: {format_waktu(lama.perkiraan_unit[lama.mode] * 0.25)})')

    print('--- urutan acak, kirim ulang, file berturut-turut ---')
    with tempfile.TemporaryDirectory() as d:
        data = contoh['sensor.csv']
        r = rencana(data, 'sensor.csv')
        p = Penerima(d, log=lambda s: None)
        nomor = sorted(r.blok_data)
        for n in reversed(nomor):                       # blok 1 datang terakhir
            _kirim_ideal(p, r.blok_data[n])
        cek(len(p.tersimpan) == 1 and open(p.tersimpan[-1], 'rb').read() == data, 'urutan terbalik tetap utuh')
        for n in nomor:                                  # kiriman ulang seluruh file
            _kirim_ideal(p, r.blok_data[n])
        cek(len(p.tersimpan) == 1, 'kiriman ulang file yang sudah lengkap diabaikan')
        r2 = rencana(contoh['data.csv'], 'data.csv')
        for b in _semua_blok(r2):
            _kirim_ideal(p, b)
        cek(len(p.tersimpan) == 2 and open(p.tersimpan[-1], 'rb').read() == contoh['data.csv'],
            'file berikutnya tetap diterima')

    print('--- blok rusak dan blok hilang ---')
    with tempfile.TemporaryDirectory() as d:
        data = contoh['catatan.txt']
        r = rencana(data, 'catatan.txt')
        b = list(r.blok_data[1])
        b[7] = ('-' if b[7][0] == '.' else '.') + b[7][1:]
        try:
            baca(b)
            cek(False, 'blok rusak tidak terdeteksi')
        except BlokRusak as e:
            cek(True, f'blok rusak terdeteksi: {e}')
        b = list(r.blok_data[1])
        b[5] = ('-' if b[5][0] == '.' else '.') + b[5][1:]    # info (kode ekstensi) rusak
        try:
            baca(b)
            cek(False, 'info blok 1 rusak tidak terdeteksi')
        except BlokRusak as e:
            cek(True, f'info blok 1 rusak terdeteksi: {e}')
        p = Penerima(d, log=lambda s: None)
        for n in sorted(r.blok_data):
            if n != 2:
                _kirim_ideal(p, r.blok_data[n])
        cek(p.kurang() == [2] and not p.tersimpan, f'blok hilang dilaporkan: {p.kurang()}')
        _kirim_ideal(p, r.blok_data[2])                  # --blok 2
        cek(len(p.tersimpan) == 1 and open(p.tersimpan[-1], 'rb').read() == data, 'kirim ulang blok 2 -> lengkap')
        p = Penerima(d, log=lambda s: None)
        for n in sorted(r.blok_data):
            if n != 1:
                _kirim_ideal(p, r.blok_data[n])
        cek(p.kurang() == [1], 'blok 1 hilang dilaporkan')
        _kirim_ideal(p, r.blok_data[1])
        cek(len(p.tersimpan) == 1 and open(p.tersimpan[-1], 'rb').read() == data, 'kirim ulang blok 1 -> lengkap')
        r = rencana(data, 'catatan.txt', kirim_nama=True)
        p = Penerima(d, log=lambda s: None)
        for b in _semua_blok(r):
            _kirim_ideal(p, b)
        cek(os.path.basename(p.tersimpan[-1]).startswith('catatan'), f'--nama dipakai: {p.tersimpan[-1]}')

    print('SEMUA LULUS' if not gagal else f'{gagal} GAGAL')
    return gagal == 0


if __name__ == '__main__':
    raise SystemExit(0 if _uji() else 1)
