#include <EEPROM.h>

#define PIN_TX        3
#define PIN_RX        A0
#define SERIAL_BAUD   9600

#define MODE_DIGITAL  0
#define MODE_AMPLI    1
#define MODE_FILTER   2

#define FS_HZ         8000 // kecepatan sampling mic
#define N_SAMPEL      80
#define BATAS_TERUS_MS 3000UL
#define MAKS_ELEMEN   10      // kelompok terpanjang: 8 (biner) + cadangan

// EEPROM alamat 48 ke atas (tahap1 0-3, linkora_morse 16-18, linkora_ht 32+)
#define EE_ALAMAT     48
#define EE_PENANDA    0x46

struct Setelan {
  uint8_t  mode;
  uint16_t ambang;
  uint16_t frek;
  uint16_t unit;
  uint16_t tahan;
  uint8_t  aktif;
  uint8_t  buz;
};
Setelan S;

uint16_t ambangBawaan(uint8_t mode) {
  if (mode == MODE_DIGITAL) return 5;
  if (mode == MODE_AMPLI) return 60;
  return 40;
}

void setelanBawaan() {
  S.mode = MODE_FILTER;
  S.ambang = ambangBawaan(MODE_FILTER);
  S.frek = 1200;
  S.unit = 250;
  S.tahan = 120;
  S.aktif = 0;
  S.buz = 0;
}

void simpan() {
  EEPROM.update(EE_ALAMAT, EE_PENANDA);
  EEPROM.put(EE_ALAMAT + 1, S);
}

void muat() {
  setelanBawaan();
  if (EEPROM.read(EE_ALAMAT) != EE_PENANDA) return;
  Setelan t;
  EEPROM.get(EE_ALAMAT + 1, t);
  bool ok = t.mode <= 2 && t.ambang >= 1 && t.ambang <= 1023 && t.frek >= 300 && t.frek <= 4000 &&
            t.unit >= 40 && t.unit <= 400 && t.tahan >= 10 && t.tahan <= 300 && t.aktif <= 1 && t.buz <= 1;
  if (ok) S = t;
}

// Deteksi 
int16_t sampel[N_SAMPEL];
float koef = 0;
void hitungKoef() { koef = 2.0f * cos(2.0f * PI * S.frek / FS_HZ); }

uint16_t ukur(bool &aktif) {
  if (S.mode == MODE_DIGITAL) {
    uint16_t n = 0, a = 0;
    uint8_t levelAktif = S.aktif ? HIGH : LOW;
    unsigned long t0 = micros();
    while (micros() - t0 < 2000UL) {
      n++;
      if (digitalRead(PIN_RX) == levelAktif) a++;
    }
    uint16_t pct = n ? (uint16_t)((uint32_t)a * 100UL / n) : 0;
    aktif = pct >= S.ambang;
    return pct;
  }
  if (S.mode == MODE_AMPLI) {
    int mn = 1023, mx = 0;
    unsigned long t0 = micros();
    while (micros() - t0 < 2000UL) {
      int v = analogRead(PIN_RX);
      if (v < mn) mn = v;
      if (v > mx) mx = v;
    }
    uint16_t a = (uint16_t)(mx - mn);
    aktif = a > S.ambang;
    return a;
  }
  const unsigned long dt = 1000000UL / FS_HZ;
  long jumlah = 0;
  unsigned long t0 = micros();
  for (uint8_t i = 0; i < N_SAMPEL; i++) {
    while (micros() - t0 < (unsigned long)i * dt) {}
    sampel[i] = analogRead(PIN_RX);
    jumlah += sampel[i];
  }
  float rata = (float)jumlah / N_SAMPEL;
  float s1 = 0, s2 = 0;
  for (uint8_t i = 0; i < N_SAMPEL; i++) {
    float s = (sampel[i] - rata) + koef * s1 - s2;
    s2 = s1;
    s1 = s;
  }
  float daya = s1 * s1 + s2 * s2 - koef * s1 * s2;
  if (daya < 0) daya = 0;
  float a = 4.0f * sqrt(daya) / N_SAMPEL;
  if (a > 1023) a = 1023;
  aktif = a > S.ambang;
  return (uint16_t)a;
}

// Penerima: lama bunyi -> titik/garis -> laporan @G ke laptop
bool modeLoop = false;
bool tampilDurasi = false;

