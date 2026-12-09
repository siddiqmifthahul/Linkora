# Linkora Chat v0.6

Aplikasi desktop untuk mengirim **teks, file, dan gambar** tanpa internet. Laptop mengirim data ke
Arduino Uno lewat USB, lalu Uno mengubahnya menjadi **bunyi** dan mengirimnya ke Uno seberang.

```
Laptop A --USB--> Uno A --bunyi (jumper / HT)--> Uno B --USB--> Laptop B
```

> **Baru di v0.6 (tampilan baru, mode gelap):** tata letak ala aplikasi chat desktop, dengan **sidebar**
> (logo, kartu posko, panel koneksi) di kiri dan percakapan di kanan. Warnanya hitam + toska dari logo.
> Di bawah header ada **pita sinyal** yang menggambar gelombang OOK dari bit asli data yang sedang
> dipancarkan (kuning saat kirim ulang). Pesan yang diterima posko seberang ditandai **✓✓**, pesan gagal
> punya tombol **Pancarkan ulang**, dan tombol kirim berupa ikon bulat di kanan kolom ketik. Font Archivo
> dan Chakra Petch ikut dibawa di `assets/fonts` (lisensi OFL).
>
> **Baru di v0.5 (tampilan "Indigo malam"):** header dengan indikator **Mengudara / Mendengar**,
> pengaturan port di tombol **Pengaturan**, gelembung pesan dengan **jejak bit** (bit asli pesan, menyala
> saat dipancarkan), bilah transmisi (bagian, percobaan, sisa waktu), latar bertekstur gelombang, dan pesan
> gagal yang bisa diketuk untuk dipancarkan ulang. Lampiran lewat tombol **+**, kirim lewat **Pancarkan**.
>
> **Baru di v0.4:** firmware `arduino/linkora_tahap1/` membuat Uno menjadi modem dengan **checksum,
> ACK, dan kirim ulang** (maks 3 kali). Aplikasi menunggu laporan **STATUS** dari Uno sebelum
> mengirim frame berikutnya, jadi tulisan "Terkirim" sekarang berarti **ACK dari Uno seberang sudah
> diterima**. Pengiriman lewat bunyi lambat: sekitar **9 detik per 48 byte** (mode OOK).
>
> Sketch lama `arduino/linkora_echo/` masih ada untuk uji USB saja (Uno memantulkan data).

## Daftar isi

