# Ruang Beasiswa

Aplikasi Flask untuk latihan seleksi penerima beasiswa. SQLite menyimpan data dan peringkat Weighted Product (WP); scikit-learn menjalankan prediksi. Hasil bukan keputusan resmi beasiswa.

## Menjalankan di Windows x64

Butuh Node.js 18 atau lebih baru dan internet saat pemasangan pertama. Dari folder yang berisi `package.json`, jalankan:

```powershell
npm.cmd run setup
npm.cmd run demo
```

Setup menyiapkan CPython 3.13.15 dan paket sesuai lockfile. Jika unduhan terputus, ulangi perintah setup. Demo memakai 64 data sintetis, tidak memerlukan MySQL/XAMPP atau data responden. Gunakan URL lokal yang dicetak di terminal. Tekan Ctrl+C untuk berhenti.

| Peran | Username | Password awal |
|---|---|---|
| Admin | `admin` | `admin` |
| Penilai | `user` | `user` |

Akun awal berlaku pada instalasi lokal baru. Ganti sandi melalui Pengaturan akun. Jangan buka server melalui LAN, proxy, atau tunnel.

## Diagnostik dan pengujian

```powershell
npm.cmd run doctor
npm.cmd test
```

## Mode penelitian

`npm.cmd run dev` dan `npm.cmd start` menjalankan mode penelitian. Repo ini tidak menyertakan dataset, model penelitian, akun asli, atau database kerja. Mode penelitian membutuhkan paket `research-private` lengkap dari pengelola, untuk anggota berizin. Letakkan paket di samping `package.json`, jangan commit atau bagikan ulang. Jika paket tidak tersedia atau tidak cocok, launcher berhenti tanpa mengganti data penelitian dengan demo.