bool nadaOn = false;
bool sudahPeringatan = false;
unsigned long tMulai = 0;
unsigned long tAktifAkhir = 0;

char kode[MAKS_ELEMEN + 2];
uint8_t nKode = 0;
bool kodeLuber = false;
bool adaBlok = false;       // ada sesuatu sejak pembuka / blok terakhir
bool sudahS = true;         // jeda kata sudah dilaporkan

void laporKelompok() {
  kode[nKode] = '\0';
  if (tampilDurasi) Serial.println();
  Serial.print(F("@G "));
  if (kodeLuber) Serial.println('X'); else Serial.println(kode);
  nKode = 0;
  kodeLuber = false;
  adaBlok = true;
  sudahS = false;
}

void prosesBunyi(unsigned long lama) {
  if (tampilDurasi) {
    Serial.print('+'); Serial.print(lama);
    if (lama >= 5UL * S.unit) Serial.print(F("P "));
    else if (lama < S.unit / 3) Serial.print(F("x "));
    else if (lama < 2UL * S.unit) Serial.print(F(". "));
    else Serial.print(F("- "));
  }
  if (lama >= 5UL * S.unit) {               // nada pembuka
    if (nKode > 0) laporKelompok();
    if (tampilDurasi) Serial.println();
    Serial.println(F("@P"));
    nKode = 0;
    kodeLuber = false;
    adaBlok = true;
    sudahS = true;
    return;
  }
  if (lama < S.unit / 3) return;            // klik / noise
  if (nKode < MAKS_ELEMEN) kode[nKode++] = (lama < 2UL * S.unit) ? '.' : '-';
  else kodeLuber = true;
}

void dengar() {
  bool aktif;
  ukur(aktif);
  unsigned long now = millis();

  if (aktif) {
    if (!nadaOn) {
      if (tampilDurasi) {
        unsigned long h = now - tAktifAkhir;
        Serial.print('-');
        if (h < 9999) Serial.print(h); else Serial.print(F("lama"));
        Serial.print(' ');
      }
      nadaOn = true;
      tMulai = now;
    }
    tAktifAkhir = now;
    if (!sudahPeringatan && now - tMulai > BATAS_TERUS_MS) {
      Serial.println(F("PERINGATAN: suara terdeteksi terus. Naikkan !ambang, kecilkan volume HT, atau putar trimpot FC-04."));
      sudahPeringatan = true;
    }
    return;
  }

  if (nadaOn && now - tAktifAkhir >= S.tahan) {
    nadaOn = false;
    if (!sudahPeringatan) prosesBunyi(tAktifAkhir - tMulai);
    sudahPeringatan = false;
  }

  if (!nadaOn) {
    unsigned long hening = now - tAktifAkhir;
    if (nKode > 0 && hening >= 2UL * S.unit) laporKelompok();
    if (!sudahS && hening >= 5UL * S.unit) { Serial.println(F("@S")); sudahS = true; }
    if (adaBlok && hening >= 12UL * S.unit) { Serial.println(F("@E")); adaBlok = false; sudahS = true; }
  }
}


// Pengirim: mainkan pola dari laptop
void tunggu(unsigned long ms) {
  if (!modeLoop) { delay(ms); return; }
  unsigned long akhir = millis() + ms;
  while ((long)(akhir - millis()) > 15) dengar();
  while ((long)(akhir - millis()) > 0) {}
}

void bunyiNyala() { if (S.buz) digitalWrite(PIN_TX, HIGH); else tone(PIN_TX, S.frek); }
void bunyiMati()  { if (S.buz) digitalWrite(PIN_TX, LOW);  else noTone(PIN_TX); }

void bunyi(unsigned long ms) {
  bunyiNyala();
  tunggu(ms);
  bunyiMati();
}

void mainkanPola(const char* p) {
  bool dalamKelompok = false;
  for (; *p; p++) {
    char c = *p;
    if (c == 'P') {
      bunyi(6UL * S.unit);
      tunggu(3UL * S.unit);
      dalamKelompok = false;
    } else if (c == '.' || c == '-') {
      if (dalamKelompok) tunggu(S.unit);    // jeda antar elemen = 1 unit
      bunyi(c == '.' ? S.unit : 3UL * S.unit);
      dalamKelompok = true;
    } else if (c == ' ') {
      if (dalamKelompok) tunggu(3UL * S.unit);   // jeda antar kelompok = 3 unit
      dalamKelompok = false;
    } else if (c == '_') {
      tunggu(4UL * S.unit);                 // jeda kata: 3 + 4 = 7 unit
    }
  }
  if (dalamKelompok) tunggu(3UL * S.unit);
  Serial.println(F("OK"));
}

