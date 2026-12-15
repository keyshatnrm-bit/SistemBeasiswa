# Keputusan metodologi yang masih terbuka

Untuk alternatif terpisah yang dipilih pemilik proyek, lihat [Opsi B — draft enam kriteria](opsi-b.md). Catatan di bawah menjelaskan profil historis lima kriteria dan tidak menyatakan Opsi B sudah disahkan.

PDF dosen hlm. 2 meminta kriteria, skala, jenis dan bobot dengan justifikasi narasumber. Kedua DOCX menyepakati C1 IPK *benefit* 20%, C2 penghasilan *cost* 30%, C3 tanggungan *benefit* 20%, C4 prestasi *benefit* 15%, C5 organisasi *benefit* 15%. Bobot legacy `4,3,3,5,4` bukan ekuivalen. Lampiran DOCX belum cukup untuk menerbitkan skala final. IPK dicetak `3,00–3,20`, `3,21–3,40`, `3,41–3,60`, `3,61–3,80`, `3,81–4,00`; perlu keputusan untuk IPK di bawah 3,00 dan presisi lebih dari dua desimal. Rentang penghasilan tidak mencakup `>4.000.000` sampai `5.000.000`. Prestasi dan organisasi juga memakai sebutan berbeda dari skala aktif. Narasumber harus mengesahkan seluruh batas dan kategori beserta padanannya.

## Konflik arah penghasilan (C2)

| Interpretasi | Skor | Eksponen | Akibat |
|---|---|---|---|
| Besaran penghasilan | Makin tinggi rupiah, makin tinggi skor | `−0,30` (*cost*) | Penghasilan lebih rendah menaikkan S, dengan skor lain tetap. Dipakai pada profil draft dengan batas numerik legacy yang sudah diketahui. |
| Prioritas ekonomi | Makin membutuhkan, makin tinggi skor seperti arah tabel DOCX | `+0,30` (*benefit*) | Skor kebutuhan tinggi menaikkan S. Perlu definisi ordinal, bukti kategori, dan persetujuan narasumber. Belum diaktifkan. |

Memakai skor kebutuhan tinggi dengan eksponen *cost* akan merugikan calon yang lebih membutuhkan. Jangan membalik skor atau menebak ambang tanpa mencatat keputusan. Bila hanya tersedia kategori ekonomi, jangan mengisi rupiah fiktif: versi alternatif dapat mendefinisikan `C2` sebagai kebutuhan ekonomi kategorikal setelah pemetaan disahkan. C3 tetap memerlukan data tanggungan yang benar atau perubahan kriteria yang disahkan.

## Profil latihan `parameter-uas-draft-v1`

`flask init-db --uas-draft` hanya untuk SQLite latihan baru. Bobot mengikuti laporan; aturan konversi masih memakai skala operasional legacy, termasuk monotonisitas rupiah. Di runtime lama, profil demo dan penelitian tidak berubah. Arsip WP memuat konfigurasi lengkap dan sidik parameter; perubahan bobot/jenis/skala membuat artefak lama tidak kompatibel. Versi Python, NumPy, dan scikit-learn juga harus cocok untuk inferensi. Perubahan kohor atau nilai mentah tidak otomatis melatih ulang model: operator harus menjalankan pelatihan baru setelah data diverifikasi. Draft tidak menyatakan dataset workbook atau model sudah sah untuk penelitian.

## Label dan validasi

Label WP adalah label eksperimen dari ambang median S data latih, bukan keputusan beasiswa. Decision Tree dan MLP dibandingkan terhadap label WP pada kedua split; pemilihan model hanya memakai lipatan di dalam data latih. Perbandingan dengan narasumber terpisah: minta minimal 10 keputusan asli yang dapat dicocokkan secara privat dan simpan subset validasi di luar kohor pelatihan bila digunakan sebagai holdout independen. Jika belum ada, status validasi belum lengkap; jangan mendaur ulang ringkasan snapshot lama untuk konfigurasi ini.