1. [Panduan cepat](#1-panduan-cepat)
2. [Memasang aplikasi](#2-memasang-aplikasi)
3. [Mencoba tanpa Arduino (mode uji)](#3-mencoba-tanpa-arduino-mode-uji)
4. [Menyiapkan Arduino](#4-menyiapkan-arduino)
5. [Menghubungkan aplikasi ke Arduino](#5-menghubungkan-aplikasi-ke-arduino)
6. [Mengirim teks, file, dan gambar](#6-mengirim-teks-file-dan-gambar)
   - 6a. [Mode Morse (firmware linkora_ht)](#6a-mode-morse-firmware-linkora_ht)
   - 6b. [Mode Linkora FILE (firmware linkora_file)](#6b-mode-linkora-file-firmware-linkora_file)
7. [Arti tampilan di layar](#7-arti-tampilan-di-layar)
8. [Mempercepat pengiriman (ganti baud)](#8-mempercepat-pengiriman-ganti-baud)
9. [Batasan aplikasi](#9-batasan-aplikasi)
10. [Pemecahan masalah](#10-pemecahan-masalah)
11. [Daftar uji dengan Arduino asli](#11-daftar-uji-dengan-arduino-asli)
12. [Membuat file .exe](#12-membuat-file-exe)
13. [Untuk pengembang](#13-untuk-pengembang)

---

## 1. Panduan cepat

Kalau aplikasi dan sketch sudah terpasang, ini seluruh langkahnya:

1. Colok Arduino ke laptop dengan kabel USB.
2. Pastikan Serial Monitor di Arduino IDE **sudah ditutup**.
3. Buka aplikasi, pilih port, lalu pastikan Baud **9600**.
4. Klik **Hubungkan** dan tunggu sampai status menjadi hijau **Terhubung** (sekitar 2 detik).
5. Ketik pesan lalu tekan Enter, atau klik **+** lalu pilih **Kirim gambar** / **Kirim file**.

Belum pernah memasang? Mulai dari bagian 2.

---

## 2. Memasang aplikasi

Cukup dilakukan **satu kali** di tiap laptop.

### Langkah 1: pastikan Python terpasang

Buka terminal (di VS Code: menu **Terminal → New Terminal**), lalu jalankan:

```powershell
python --version
```

Harus muncul `Python 3.10` atau lebih baru. Kalau muncul error, unduh Python dari
[python.org](https://www.python.org/downloads/). Saat memasang, **centang "Add python.exe to PATH"**.

### Langkah 2: masuk ke folder aplikasi

```powershell
cd D:\.vscode\LinkoraChatV.3
```

### Langkah 3: buat lingkungan Python khusus aplikasi ini

```powershell
python -m venv .venv
```

Langkah ini membuat folder `.venv`. Lewati kalau folder itu sudah ada.

### Langkah 4: pasang komponen yang dibutuhkan

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Butuh internet, dan biasanya selesai dalam 1 sampai 2 menit.

### Langkah 5: jalankan aplikasi

```powershell
.venv\Scripts\python.exe linkora_chat.py
```

Jendela Linkora Chat akan terbuka. Perintah pada langkah 5 inilah yang dipakai setiap kali ingin
membuka aplikasi (jalankan dari folder aplikasi).

---

## 3. Mencoba tanpa Arduino (mode uji)

Semua fitur bisa dicoba tanpa Arduino:

1. Buka aplikasi.
2. Klik daftar **Port**, lalu pilih **Mode uji tanpa Arduino (loopback)**.
3. Klik **Hubungkan**. Status akan menjadi hijau **Terhubung**.
4. Coba kirim teks, file, dan gambar.

Label di atas berubah menjadi **"Mode uji - tanpa Arduino"**, dan pesan balasan diberi nama
**"Loopback (echo)"**. Pada mode ini data dipantulkan oleh aplikasi itu sendiri, jadi **keberhasilan di
mode uji belum membuktikan apa pun tentang Arduino atau kabelnya**. Mode ini tidak pernah dipilih otomatis.

---

## 4. Menyiapkan Arduino

### Langkah 1: pasang Arduino IDE

Unduh dari [arduino.cc](https://www.arduino.cc/en/software) dan pasang dengan pengaturan bawaan.

### Langkah 2: colok Arduino dan cari nomor port-nya

1. Colok Arduino Uno dengan kabel USB. **Pakai kabel data**, karena sebagian kabel murah hanya bisa
   mengisi daya.
2. Buka **Device Manager**, lalu buka **Ports (COM & LPT)**.
3. Harus ada baris seperti `Arduino Uno (COM3)` atau `USB-SERIAL CH340 (COM3)`. Ingat nomor COM-nya.

Kalau tidak muncul atau ada tanda seru kuning: Uno klon biasanya memakai chip CH340 dan perlu driver
CH340 terpisah. Coba juga kabel atau lubang USB lain.

### Langkah 3: upload firmware

**Untuk kirim ke Uno seberang (v0.4):** buka `arduino\linkora_tahap1\linkora_tahap1.ino`.
Di `config.h`, atur `NODE_ID 1` / `PEER_ID 2` untuk Uno A, lalu `NODE_ID 2` / `PEER_ID 1` untuk Uno B.
Upload ke masing-masing Uno. Perintah uji tanpa aplikasi (Serial Monitor 9600, line ending Newline):
`!info`, `!kal`, `!nada`, `!uji`.

**Untuk uji USB saja (echo):** ikuti langkah di bawah.

1. Pastikan aplikasi Linkora Chat dalam keadaan **Terputus** atau ditutup.
2. Di Arduino IDE, buka file `arduino\linkora_echo\linkora_echo.ino`.
3. Pilih **Tools → Board → Arduino AVR Boards → Arduino Uno**.
4. Pilih **Tools → Port →** COM yang tadi terlihat.
5. Klik **Upload** (tombol panah kanan), lalu tunggu sampai muncul **Done uploading**.

> Sketch lama dari v0.2 **tidak bisa dipakai**, karena memantulkan per baris teks. Versi ini memakai
> frame biner, jadi sketch harus diganti dengan yang ada di folder ini.

### Langkah 4: uji sketch tanpa aplikasi (sangat disarankan)

Langkah ini memisahkan masalah: kalau gagal di sini, penyebabnya bukan aplikasi.

1. Buka **Tools → Serial Monitor**.
2. Atur baud ke **9600**.
3. Ketik `halo` lalu tekan Enter. Harus muncul `halo` kembali.
4. **Tutup Serial Monitor.** Satu port hanya bisa dipakai satu program.

Sketch ini sengaja tidak menampilkan teks sapaan, jadi layar kosong sebelum kamu mengetik itu normal.

---

## 5. Menghubungkan aplikasi ke Arduino

1. Pastikan Arduino tercolok dan Serial Monitor sudah ditutup.
2. Buka aplikasi. Panel koneksi (**Port Arduino**, **Kecepatan (baud)**, **Hubungkan**) ada di sidebar kiri.
   Klik tombol **cari ulang port** (ikon panah melingkar di samping daftar port). Port Arduino biasanya
   terpilih otomatis. Kalau tidak, pilih sesuai nomor di Device Manager.
3. Atur **Baud = 9600**, harus sama dengan `SERIAL_BAUD` di `config.h` (atau `BAUD_RATE` di sketch echo).
4. Klik **Hubungkan**. Setelah terhubung, panel koneksi berubah jadi ringkasan (misalnya `COM3, 9600 baud`)
   dengan tombol **Ganti port** dan **Putuskan**. Tombol gerigi di kanan atas menyembunyikan atau
   menampilkan panel ini.

Keadaan koneksi terlihat di tiga tempat: titik di avatar posko (sidebar), teks di bawah nama posko
(header), dan **pita sinyal** di bawah header.

| Yang terlihat | Artinya |
|---|---|
| Pita **Menyiapkan**, "Menunggu Arduino" | Normal, sekitar 2 detik. Arduino Uno me-restart sendiri setiap port dibuka. |
| Pita **Menyiapkan**, "Mengecek Arduino" | Aplikasi mengirim data uji dan menunggu balasannya. |
| Titik toska, pita **Mendengar** | Berhasil. Arduino membalas dan siap dipakai. |
| Titik kuning, pita kuning **Tanpa balasan** | Port terbuka tetapi Arduino tidak membalas. Lihat [bagian 10](#10-pemecahan-masalah). |
| Pita **Radio mati**, header "Koneksi bermasalah" | Port gagal dibuka atau kabel tercabut. Baca pesan merah di chat. |

---

## 6. Mengirim teks, file, dan gambar

### Mengirim teks

Ketik di kolom bawah, lalu tekan **Enter** atau klik tombol bulat toska (ikon pesawat kertas). Angka seperti
`12 / 1000 byte` di samping kolom
menunjukkan jumlah byte yang terpakai. Huruf biasa bernilai 1 byte, sedangkan emoji dan huruf khusus
bisa lebih dari 1 byte.

Pesan kamu muncul di kanan (toska), lalu pantulannya muncul di kiri dengan nama **Arduino (echo)**.
Nama itu menandakan pesan tersebut adalah pantulan pesanmu sendiri, **bukan balasan dari orang lain**.

### Mengirim file (PDF, dokumen, ZIP, dan jenis lainnya)

1. Klik ikon **klip kertas → Kirim file**, lalu pilih filenya (maksimal **256 KB**).
2. Periksa ukuran dan perkiraan waktu kirim di jendela konfirmasi.
3. Klik **Pancarkan**.

File dikirim apa adanya, tanpa diubah.

### Mengirim gambar

1. Klik ikon **klip kertas → Kirim gambar**, lalu pilih gambarnya (JPG, PNG, BMP, GIF, atau WEBP).
2. Tunggu sebentar selagi gambar diproses. Jendela konfirmasi akan menampilkan pratinjaunya.
3. Pilih salah satu:

| Pilihan | Hasilnya | Kapan muncul |
|---|---|---|
| **Kirim versi kompres** | Dikecilkan menjadi sekitar 16 KB atau kurang, dengan sisi terpanjang maksimal 640 piksel. Selalu menjadi JPG. Data EXIF, termasuk lokasi GPS, ikut terhapus. | Kalau gambar lebih besar dari 16 KB |
| **Kirim gambar asli** | Dikirim persis seperti aslinya. Lebih lambat. | Kalau gambar tidak lebih dari 256 KB |

Foto dari ponsel biasanya berukuran beberapa MB, jadi hanya versi kompres yang bisa dikirim.

> **Catatan GIF:** versi kompres hanya menyimpan satu gambar diam. Kalau animasinya penting, pilih
> "Kirim gambar asli".

### Selama file dikirim

- Gelembung di kanan menampilkan jejak bit yang menyala sesuai progres.
- **Pita sinyal** di bawah header menggambar gelombang dari bit data yang sedang dipancarkan: bagian yang
  sudah terkirim berwarna toska, garis tegak menandai posisi sekarang. Di kanan ada sisa waktu, bagian,
  dan percobaan. Saat Uno mengirim ulang (percobaan 2 atau 3), pita berubah kuning.
- Klik **Batal** untuk menghentikan pengiriman.
- Teks dan file lain **ditolak dulu** sampai pengiriman selesai, karena satu jalur serial hanya bisa dipakai
  satu pengiriman pada satu waktu. Yang ditolak akan memunculkan pesan merah yang menjelaskan alasannya.

### Di mana file yang diterima disimpan?

```
C:\Users\<nama kamu>\LinkoraChat\Diterima
```

Klik **Buka folder file diterima** di bawah sidebar, atau **Buka folder** di kartu file. Gambar juga ditampilkan
langsung di chat. Aturan penyimpanannya:

- File **tidak pernah menimpa** file lama. Kalau namanya sama, menjadi `foto (1).jpg`.
- File **tidak pernah dibuka otomatis**.
- Jenis file yang bisa menjalankan program (seperti `.exe` dan `.bat`) diberi peringatan kuning. Jangan
  dibuka kalau pengirimnya tidak dikenal.

---

## 6a. Mode Morse (firmware linkora_ht)

Aplikasi juga bisa menjadi antarmuka firmware **`arduino/linkora_ht/`** (kode Morse lewat buzzer dan HT).
Firmware ini bicara **teks per baris**, bukan frame biner, dan **tidak memakai ACK**.

### Cara pakai

1. Upload `arduino/linkora_ht/linkora_ht.ino` ke Uno (setelan `!unit`, `!frek`, dan seterusnya
   tersimpan di EEPROM Uno).
2. Di kartu koneksi, pilih **Mode firmware → Morse (linkora_ht)**. Pilihan ini disimpan di
   `%USERPROFILE%\LinkoraChat\setelan.json`, jadi saat aplikasi dibuka lagi mode-nya tetap sama.
3. Pilih port, baud **9600**, lalu **Hubungkan**. Aplikasi menunggu Uno selesai reset (±2 detik), mengirim
   `!info`, dan memastikan balasannya berisi `Linkora HT v`. Kalau tidak, muncul pesan
   **"Firmware bukan linkora_ht"** dan koneksi diputus.
4. Ketik pesan, lalu tekan Enter atau tombol pancarkan.

### Aturan pesan

| Aturan | Keterangan |
|---|---|
| Huruf yang dipancarkan | `A-Z`, `0-9`, spasi, dan `. , ? ! - /`. Huruf kecil otomatis jadi kapital |
| Karakter lain | Dibuang. Penghitung di kolom ketik menulis "N dibuang", dan ada catatan di chat |
| Panjang | Maks **60 karakter** (lebih dari itu dipotong) |
| Antrean | Satu pesan dipancarkan pada satu waktu. Pesan berikutnya menunggu baris `KIRIM: selesai` dari Uno |
| File dan gambar | **Tidak tersedia** (tombol klip kertas nonaktif). Kirim file lewat `tools/linkora_file/` + firmware `linkora_file` |

### Status gelembung pesan keluar

| Status | Artinya |
|---|---|
| **Antre** | Menunggu giliran, atau sudah ditulis ke Uno tetapi Uno belum mulai |
| **Memancarkan N%** | Uno melapor `KIRIM: <teks>`. Persen dihitung dari perkiraan lama pancaran |
| **Dipancarkan, X detik** | Uno melapor `KIRIM: selesai`. **Bukan jaminan diterima**, karena tanpa ACK |
| **Tanpa balasan** (merah) | Uno tidak melapor dalam batas waktu (lama pancaran + 15 detik). Ada tombol **Pancarkan ulang** |

Pesan masuk (`TERIMA: <teks>`) muncul sebagai gelembung dari Posko seberang. Baris `PERINGATAN: ...` dari Uno
muncul sebagai kotak kuning di atas chat. Jejak bit di gelembung dan pita sinyal menggambar pola nyala/mati
Morse yang sebenarnya (nada pembuka, titik, garis).

### Panel Morse (kalibrasi tanpa Serial Monitor)

Di sidebar ada **Panel Morse**: tombol `!info`, `!lihat`, `!nada`, `!kal`, dan kolom perintah (pilih
`!ambang`, `!unit`, `!tahan`, `!mode`, atau `!ulang`, ketik angkanya, lalu Enter). Semua balasan Uno tampil di
log panel. Perkiraan waktu dan batas waktu otomatis mengikuti `unit` dan `ulang` yang dilaporkan Uno.

> Ingat: `!unit` dan `!frek` harus **sama di dua Uno**. Ubah di kedua posko.

### Mode uji Morse (tanpa Arduino)

Pilih mode Morse lalu port **Mode uji tanpa Arduino**. Aplikasi memakai Uno tiruan (unit 40 ms supaya cepat)
yang memantulkan setiap pesan kembali sebagai pesan masuk.

---

## 6b. Mode Linkora FILE (firmware linkora_file)

Mode ini mengirim **chat dan file** lewat firmware **`arduino/linkora_file/`**. Format bunyinya sama persis
dengan script CMD di `tools/linkora_file/` (versi lebih cepat), jadi satu posko boleh memakai aplikasi dan
posko lain memakai CMD. **Tidak ada ACK**: "Dipancarkan" belum tentu diterima.

### Cara pakai

1. Tutup Serial Monitor dan script CMD yang memakai port yang sama.
2. Di kartu koneksi pilih **Mode firmware → Linkora FILE**, pilih port, baud **9600**, lalu **Hubungkan**.
   Aplikasi mengirim `!info` dan memastikan balasannya memuat `Linkora FILE`.
3. Tekan tombol **Setelan: ...** di bawah kartu koneksi (hanya muncul di mode Linkora FILE), lalu isi:

| Setelan | Keterangan |
|---|---|
| Jalur | **Lewat HT** (bawaan) atau **Tanpa HT** (buzzer ditempel ke mic). Lihat tabel di bawah |
| Kecepatan | **Aman (250/120)**, **Normal (150/100)**, dan khusus Tanpa HT **Cepat (80/30)**. Mengirim `!unit` + `!tahan`. **Wajib sama di kedua posko** |
| TOT HT | Hasil ukur TOT dalam detik. `0` = HT tanpa TOT. Kalau diisi, kiriman dipecah supaya tiap blok selesai sebelum TOT |
| Tunggu klik | Tiap blok mulai setelah kamu klik **PTT sudah ditekan, mulai** (setara `--enter` di CMD) |
| Folder hasil | Bawaan `%USERPROFILE%\LinkoraChat\hasil`. Chat masuk dicatat di `chat.txt` |

4. Ketik pesan (huruf besar/kecil, tanda baca, emoji; maks **160 byte**), atau klik tombol klip kertas →
   **Kirim file**. Dialog menampilkan mode (ANGKA/TEKS/BINER), jumlah blok, dan perkiraan waktu. Saat mengetik,
   penghitung menampilkan perkiraan langsung (contoh `65/160 byte · ±1 mnt 7 dtk · 2 bagian`). Pesan yang
   butuh lebih dari 2 menit diminta konfirmasi dulu.
5. Ikuti aba-aba besar di layar (disertai bunyi bip):

| Aba-aba | Tindakan |
|---|---|
| **TEKAN & TAHAN PTT** (toska) | Tekan dan tahan PTT HT pengirim |
| **TAHAN PTT** | Sedang memancarkan, jangan dilepas |
| **LEPAS PTT** (kuning) | Lepas. Kalau masih ada blok, ini hanya sebentar untuk mereset TOT |

| | Lewat HT | Tanpa HT |
|---|---|---|
| Aba-aba PTT, bip, jeda 3 detik | Ada | Tidak ada |
| TOT | Dipakai | Diabaikan, angkanya tetap tersimpan |
| Kecepatan Cepat (80/30) | Tidak ada | Ada |

Pindah dari Tanpa HT ke Lewat HT otomatis memilih kecepatan **Aman**. Kalau jalurnya Lewat HT dan TOT masih `0`,
aplikasi bertanya sekali per sesi koneksi sebelum memancar (**Isi TOT** / **Lanjut** / **Batal**).

**Unit/tahan dikembalikan otomatis.** Kalau kecepatan diubah lewat Setelan, nilai semula di Uno dikirim balik saat
koneksi diputus atau aplikasi ditutup, jadi kecepatan perlu dipilih lagi setiap kali terhubung. Nilai yang diketik
sendiri di panel (`!unit`, `!tahan`, `!reset`) dianggap permanen dan tidak dikembalikan. Kalau USB tercabut,
nilainya tidak sempat kembali; di sambungan berikutnya aplikasi mengingatkan bila unit bukan 250 di jalur Lewat HT.

Kirim gambar **dinonaktifkan** di mode ini karena terlalu lama. File maksimal 255 blok (sekitar 5000 karakter).

### Status gelembung

| Status | Artinya |
|---|---|
| **Antre** → **Menunggu PTT ditekan** → **Memancarkan (blok i/n)** | Urutan pengiriman. **Batal** berlaku setelah baris yang sedang dibunyikan Uno selesai |
| **Dipancarkan, X detik** | Semua blok selesai dibunyikan. Bukan jaminan diterima |
| **Gagal dipancarkan** | Uno tidak membalas `OK`, menyala ulang, atau blok tidak muat dalam TOT |
| **Kurang blok 2, minta kirim ulang** (di penerima) | Ada blok rusak/hilang (CRC tidak cocok) |
| **Tersimpan, CRC semua blok cocok** | File lengkap dan sudah disimpan |

Kalau penerima kekurangan blok, pengirim menekan **Kirim ulang blok** di kartu filenya lalu mengisi nomornya
(contoh `2,5`). Pembagian bloknya otomatis sama dengan kiriman pertama. Tombol ini hilang kalau aplikasi ditutup.

Chat yang **sama persis** dalam 90 detik dianggap kiriman ulang dan tidak ditampilkan lagi (sama seperti CMD).

### Panel dan mode uji

Panel Linkora FILE berisi `!info`, `!lihat`, `!nada`, `!kal`, dan kolom perintah (`!ambang N`, `!mode N`,
`!unit N`, `!tahan N`, `!frek N`, juga `!k P ... --- ...`). Aplikasi menolak `tahan` yang lebih besar dari
`unit − 40`. Perintah menunggu sampai pancaran selesai.

Port **Mode uji tanpa Arduino** memakai Uno tiruan (unit 80) yang mendengar bunyinya sendiri, jadi kiriman
memantul kembali sebagai pesan atau file masuk.

---

## 7. Arti tampilan di layar

| Yang terlihat | Artinya |
|---|---|
| Bubble hijau di kanan, nama **Kamu** | Pesan yang kamu kirim |
| Bubble abu-abu di kiri, nama **Arduino (echo)** | Pantulan pesanmu dari Arduino |
| Nama **Loopback (echo)** | Pantulan dari aplikasi sendiri (mode uji) |
| Tulisan miring di tengah | Informasi dari aplikasi |
| Tulisan merah tebal di tengah | Ada masalah. Baca isinya, biasanya berisi solusi. |

Status pada kartu file:

| Tulisan di kartu | Artinya |
|---|---|
| Selesai dikirim, menunggu echo... | Data sudah ditulis ke port, tetapi belum ada bukti diterima |
| Echo kembali utuh (CRC32 cocok) | Data kembali sama persis dengan yang dikirim. Inilah bukti jalurnya bekerja. |
| Tersimpan sebagai ..., CRC32 cocok | File masuk utuh dan sudah tersimpan |
| Gagal: Frame berhenti datang (timeout) | Ada data hilang di jalan. Kirim ulang filenya. |
| Gagal: CRC32 tidak cocok | Isi file rusak dan tidak disimpan. Kirim ulang filenya. |

---

## 8. Mempercepat pengiriman (ganti baud)

Baud adalah kecepatan jalur serial. Default 9600 paling aman, tetapi cukup lambat untuk file:

| Ukuran | 9600 baud | 115200 baud |
|---|---|---|
| 16 KB (gambar kompres) | sekitar 21 detik | sekitar 2 detik |
| 64 KB | sekitar 85 detik | sekitar 7 detik |
| 256 KB (batas maksimal) | sekitar 5,7 menit | sekitar 28 detik |

Angka di atas adalah **hitungan teoritis**, belum diukur pada Arduino asli.

Untuk mengganti ke 115200, **kedua sisi harus diubah**:

1. Di sketch, ubah menjadi `const unsigned long BAUD_RATE = 115200;`.
2. Klik Putuskan di aplikasi, lalu upload ulang sketch ke Arduino.
3. Di aplikasi, pilih Baud **115200**, lalu klik Hubungkan.

Kalau bagian ini gagal atau file sering rusak, kembali ke 9600.

> Dengan firmware `linkora_tahap1`, yang lambat adalah **jalur bunyi**, bukan USB. Menaikkan baud
> hampir tidak mempercepat pengiriman, jadi biarkan 9600. Kalau tetap ingin diubah, ganti `SERIAL_BAUD`
> di `config.h` dan pilih baud yang sama di aplikasi.

---

## 9. Batasan aplikasi

| Batasan | Nilai | Keterangan |
|---|---|---|
| Panjang teks | 1000 byte | Per pesan |
| Ukuran file | 256 KB | Per file, supaya waktu kirim tetap masuk akal |
| Jalur bunyi | Ada (firmware `linkora_tahap1`) | Lambat, sekitar 9 detik per 48 byte. Utamakan teks pendek. |
| ACK dan retry | Ada di Uno | Maks 3 percobaan per frame. Kalau tetap gagal, pengiriman dihentikan dan muncul pesan error. |
| Lawan bicara | Uno seberang | Harus memakai firmware yang sama, `NODE_ID`/`PEER_ID` berpasangan |
| Riwayat chat | Tidak disimpan | Hilang saat aplikasi ditutup. File di folder Diterima tetap ada. |
| Isi chat di layar | 500 baris terakhir | Supaya aplikasi tetap ringan |

---

## 10. Pemecahan masalah

| Gejala | Penyebab yang mungkin | Solusi |
|---|---|---|
| Port tidak muncul di daftar | Kabel hanya untuk mengisi daya, driver belum ada, atau daftar belum diperbarui | Ganti kabel data, pasang driver CH340 (untuk klon), lalu klik tombol cari ulang port |
| `Gagal membuka COMx ... Access is denied` | Port dipakai program lain | Tutup Serial Monitor dan program lain, lalu coba lagi |
| Kuning **Port terbuka, tanpa balasan** | Sketch belum di-upload, masih memakai sketch lama v0.2, atau baud berbeda | Ulangi [bagian 4](#4-menyiapkan-arduino), lalu samakan baud di aplikasi dan sketch |
| Upload sketch gagal | Aplikasi sedang memakai port | Klik **Putuskan** dulu, baru upload |
| File selalu gagal, tetapi teks pendek berhasil | Kabel atau baud terlalu tinggi kurang stabil | Turunkan ke 9600 dan coba kabel lain |
| Banyak "frame rusak" dibuang | Gangguan pada kabel atau baud tidak cocok | Samakan baud, ganti kabel, jangan pakai hub USB |
| Gambar ditolak: "bukan gambar yang didukung" | Format seperti HEIC dari iPhone, atau file rusak | Ubah dulu ke JPG atau PNG |
| "File terlalu besar" | Lebih dari 256 KB | Kompres atau pecah filenya. Untuk foto, pakai **klip kertas → Kirim gambar**. |
| Tombol kirim dan klip kertas abu-abu | Belum terhubung | Klik Hubungkan dulu |
| "Koneksi terputus" | Kabel tercabut | Colok lagi, klik tombol cari ulang port, lalu Hubungkan. Tidak perlu menutup aplikasi. |
| Huruf terlihat seperti Segoe UI biasa | Folder `assets/fonts` tidak ada atau bukan Windows | Pastikan folder `assets` ikut tersalin. Aplikasi tetap jalan dengan font bawaan. |
| Serial Monitor menampilkan karakter aneh | Normal saat aplikasi mengirim frame biner | Abaikan. Untuk tes dengan Serial Monitor, ketik teks secara manual. |
| Jendela tidak terbuka: `pySerial belum terpasang` | Komponen belum dipasang, atau paket `serial` yang salah terpasang | Ulangi langkah 4 di bagian 2. Kalau masih gagal, jalankan `.venv\Scripts\python.exe -m pip uninstall serial`, lalu pasang ulang. |
| `python` tidak dikenali | Python belum masuk PATH | Pasang ulang Python dan centang "Add python.exe to PATH" |
| "Firmware bukan linkora_ht" | Mode Morse dipilih, tetapi Uno berisi firmware lain, atau baud bukan 9600 | Upload `linkora_ht`, atau pilih mode **Linkora (OOK)** untuk `linkora_tahap1` |
| Mode Morse: pesan "Tanpa balasan" | Uno sibuk (`!sapu`, `!lihat`) atau kabel USB bermasalah | Lihat log Panel Morse, lalu tekan **Pancarkan ulang** |
| Mode Morse: dipancarkan tetapi tidak sampai | Tanpa ACK, jadi pengirim tidak tahu | Kalibrasi penerima (`!lihat`, `!ambang N`), samakan `!unit` di dua Uno |

Kalau masalah tidak ada di tabel, catat tiga hal berikut supaya mudah ditelusuri:

1. Teks error persisnya.
2. Langkah yang kamu lakukan.
3. Apakah uji Serial Monitor (bagian 4, langkah 4) berhasil.

---

## 11. Daftar uji dengan Arduino asli

**Aplikasi ini belum pernah diuji dengan Arduino asli.** Jalankan daftar ini saat perangkatnya tersedia,
mulai dari 9600 baud, dan catat hasilnya.

| Uji | Cara | Hasil yang diharapkan |
|---|---|---|
| Koneksi | Klik Hubungkan | Titik toska, pita **Mendengar** |
| Teks | Kirim `halo` | Muncul kembali sebagai Arduino (echo) |
| Karakter khusus | Kirim `é`, `日本語`, atau emoji | Kembali sama persis |
| Teks panjang | Kirim lebih dari 48 karakter | Kembali utuh |
| Teks berlebihan | Tempel lebih dari 1000 byte | Ditolak dengan pesan merah |
| File | Kirim PDF kecil | "Echo kembali utuh", dan file di folder Diterima bisa dibuka |
| Gambar kompres | Kirim foto ponsel | Pratinjau muncul, waktu kirim sekitar 20 detik pada 9600 baud |
| Batal | Klik Batal saat file dikirim | Berhenti, dan bisa langsung mengirim lagi |
| Kabel dicabut | Cabut USB saat mengirim file | Header "Koneksi bermasalah" dan muncul pesan jelas |
| Sambung ulang | Colok, cari ulang port, Hubungkan | Normal tanpa menutup aplikasi |
| Sketch salah | Upload sketch kosong, lalu Hubungkan | Pita kuning **Tanpa balasan** |
| Port dipakai | Buka Serial Monitor, lalu Hubungkan | Pesan error yang jelas |
| 115200 baud | Ikuti [bagian 8](#8-mempercepat-pengiriman-ganti-baud), lalu kirim file 64 KB | Echo kembali utuh |

---

## 12. Membuat file .exe

Supaya aplikasi bisa dipakai di laptop tanpa Python:

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller
```

```powershell
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --windowed --collect-data customtkinter --paths tools\linkora_file --add-data "assets;assets" --icon assets\linkora.ico --name LinkoraChat linkora_chat.py
```

`--add-data "assets;assets"` wajib, supaya font dan ikon ikut masuk ke `.exe`.
`--paths tools\linkora_file` wajib, supaya pustaka mode Linkora FILE ikut masuk.

Hasilnya ada di folder `dist\LinkoraChat\`. **Bawa seluruh folder itu**, bukan hanya `LinkoraChat.exe`-nya.

- Windows SmartScreen mungkin memberi peringatan karena `.exe` ini tidak bertanda tangan digital. Klik
  **More info**, lalu **Run anyway**.
- Kalau `.exe` tidak mau terbuka, build ulang tanpa `--windowed` supaya pesan errornya terlihat.

---

## 13. Untuk pengembang

### Isi folder

| File | Fungsi |
|---|---|
| `linkora_chat.py` | Tampilan (CustomTkinter): sidebar, pita sinyal, percakapan |
| `icons.py` | Logo dan ikon, digambar dengan Pillow (tanpa file gambar) |
| `assets/fonts/` | Font Archivo dan Chakra Petch + lisensi OFL-nya |
| `assets/linkora.ico` | Ikon jendela dan `.exe` (dibuat dari `icons.app_icon`) |
| `link.py` | Antrean kirim di thread terpisah, progress, batal, dan ping |
| `morse.py` | Mode Morse untuk `linkora_ht`: pembersihan teks, antrean, batas waktu, pembaca baris, Uno tiruan |
| `filelink.py` | Mode Linkora FILE: antrean blok, TOT + aba-aba PTT, penerima, Uno tiruan. Memakai pustaka asli di `tools/linkora_file/` tanpa mengubahnya |
| `transport.py` | Lapisan USB Serial (parser frame atau parser baris). Bagian ini yang diganti saat AFSK/radio tersedia. |
| `protocol.py` | Format frame, CRC, pemecahan data, dan penyusunan ulang |
| `media.py` | Kompres gambar, pratinjau, dan penyimpanan file yang aman |
| `errors.py` | Daftar error |
| `arduino/linkora_tahap1/` | Firmware modem bunyi: ACK, kirim ulang, frame STATUS |
| `arduino/linkora_echo/linkora_echo.ino` | Sketch echo per byte (uji USB saja) |
| `tests/` | Tes otomatis |

### Menjalankan tes (tanpa hardware)

```powershell
.venv\Scripts\python.exe -m pip install pytest
```

```powershell
.venv\Scripts\python.exe -m pytest -q
```

### Format frame

Semua angka memakai big-endian. Ukuran maksimal 60 byte, di bawah buffer RX Arduino Uno (64 byte).

| Isi | Ukuran |
|---|---|
| Penanda awal `A5 5A` | 2 byte |
| Tipe: 1 teks, 2 metadata file, 3 data file, 4 ping, 5 batal, 6 status | 1 byte |
| ID pesan | 2 byte |
| Nomor potongan | 2 byte |
| Jumlah potongan | 2 byte |
| Panjang isi | 1 byte |
| Isi | maksimal 48 byte |
| CRC16-CCITT (dari Tipe sampai akhir Isi) | 2 byte |

Isi frame metadata file: jenis (1 byte, 0 file / 1 gambar), ukuran (4 byte), CRC32 seluruh file (4 byte),
lalu nama file (maksimal 39 byte UTF-8).

Frame STATUS (tipe 6) hanya dibuat Uno untuk aplikasi, tidak pernah dikirim lewat bunyi. ID pesan,
nomor potongan, dan jumlah potongan disalin dari frame yang dilaporkan. Isinya 3 byte:
`[kode][tipe frame asal][percobaan ke-]`, dengan kode 0 sedang kirim, 1 terkirim (ACK diterima),
2 gagal (tidak ada ACK), 3 rusak di kabel USB.

### Keamanan file masuk

Nama, ukuran, dan isi file berasal dari pihak lawan, jadi tidak dipercaya:

- Nama dibersihkan dari path dan karakter terlarang, dan nama reserved Windows ditangani.
- Ukuran dibatasi 256 KB, dan maksimal 4 transfer berjalan bersamaan.
- Gambar di atas 4 juta piksel tidak dipratinjau.
- File tidak pernah dibuka otomatis dan tidak pernah menimpa file lain.

### Status pengujian

| Bagian | Status |
|---|---|
| Protokol, link, dan media | Tes pytest lewat `loop://` |
| GUI di Windows | Dijalankan dalam mode uji, termasuk uji ketahanan 60 detik |
| Build `.exe` | Berhasil dan terbuka di laptop pengembang. Belum diuji di laptop lain. |
| **Arduino Uno asli** | **Belum diuji** |
| **Sketch Arduino** | **Belum dikompilasi dan belum di-upload** |
| Alur STATUS (aplikasi ↔ Uno) | Tes pytest dengan Uno palsu (`tests/test_status.py`) |
| Firmware + aplikasi, 2 Uno | Lulus simulasi di PC (firmware dikompilasi untuk PC). **Belum diuji di Uno asli** |
| HT (tahap 2) | Belum diuji |
| Tampilan v0.6 | Dijalankan di Windows dalam mode uji (`loop://`): kirim teks, file, gagal + pancarkan ulang. **Belum diuji dengan Uno asli** |
| Mode Morse (`linkora_ht`) | Tes pytest dengan Uno tiruan (`tests/test_morse.py`) + GUI dijalankan di Windows dengan Uno tiruan. **Belum diuji dengan Uno asli** |
| Mode Linkora FILE (`linkora_file`) | Tes pytest dua posko tiruan (`tests/test_filelink.py`) + GUI dijalankan di Windows dengan Uno tiruan. **Belum diuji dengan Uno asli** (versi CMD-nya sudah lulus hardware) |

### Kredit

- Font **Archivo** (Omnibus-Type) dan **Chakra Petch** (Cadson Demak), lisensi SIL Open Font License 1.1.
  Teks lisensinya ada di `assets/fonts/OFL-*.txt`.
- Simbol logo digambar ulang dari `Item/33513164_8064609.jpg`. Kalau gambar itu diunduh dari Freepik
  dengan akun gratis, cantumkan atribusi sesuai lisensinya (misalnya "Logo: Freepik").