// Perintah
const __FlashStringHelper* namaMode(uint8_t m) {
  if (m == MODE_DIGITAL) return F("DIGITAL (FC-04)");
  if (m == MODE_AMPLI) return F("AMPLITUDO (MAX9814)");
  return F("FILTER (MAX9814/FC-04)");
}

void tampilInfo() {
  Serial.println(F("Linkora FILE v1 (modem bunyi untuk kirim_file.py / terima_file.py)"));
  Serial.print(F("mode=")); Serial.print(S.mode); Serial.print(' '); Serial.println(namaMode(S.mode));
  Serial.print(F("ambang=")); Serial.print(S.ambang); Serial.println(S.mode == MODE_DIGITAL ? F(" %") : F(""));
  Serial.print(F("frek=")); Serial.print(S.frek);
  Serial.print(F(" unit=")); Serial.print(S.unit);
  Serial.print(F(" tahan=")); Serial.print(S.tahan);
  Serial.print(F(" aktif=")); Serial.print(S.aktif);
  Serial.print(F(" buz=")); Serial.println(S.buz ? F("aktif") : F("pasif"));
  Serial.print(F("loop=")); Serial.println(modeLoop ? F("ON") : F("OFF"));
  Serial.println(F("Perintah: !info !mode !ambang !frek !unit !tahan !aktif !buz !kal !lihat !nada !sapu !durasi !loop !reset, !k <pola>"));
}

void kalibrasi() {
  Serial.println(F("KAL: mengukur 3 detik..."));
  uint16_t mn = 1023, mx = 0;
  unsigned long jumlah = 0, n = 0, t0 = millis();
  bool a;
  while (millis() - t0 < 3000UL) {
    uint16_t v = ukur(a);
    if (v < mn) mn = v;
    if (v > mx) mx = v;
    jumlah += v; n++;
  }
  Serial.print(F("KAL: min=")); Serial.print(mn);
  Serial.print(F(" rata=")); Serial.print(jumlah / (n ? n : 1));
  Serial.print(F(" maks=")); Serial.println(mx);
}

void lihat() {
  Serial.print(F("LIHAT (ambang ")); Serial.print(S.ambang);
  Serial.println(modeLoop ? F(", loop ON: buzzer ikut bunyi):") : F("):"));
  if (modeLoop) bunyiNyala();
  unsigned long t0 = millis();
  uint8_t kolom = 0;
  bool a;
  while (millis() - t0 < 3000UL) {
    uint16_t mx = 0;
    unsigned long tb = millis();
    while (millis() - tb < 50UL) { uint16_t v = ukur(a); if (v > mx) mx = v; }
    Serial.print(mx); Serial.print(mx > S.ambang ? '*' : ' '); Serial.print(' ');
    if (++kolom >= 12) { Serial.println(); kolom = 0; }
  }
  if (modeLoop) bunyiMati();
  Serial.println();
  Serial.println(F("(* = di atas ambang)"));
}

void sapu() {
  if (S.buz) { Serial.println(F("SAPU: buzzer aktif frekuensinya tetap")); return; }
  Serial.println(F("SAPU: dengarkan, catat yang paling keras, lalu !frek N di DUA Uno"));
  for (uint16_t f = 1000; f <= 4000; f += 250) {
    Serial.print(F("  ")); Serial.print(f); Serial.println(F(" Hz"));
    tone(PIN_TX, f);
    delay(700);
    noTone(PIN_TX);
    delay(200);
  }
  Serial.println(F("SAPU: selesai"));
}

long angkaSetelah(const char* s, uint8_t panjang) { return atol(s + panjang); }

