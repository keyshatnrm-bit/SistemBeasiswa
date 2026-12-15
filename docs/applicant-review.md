# Alur verifikasi administrasi (draf, opt-in)

**Dasar.** `Project-Sistem Informasi-new.pdf` hlm. 2 butir 4 mewajibkan peran admin, penilai, dan pimpinan. Kedua DOCX kelompok menempatkan master pendaftar dan verifikasi berkas pada admin, penilaian dan perhitungan WP pada penilai, serta pemantauan dan laporan pada pimpinan. Workbook formulir tidak membuktikan persetujuan atau pemeriksaan berkas. PDF menetapkan objek beasiswa internal fakultas; DOCX mengambil contoh proses BI. Konfirmasi lingkup program dan kebijakan berkas dengan narasumber. Fitur ini bukan pendaftaran resmi, tidak menetapkan syarat baru, dan tidak mengesahkan penerima beasiswa.

| Peran | Alur draf |
|---|---|
| Admin | Kelola kode pseudonim; konfirmasi persetujuan saat membuat entri. Di halaman Ubah, catat hasil pemeriksaan eksternal: belum terverifikasi, lolos administrasi, atau tidak lolos administrasi. Perubahan kode tanpa penilaian memerlukan konfirmasi persetujuan lagi dan menghapus status lama. Entri dengan penilaian tidak dapat diganti kode atau dihapus dari master. |
| Penilai | Isi/ubah/hapus penilaian hanya untuk alternatif yang lolos administrasi. Daftar, pilihan, URL item langsung, WP baru, dan unduhan skor mengikuti gerbang yang sama. Impor lama yang membuat entri master ditolak. Jika status dicabut, skor lama tidak dihapus. |
| Pimpinan | Pantau status administrasi dan baca/ekspor arsip WP; tidak dapat mengubah status, penilaian, atau memulai WP. |
| Publik | Simulasi prediksi tetap terpisah dari status administrasi. |

Jangan simpan nama, kontak, NIM, berkas, atau bukti persetujuan di draf. Admin memeriksa bukti di luar aplikasi. Entri dan arsip lama tidak otomatis dianggap terverifikasi. Arsip WP tidak ditulis ulang ketika status berubah; arsip baru menandai kohor terverifikasi saat dihitung. Label median WP bukan status administrasi maupun keputusan akhir.

## Aktifkan dan kembalikan

Ikuti [cara menjalankan dan rollback draft](audit-uas.md#menjalankan-draft-dan-rollback). Factory `create_uas_app` memakai SQLite dan model terpisah. `init-db --uas-draft` menambahkan `applicant_review` tanpa `ALTER TABLE`, `DROP TABLE`, atau backfill. Gerbang gagal tertutup jika tabel belum tersedia. Konfigurasi penelitian (`RESEARCH_DESKTOP` atau `RESEARCH_SUMMARY`) menolak opt-in.

**Audit akses.** Server memeriksa sesi akun dan token CSRF pada mutasi. Perubahan status, master, penilaian, serta WP baru memeriksa kembali sesi di transaksi tulis SQLite. Akun admin tetap peran yang sudah ada, bukan superadmin baru. Batas percobaan login bawaan hanya untuk mode desktop; sebelum menerbitkan situs, siapkan TLS, kunci sesi tetap yang kuat, dan pembatasan login pada reverse proxy.

**Ditunda:** daftar syarat resmi, upload dokumen, riwayat lengkap keputusan/aktor/waktu dengan retensi yang disetujui, impor khusus skor tanpa membuat master, dan dukungan review non-SQLite. Uji: `python -B -m pytest -q tests/test_applicant_review.py` (`PYTHONDONTWRITEBYTECODE=1`).
