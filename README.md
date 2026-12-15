# Ruang Beasiswa

Aplikasi Flask untuk mempelajari seleksi penerima beasiswa dengan **Weighted Product (WP)** dan machine learning. WP menghitung peringkat berdasarkan bobot kriteria. Model klasifikasi memberi prediksi berdasarkan contoh pelatihan. Keduanya alat bantu, bukan penetapan penerima beasiswa.

## Mulai dari VS Code

**Prasyarat:** Windows x64, Node.js 18 atau lebih baru, dan koneksi internet saat pemasangan pertama. Git hanya diperlukan untuk clone; unduhan ZIP juga bisa dipakai. Tidak perlu memasang Python global, MySQL, XAMPP, atau membuat `.env` untuk launcher lokal.

1. Clone repo dengan perintah berikut, atau unduh **Code → Download ZIP** di GitHub lalu ekstrak.

   ```powershell
   git clone https://github.com/keyshatnrm-bit/SistemBeasiswa.git
   ```

2. Di VS Code, pilih **File → Open Folder** lalu buka folder yang langsung berisi `package.json`. Pilih **Terminal → New Terminal**.
3. Jalankan setup sekali, lalu buka mode demo:

   ```powershell
   npm run setup
   npm run demo
   ```

4. Browser akan terbuka pada halaman login. Jika tidak, salin URL `http://127.0.0.1:...` dari terminal. Port bisa berubah saat aplikasi dijalankan ulang. Biarkan terminal terbuka; tekan **Ctrl+C** untuk berhenti.

Setup menyiapkan CPython **3.13.15 x64** dan dependensi terverifikasi dari [`requirements-win-py313.lock`](requirements-win-py313.lock). Jika unduhan terputus, ulangi `npm run setup`; paket yang sudah lolos pemeriksaan dipakai lagi.

## Audit UAS

Lihat [audit sumber](docs/audit-uas.md), [kesiapan workbook](docs/data-readiness.md), dan [keputusan metodologi](docs/keputusan-metodologi.md). Profil UAS bersifat draft dan terpisah dari demo serta penelitian. Workbook UAS belum layak untuk pelatihan.

## Pilih mode

| Perintah | Mode | Sumber data |
|---|---|---|
| `npm run demo` | Latihan dan uji coba. Cocok untuk clone baru. | 64 alternatif sintetis, 5 kriteria, dan 320 penilaian pada pemasangan awal. Dibuat otomatis. |
| `npm run dev` atau `npm start` | Penelitian. | Snapshot lokal yang lengkap atau folder `research-private` dari pengelola. Tidak disertakan di GitHub. |

Untuk mode penelitian pada clone ini, anggota berizin perlu menaruh folder `research-private` yang lengkap di samping `package.json`, lalu menjalankan `npm run dev`. Launcher tidak beralih ke demo jika paket hilang atau tidak cocok. Gunakan demo untuk latihan mengubah data dan menghitung ulang WP. Mode penelitian memakai salinan kerja terpisah dan tidak mengubah snapshot sumber.

## Akun dan fitur

| Peran | Username awal | Kata sandi awal | Contoh akses |
|---|---|---|---|
| Admin | `admin` | `admin` | Kelola akun, kriteria, dan skala; lihat evaluasi model. |
| Penilai | `user` | `user` | Kelola alternatif dan penilaian di mode demo, hitung WP, dan baca arsip WP. |
| Pimpinan | — | — | Baca peringkat dan evaluasi; tidak ada akun awal. |

Akun awal berlaku pada pemasangan lokal baru. Ubah sandi lewat **Pengaturan akun**. Halaman **Cek prediksi** dapat digunakan tanpa login. **Eksperimen Individual** tersedia bagi Admin dan Penilai jika diizinkan oleh mode. Gunakan profil Windows pribadi; jangan berbagi akun jika riwayat harus tetap terpisah.

Contoh alur demo: masuk sebagai Penilai, buka **Hasil WP**, hitung peringkat, lalu buka arsip hasil. Buka **Cek prediksi** untuk mencoba model; masukkan IPK, penghasilan orang tua, jumlah tanggungan, prestasi, dan keaktifan organisasi.

## Struktur proyek

| Lokasi | Isi |
|---|---|
| [`app/`](app/) | Aplikasi Flask, halaman HTML, aset, autentikasi, dan akses data lewat SQLAlchemy. |
| [`ml/`](ml/) | Perhitungan WP, pelatihan dan evaluasi klasifikasi, serta eksperimen individual. |
| [`scripts/`](scripts/) | Launcher Windows, setup runtime, akun lokal, dan pemuatan snapshot. |
| [`database/`](database/) | Skrip SQL dan migrasi. Jalur MySQL terpisah dari launcher SQLite. |
| [`tests/`](tests/) | Pengujian launcher, aplikasi web, WP, dan machine learning dengan data sintetis. |

Alur data: nilai mentah dikonversi ke skor sesuai aturan kriteria, lalu WP menggabungkan skor dan bobot untuk menghasilkan peringkat. Kriteria *benefit* mengutamakan nilai yang lebih besar; kriteria *cost* berlaku sebaliknya. Klasifikasi menggunakan scikit-learn; eksperimen membandingkan Decision Tree dan MLP. Hasil WP dan hasil prediksi ditampilkan terpisah.

## Diagnosis dan pengujian

```powershell
npm run doctor
npm test
```

`doctor` memeriksa runtime, dependensi, dan kesiapan data tanpa memasang paket. `npm test` menjalankan tes Node.js dan Python; beri waktu beberapa menit. Tes MySQL memerlukan server uji terpisah dan dilewati pada konfigurasi default.

| Masalah | Langkah berikutnya |
|---|---|
| `npm.ps1` ditolak PowerShell | Gunakan `npm.cmd run setup`, `npm.cmd run demo`, atau `npm.cmd run dev`. Tidak perlu mengubah kebijakan PowerShell. |
| `package.json` tidak ditemukan | Pastikan terminal VS Code berada di folder proyek, bukan folder induknya. |
| Runtime atau dependensi belum siap | Jalankan `npm run setup`, lalu ulangi `npm run doctor`. |
| `research-private` belum tersedia | Jalankan `npm run demo`, atau minta paket lengkap melalui pengelola yang berwenang. |
| Browser tidak terbuka otomatis | Jalankan `$env:BEASISWA_NO_BROWSER='1'` di PowerShell, ulangi perintah, lalu buka URL yang tercetak. |
| Lupa sandi akun lokal | Tutup aplikasi. Jalankan `npm run setup-accounts` dan baca petunjuk pemulihan sebelum mengonfirmasi. |

## Penyimpanan dan privasi

Aplikasi mengikat server ke `127.0.0.1` dan menyimpan database kerja serta runtime di profil pengguna Windows (`%LOCALAPPDATA%\BeasiswaDesktop`). Jangan mengekspos launcher lewat LAN, proxy, atau tunnel. Repo publik ini tidak memuat data responden, model penelitian, database kerja, kredensial asli, atau riwayat repo privat. Jangan commit `research-private/`, `.env`, cadangan, atau hasil ekspor pribadi.