void jalankan(char* s) {
  if (s[0] == '\0') return;
  if (s[0] != '!') { Serial.println(F("Teks biasa tidak dikirim di sini. Pakai kirim_file.py, atau sketch linkora_ht untuk chat.")); return; }

  if (strncmp(s, "!k ", 3) == 0) mainkanPola(s + 3);
  else if (strcmp(s, "!info") == 0) tampilInfo();
  else if (strcmp(s, "!kal") == 0) kalibrasi();
  else if (strcmp(s, "!lihat") == 0) lihat();
  else if (strcmp(s, "!nada") == 0) { Serial.println(F("NADA: 3 detik")); bunyi(3000); Serial.println(F("NADA: selesai")); }
  else if (strcmp(s, "!sapu") == 0) sapu();
  else if (strcmp(s, "!durasi") == 0) {
    tampilDurasi = !tampilDurasi;
    Serial.println(tampilDurasi ? F("DURASI: tampil") : F("DURASI: sembunyi"));
  }
  else if (strcmp(s, "!loop") == 0) {
    modeLoop = !modeLoop;
    Serial.println(modeLoop ? F("LOOP: ON") : F("LOOP: OFF"));
  }
  else if (strcmp(s, "!reset") == 0) { setelanBawaan(); simpan(); hitungKoef(); Serial.println(F("RESET: setelan bawaan")); tampilInfo(); }
  else if (strncmp(s, "!mode", 5) == 0) {
    long v = angkaSetelah(s, 5);
    if (s[5] != '\0' && v >= 0 && v <= 2) { S.mode = (uint8_t)v; S.ambang = ambangBawaan(S.mode); simpan(); }
    Serial.print(F("MODE: ")); Serial.print(S.mode); Serial.print(' '); Serial.print(namaMode(S.mode));
    Serial.print(F(", ambang=")); Serial.println(S.ambang);
  }
  else if (strncmp(s, "!ambang", 7) == 0) {
    long v = angkaSetelah(s, 7);
    long maks = (S.mode == MODE_DIGITAL) ? 100 : 1023;
    if (v >= 1 && v <= maks) { S.ambang = (uint16_t)v; simpan(); }
    Serial.print(F("AMBANG: ")); Serial.println(S.ambang);
  }
  else if (strncmp(s, "!frek", 5) == 0) {
    long v = angkaSetelah(s, 5);
    if (v >= 300 && v <= 4000) { S.frek = (uint16_t)v; simpan(); hitungKoef(); }
    Serial.print(F("FREK: ")); Serial.println(S.frek);
  }
  else if (strncmp(s, "!unit", 5) == 0) {
    long v = angkaSetelah(s, 5);
    if (v >= 40 && v <= 400) { S.unit = (uint16_t)v; simpan(); }
    Serial.print(F("UNIT: ")); Serial.println(S.unit);
  }
  else if (strncmp(s, "!tahan", 6) == 0) {
    long v = angkaSetelah(s, 6);
    if (v >= 10 && v <= 300) { S.tahan = (uint16_t)v; simpan(); }
    Serial.print(F("TAHAN: ")); Serial.println(S.tahan);
  }
  else if (strncmp(s, "!aktif", 6) == 0) {
    long v = angkaSetelah(s, 6);
    if (s[6] != '\0' && (v == 0 || v == 1)) { S.aktif = (uint8_t)v; simpan(); }
    Serial.print(F("AKTIF: ")); Serial.println(S.aktif);
  }
  else if (strncmp(s, "!buz", 4) == 0) {
    long v = angkaSetelah(s, 4);
    if (s[4] != '\0' && (v == 0 || v == 1)) { S.buz = (uint8_t)v; simpan(); }
    Serial.print(F("BUZ: ")); Serial.println(S.buz ? F("aktif") : F("pasif"));
  }
  else Serial.println(F("Perintah tidak dikenal. Ketik !info"));
}

char baris[72];
uint8_t nBaris = 0;

void bacaSerial() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') { baris[nBaris] = '\0'; jalankan(baris); nBaris = 0; continue; }
    if (nBaris < sizeof(baris) - 1) baris[nBaris++] = c;
  }
}

// ---------------------------------------------------------------------
void setup() {
  Serial.begin(SERIAL_BAUD);
  pinMode(PIN_TX, OUTPUT);
  pinMode(PIN_RX, INPUT);
  muat();
  hitungKoef();
  tAktifAkhir = millis();
  tampilInfo();
}

void loop() {
  bacaSerial();
  dengar();
}
