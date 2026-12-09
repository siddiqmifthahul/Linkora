# Linkora FILE

**Linkora FILE** adalah mode pada proyek **Linkora Chat** untuk mengirim pesan chat dan file melalui Arduino Uno menggunakan media bunyi/radio. Mode ini disebut "FILE" karena selain teks pendek, data dapat dipecah menjadi blok-blok dan dipancarkan sebagai pola Morse.

Dokumen ini hanya membahas mode **Linkora FILE**. Untuk mode OOK dan Morse, lihat `README.md`.

> **Status:** Driver utama mode ini, yaitu `filelink.py`, belum tersedia di repositori. Firmware `arduino/linkora_file.ino` tersedia, dan folder `if code/` berisi implementasi referensi encoder/decoder. Aplikasi belum dapat menjalankan mode FILE sampai `filelink.py` dan `errors.py` dilengkapi.

---

## Daftar isi

- [Konsep kerja](#konsep-kerja)
- [Status implementasi](#status-implementasi)
- [Perangkat yang dibutuhkan](#perangkat-yang-dibutuhkan)
- [Struktur berkas terkait](#struktur-berkas-terkait)
- [Protokol firmware](#protokol-firmware)
- [Pola `!k`](#pola-k)
- [Format blok referensi](#format-blok-referensi)
- [Alur pengiriman](#alur-pengiriman)
- [Setelan](#setelan)
- [Instalasi dan menjalankan](#instalasi-dan-menjalankan)
- [Keamanan](#keamanan)
- [Troubleshooting](#troubleshooting)
- [Keterbatasan](#keterbatasan)

---

## Konsep kerja

Arduino Uno tidak memahami teks atau file secara langsung. Laptop mengirimkan pola bunyi ke Uno melalui USB serial, lalu Uno memainkan pola tersebut sebagai nada. Di sisi penerima, Uno mendengarkan nada, mengubahnya kembali menjadi titik dan garis, lalu melaporkannya ke laptop sebagai teks per baris.

```text
┌────────────┐   USB serial   ┌───────────┐   bunyi/radio   ┌───────────┐   USB serial   ┌────────────┐
│ Laptop A   │ ─────────────> │  Uno A    │ ──────────────> │  Uno B    │ ─────────────> │ Laptop B   │
│ Linkora    │                │ firmware  │                 │ firmware  │                │ Linkora    │
│ FILE       │ <───────────── │ pengirim  │ <────────────── │ penerima  │ <───────────── │ FILE       │
└────────────┘   laporan      └───────────┘   bunyi/radio   └───────────┘   laporan      └────────────┘
```

Karakteristik mode FILE:

- Komunikasi **half-duplex**: satu pihak memancar, pihak lain mendengar.
- Data dipecah menjadi blok-blok.
- Setiap blok memiliki nomor dan CRC-8.
- Tidak ada ACK otomatis seperti mode OOK.
- Jika ada blok rusak, penerima memberi tahu nomor blok yang kurang, lalu pengirim dapat memilih **Kirim ulang blok**.
- PTT pada HT diatur manual melalui aba-aba di aplikasi, kecuali jalur **Tanpa HT**.

---

## Status implementasi

| Komponen | Berkas | Status |
|---|---|---|
| Firmware mode FILE | `arduino/linkora_file.ino` | Tersedia |
| Driver laptop/GUI | `filelink.py` | **Belum tersedia** |
| GUI Linkora Chat | `linkora_chat.py` | Tersedia, tetapi mengimpor `filelink` |
| Encoder/decoder referensi | `if code/lf_kode.py` | Tersedia |
| Encoder/decoder versi cepat | `if code/lf_kode_versi_lebih_cepat.py` | Tersedia |
| Exception bersama | `errors.py` | **Belum tersedia** |
| Pengujian | `tests/` | Belum tersedia |

`linkora_chat.py` mengharapkan `filelink.py` menyediakan:

- Kelas `FileLink`
- Event: `FileReady`, `PttTekan`, `PttLepas`, `BlokMulai`, `TxSelesai`, `TxGagal`, `TxBatal`, `ChatMasuk`, `ChatBersambung`, `Ulang`, `SimpanGagal`, `SetelanKembali`, `FileInfo`, `BlokOk`, `BlokRusak`, `FileSelesai`, `FileSebagian`
- Konstanta `SPEEDS`, `SPEEDS_TANPA_HT`, `MAX_CHAT_BYTES`
- Fungsi `plan_chat`, `plan_file`, `send_text`, `send_file`, `resend_blocks`, `cancel`, `ptt_siap`, `hitung_mundur`, `progress`, `blok_kurang`, `set_folder`, `set_speed`, `chat_bits`, `keying_bits`, `batas_unit_tot`

Tanpa modul tersebut, pemilihan mode **Linkora FILE** di aplikasi tidak dapat berjalan.

---

## Perangkat yang dibutuhkan

- Dua Arduino Uno, atau satu Uno dan satu perangkat seberang yang kompatibel.
- Kabel USB untuk setiap Uno.
- Buzzer, speaker, atau jalur audio ke HT.
- Mikrofon atau koneksi audio dari HT ke pin `A0` Arduino.
- Ground bersama antara Arduino dan perangkat audio.
- HT atau kabel audio jika memakai jalur **Lewat HT**.
- Python 3.9+ dan dependensi proyek.

Firmware memakai konfigurasi bawaan:

| Parameter | Nilai bawaan |
|---|---|
| Baud serial | 9600 |
| Pin TX | `D3` |
| Pin RX | `A0` |
| Frekuensi nada | 1200 Hz |
| Unit waktu | 250 ms |
| Tahan deteksi | 120 ms |
| Ambang deteksi | 40 |
| Mode deteksi | FILTER |
| Aktif | 0 |
| Buzzer | 0 (pasif) |

---

## Struktur berkas terkait

```text
Linkora/
├── arduino/
│   └── linkora_file.ino        # Firmware mode FILE
├── if code/
│   ├── lf_kode.py              # Encoder/decoder blok referensi
│   └── lf_kode_versi_lebih_cepat.py
├── linkora_chat.py             # GUI dan integrasi mode
├── media.py                    # Baca, kompres, simpan file
└── filelink.py                 # Driver mode FILE (belum tersedia)
```

Catatan:

- `arduino/linkora_file.ino` harus di-upload ke Uno.
- Arduino IDE umumnya meminta folder sketch bernama sama dengan file `.ino`. Jika perlu, pindahkan menjadi `arduino/linkora_file/linkora_file.ino`.
- Folder `if code/` adalah eksperimen mandiri dan tidak diimpor langsung oleh GUI.
- `filelink.py` seharusnya menjadi lapisan yang menghubungkan GUI dengan firmware dan format blok.

---

## Protokol firmware

Firmware `linkora_file.ino` berbicara dengan laptop menggunakan **teks per baris** pada 9600 baud. Tidak ada frame biner di mode ini.

### Perintah dari laptop ke Uno

| Perintah | Fungsi |
|---|---|
| `!info` | Menampilkan versi, mode, ambang, frekuensi, unit, tahan, aktif, buz, dan loop |
| `!mode N` | Mengatur mode deteksi: `0` DIGITAL, `1` AMPLITUDO, `2` FILTER |
| `!ambang N` | Mengatur ambang deteksi |
| `!frek N` | Mengatur frekuensi nada (300–4000 Hz) |
| `!unit N` | Mengatur unit waktu (40–400 ms) |
| `!tahan N` | Mengatur waktu tahan deteksi (10–300 ms) |
| `!aktif N` | Mengatur level aktif digital: `0` atau `1` |
| `!buz N` | Mengatur keluaran buzzer: `0` pasif, `1` aktif |
| `!kal` | Kalibrasi ambang selama 3 detik |
| `!lihat` | Menampilkan nilai deteksi selama 3 detik |
| `!nada` | Memancarkan nada uji selama 3 detik |
| `!sapu` | Menyapu frekuensi 1000–4000 Hz |
| `!durasi` | Menampilkan durasi bunyi yang diterima |
| `!loop` | Mengaktifkan mode loop: buzzer ikut mendengar saat memancar |
| `!reset` | Mengembalikan setelan bawaan |
| `!k <pola>` | Memainkan pola bunyi |

Semua perintah diakhiri newline `\n`. Firmware mengabaikan `\r`.

### Laporan dari Uno ke laptop

| Laporan | Arti |
|---|---|
| `@P` | Awal blok / nada pembuka terdeteksi |
| `@G <titik-garis>` | Satu kelompok Morse diterima |
| `@S` | Jeda kata terdeteksi |
| `@E` | Akhir blok terdeteksi |
| `PERINGATAN: ...` | Suara terus-menerus atau kondisi tidak normal |
| `OK` | Pola `!k` selesai dimainkan |
| `@G X` | Kelompok terlalu panjang / overflow |

Penerima mengubah durasi bunyi menjadi:

- Titik `.` jika durasi pendek.
- Garis `-` jika durasi panjang.
- Jeda kata `_` jika hening cukup lama.
- `@P` jika ada nada pembuka panjang.
- `@E` jika hening akhir blok cukup lama.

---

## Pola `!k`

Perintah `!k` memainkan pola bunyi. Karakter pola yang dikenali firmware:

| Karakter | Arti |
|---|---|
| `P` | Nada pembuka 6 unit, lalu jeda 3 unit |
| `.` | Titik: nada 1 unit |
| `-` | Garis: nada 3 unit |
| spasi | Jeda antar kelompok 3 unit |
| `_` | Jeda kata 4 unit, sehingga total jeda kata 7 unit |

Contoh:

```text
!k P . - . - . _
```

Artinya: nada pembuka, lalu kelompok `.-.-.` (tanda `+` dalam Morse), lalu jeda kata.

Firmware menambahkan jeda 3 unit di akhir kelompok. Satu baris `!k` sebaiknya tidak lebih dari 60–63 karakter agar aman terhadap buffer serial.

### Hubungan dengan kecepatan

Durasi bunyi dihitung dari `unit`:

- Titik = `1 × unit`
- Garis = `3 × unit`
- Jeda antar elemen = `1 × unit`
- Jeda antar kelompok = `3 × unit`
- Jeda kata = `7 × unit`

Semakin kecil `unit`, semakin cepat pengiriman, tetapi semakin mudah terganggu noise. Nilai `tahan` harus cukup kecil dibanding `unit`; GUI memperingatkan jika `tahan > unit - 40`.

---

## Format blok referensi

Bagian ini menjelaskan format yang dipakai oleh eksperimen di `if code/lf_kode.py` dan `if code/lf_kode_versi_lebih_cepat.py`. Format final di `filelink.py` harus dipastikan cocok dengan versi yang dipakai kedua ujung.

### Struktur umum

Satu blok terdiri dari beberapa kelompok Morse:

```text
[tipe] [nomor: 2 kelompok 4 elemen] [info opsional] [isi] [CRC-8: 2 kelompok 4 elemen]
```

- Setiap kelompok 4 elemen mewakili satu nibble (4 bit).
- `.` = bit 0, `-` = bit 1.
- Nomor blok 0–255.
- CRC-8 dihitung dari tipe, nomor, info tambahan, dan isi.
- Blok yang rusak ditolak dan dilaporkan sebagai `[RUSAK]`.

### Mode isi

| Mode | Kode | Isi per blok | Keterangan |
|---|---|---|---|
| ANGKA | `A` | 18 byte | Hanya `0-9`, `,`, `.`, `-`, newline, spasi |
| TEKS | `T` | 20 byte | Morse internasional, huruf kecil, newline, karakter khusus |
| BINER | `B` | 10 byte | Setiap byte menjadi 8 elemen |

Mode dipilih otomatis berdasarkan isi yang paling cepat, atau dapat ditentukan manual.

### Referensi `lf_kode.py`

- Blok 0 adalah kepala file berisi nama, mode, jumlah blok, CRLF, dan panjang asli.
- Blok data diberi nomor mulai 1.
- Maksimal 255 blok.
- CRC-8 memakai polinomial `0x07`.
- Nama file dibersihkan dari path dan karakter `/`.

### Referensi `lf_kode_versi_lebih_cepat.py`

Versi ini menambahkan:

- Blok nama terpisah dengan tipe `--`.
- Blok chat dengan tipe `..` dan `.--` untuk chat bersambung.
- Chat dipecah maksimal 40 byte per blok.
- Blok 1 membawa jumlah blok dan kode ekstensi.
- Ekstensi yang didukung: `''`, `.csv`, `.txt`, `.json`, `.log`, `.md`, `.dat`, `.bin`.
- Header file dipersingkat untuk mengurangi waktu pancar.

Contoh tipe blok:

| Tipe | Arti |
|---|---|
| `H` | Kepala file |
| `A` / `T` / `B` | Blok data ANGKA / TEKS / BINER |
| `--` | Blok nama file |
| `..` | Blok chat |
| `.--` | Blok chat lanjutan |

> Karena `filelink.py` belum ada, jangan menganggap format di atas sebagai kontrak final. Gunakan sebagai referensi untuk memahami cara kerja dan untuk mengembangkan driver yang hilang.

---

## Alur pengiriman

### 1. Koneksi

1. Upload `linkora_file.ino` ke Arduino.
2. Tutup Serial Monitor Arduino IDE.
3. Jalankan aplikasi.
4. Pilih mode **Linkora FILE**.
5. Pilih port dan baud 9600.
6. Tekan **Hubungkan**.

Aplikasi akan mengirim `!info` dan menunggu balasan firmware. Setelah firmware terdeteksi, status berubah menjadi terhubung.

### 2. Kirim chat

1. Tulis pesan.
2. Aplikasi membuat rencana blok.
3. Jika memakai HT, aplikasi menampilkan aba-aba **TEKAN & TAHAN PTT**.
4. Tekan PTT atau klik tombol konfirmasi sesuai setelan.
5. Blok dipancarkan satu per satu.
6. Setelah selesai, aplikasi menampilkan **LEPAS PTT**.

### 3. Kirim file

1. Tekan tombol klip kertas.
2. Pilih file.
3. Aplikasi menampilkan ukuran, mode, jumlah blok, dan perkiraan waktu.
4. Konfirmasi pengiriman.
5. Ikuti aba-aba PTT jika memakai HT.
6. Setelah selesai, penerima menyimpan file ke folder hasil.

### 4. Terima file

1. Penerima mendengar pola blok.
2. Uno melaporkan `@P`, `@G`, `@S`, dan `@E`.
3. Aplikasi menyusun kembali blok.
4. Jika semua blok lengkap dan CRC cocok, file disimpan.
5. Jika ada blok kurang atau rusak, aplikasi menampilkan nomor blok yang perlu dikirim ulang.

### 5. Kirim ulang blok

1. Penerima mencatat nomor blok yang rusak.
2. Pengirim membuka **Kirim ulang blok** pada kartu file.
3. Masukkan nomor blok, misalnya `2,5`.
4. Aplikasi memancarkan ulang blok tersebut.

Mode FILE tidak memiliki ACK otomatis, jadi keberhasilan pengiriman perlu dipastikan dari laporan penerima.

---

## Setelan

Setelan mode FILE dapat dibuka dari tombol **Setelan** di sidebar.

| Setelan | Fungsi |
|---|---|
| Jalur | **Lewat HT** atau **Tanpa HT** |
| TOT | Batas waktu pancar HT dalam detik |
| Kecepatan | Preset `SPEEDS` / `SPEEDS_TANPA_HT` dari `filelink.py` |
| Tunggu klik | Menunggu konfirmasi klik sebelum PTT |
| Folder hasil | Lokasi penyimpanan file yang diterima |

Nilai `unit`, `tahan`, `frek`, dan `ambang` dikirim ke firmware melalui panel perintah. Setelan kecepatan yang diubah saat terhubung akan dikembalikan ke nilai semula ketika koneksi diputus.

### Perkiraan waktu

Dengan `unit` 250 ms, satu blok dapat memakan waktu sekitar satu menit, tergantung jumlah elemen dan mode isi. File besar bisa memakan waktu sangat lama. Gunakan file kecil atau kompres gambar terlebih dahulu.

---

## Instalasi dan menjalankan

### 1. Pasang dependensi

Windows:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Dependensi saat ini:

```text
pyserial>=3.5
customtkinter>=5.2
pillow>=10.0
```

### 2. Lengkapi modul yang hilang

Sebelum menjalankan mode FILE, pastikan tersedia:

- `errors.py`
- `filelink.py`

### 3. Upload firmware

Buka `arduino/linkora_file.ino` di Arduino IDE, pilih board **Arduino Uno**, lalu upload.

Jika Arduino IDE menolak nama folder, susun ulang menjadi:

```text
arduino/linkora_file/linkora_file.ino
```

### 4. Jalankan aplikasi

```bash
python linkora_chat.py
```

Pilih mode **Linkora FILE**, port Arduino, baud 9600, lalu hubungkan.

---

## Keamanan

- Setiap blok memiliki CRC-8; blok yang tidak cocok ditolak.
- Nama file dari pihak lawan dibersihkan sebelum disimpan.
- File tidak menimpa file lama.
- File berisiko seperti `.exe`, `.bat`, `.ps1`, dan `.scr` diberi peringatan.
- File tidak dibuka otomatis.
- Ukuran gambar yang dipratinjau dibatasi.

Mode ini **tidak menyediakan enkripsi atau autentikasi**. Siapa pun yang dapat mendengar kanal radio berpotensi menerima data. Jangan gunakan untuk informasi rahasia.

---

## Troubleshooting

### Firmware tidak terdeteksi

- Pastikan sketch `linkora_file.ino` sudah di-upload.
- Pastikan baud 9600.
- Tutup Serial Monitor atau aplikasi lain yang memakai port.
- Coba tekan `!info` dari panel perintah.
- Pastikan driver USB serial terpasang.

### Blok sering rusak

- Turunkan kecepatan dengan memperbesar `unit`.
- Sesuaikan `ambang` melalui `!ambang`.
- Pastikan ground Arduino dan perangkat audio tersambung.
- Atur volume audio agar tidak terlalu kecil atau terlalu besar.
- Jauhkan kabel audio dari sumber noise.
- Gunakan mode FILTER atau AMPLITUDO sesuai perangkat.

### PTT tidak berfungsi

- Pastikan jalur **Lewat HT** dipilih.
- Periksa kabel PTT dan ground.
- Isi TOT agar HT tidak berhenti di tengah pengiriman.
- Ikuti aba-aba **TEKAN** dan **LEPAS** di aplikasi.

### Setelan tidak kembali setelah koneksi diputus

Aplikasi mencoba mengembalikan `unit` dan `tahan` ke nilai semula. Jika gagal, periksa dengan `!info`, lalu setel ulang secara manual melalui panel perintah.

### Muncul pesan "Ulang"

Pesan yang sama persis diterima lagi. Kemungkinan pengirim memang mengulang pesan, atau ada pantulan. Aplikasi menganggapnya sebagai kiriman ulang.

### File tersimpan sebagian

Berarti ada blok yang belum diterima. Catat nomor blok yang kurang, lalu minta pengirim menggunakan **Kirim ulang blok**.

---

## Keterbatasan

- `filelink.py` belum tersedia, sehingga mode FILE belum dapat dijalankan.
- `errors.py` juga belum tersedia, sehingga aplikasi gagal impor.
- Tidak ada ACK otomatis; pemulihan dilakukan manual dengan kirim ulang blok.
- Komunikasi half-duplex.
- Kecepatan sangat bergantung pada `unit`, kondisi radio, dan noise.
- File besar membutuhkan waktu lama.
- Belum ada enkripsi atau autentikasi.
- Format blok final harus diselaraskan antara `filelink.py`, `if code/`, dan firmware.
- Folder `tests/` belum tersedia.

---

## Rencana pengembangan

1. Melengkapi `errors.py` dan `filelink.py`.
2. Menyatukan format blok antara driver, firmware, dan eksperimen `if code/`.
3. Menambahkan pengujian unit untuk encoder, decoder, CRC, dan reassembler blok.
4. Menambahkan simulasi penerima tanpa hardware.
5. Memperbaiki penanganan timeout dan pemulihan koneksi.
6. Menambahkan dokumentasi format blok final.

---

## Lisensi

Belum ada berkas lisensi di repositori ini. Tambahkan lisensi sebelum proyek didistribusikan atau digunakan oleh pihak lain.
