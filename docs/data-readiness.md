# Kesiapan data workbook formulir UAS

**Belum siap untuk WP atau pelatihan.** Ekspor lokal berisi 70 baris respons dan 9 kolom. Audit Opsi B menggunakan `python -B -m scripts.form_workbook --option-b <workbook.xlsx>` dan memeriksa enam atribut workbook tanpa menganggap izin tersedia. **0 baris dapat dinyatakan layak** menurut skema lima kriteria dan persyaratan izin yang berlaku. Jumlah respons mentah bukan jumlah alternatif valid; minimum 60 alternatif valid berlaku setelah reservasi validasi narasumber, sebelum pembagian latih/uji. Snapshot lama dan data demo sintetis bukan pengganti respons UAS.

| Kriteria | Temuan agregat | Keputusan sebelum dipakai |
|---|---|---|
| C1 IPK | 70 jawaban berupa rentang, bukan IPK individual. | Minta nilai individual yang sah atau setujui pemetaan interval langsung ke skor beserta batas inklusifnya. Jangan pakai titik tengah atau salah satu ujung sebagai IPK. |
| C2 penghasilan per bulan | 70 jawaban menyatakan kondisi ekonomi, bukan penghasilan rupiah per bulan. | Kumpulkan penghasilan yang sah atau sahkan definisi dan skala ordinal baru, termasuk arah WP. Jangan mengarang nominal. |
| C3 jumlah tanggungan | Tidak ada kolom untuk seluruh 70 baris. | Kumpulkan jumlah tanggungan dengan definisi yang disahkan atau revisi kriteria secara eksplisit. Jangan isi nol atau nilai bawaan. |
| C4 prestasi | 24 cocok dengan kategori skala operasional draft, 15 mencampur tingkat berbeda, 31 tanpa padanan langsung. | Sahkan padanan kategori dan cara menangani tingkat gabungan. Kecocokan skala draft bukan pengesahan narasumber. |
| C5 keaktifan organisasi | 70 jawaban tidak punya padanan langsung pada kategori skala operasional draft. | Sahkan definisi dan pemetaan peran. Jangan menyamakan partisipasi sosial dengan jabatan organisasi tanpa dasar. |

Secara struktural: 62 baris valid (enam jawaban teks dan metadata terbaca), 8 perlu verifikasi, 0 ditolak. Pada 8 baris itu, ketiga kolom metadata (cap waktu, fakultas, program studi) kosong sekaligus. Status struktur bukan izin atau kelayakan WP. Tidak ada kolom izin penelitian eksplisit atau keputusan narasumber. Kesediaan mengikuti edukasi bukan izin penggunaan data penelitian. Motivasi, kesediaan edukasi, dan metadata tidak dipakai sebagai fitur atau label.

## Indikasi duplikat, bukan penghapusan

| Pembanding | Kelompok berulang | Baris dalam kelompok | Kelebihan terhadap satu baris per kelompok |
|---|---:|---:|---:|
| Sembilan kolom setelah normalisasi teks | 0 | 0 | 0 |
| Enam jawaban terisi setelah normalisasi teks, tanpa metadata | 4 | 10 | 6 |
| Cap waktu terisi yang dapat dibaca | 0 | 0 | 0 |

Kesesuaian jawaban pilihan tidak membuktikan identitas sama. Cap waktu teks format bulan/hari diperiksa bersama cap waktu Excel, tanpa membulatkan presisi. Nilai kosong tidak dianggap cap waktu yang sama. Jangan hapus, gabungkan, atau isi ulang baris otomatis; pengelola berizin meninjau sumber dan menetapkan kohor secara privat. Tidak ada klaim bahwa 70 respons berasal dari 70 orang berbeda.

## Audit lokal

Jalankan dari akar repo dengan runtime desktop yang sudah terpasang. Ganti placeholder dengan jalur workbook privat di luar repo:

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$state = Join-Path $env:LOCALAPPDATA 'BeasiswaDesktop\local-v1'
$venv = Get-Content (Join-Path $state 'runtime-v1.json') -Raw | ConvertFrom-Json
$python = Join-Path $state "$venv\Scripts\python.exe"
& $python -B -m scripts.form_workbook '<jalur-workbook-privat.xlsx>'
& $python -B -m pytest -q tests/test_form_workbook.py
```

Adapter membaca satu lembar terlihat, mengenali header terlepas dari urutan, dan hanya mencetak JSON agregat. Tidak mengubah sumber, membuat dataset, membuka jalur impor web, atau melatih model. Exit `0` berarti audit selesai, **bukan** data siap; exit `2` berarti masukan tidak valid. Jangan simpan workbook, hasil per baris, atau bukti izin ke Git. Lanjutkan hanya setelah izin terverifikasi, pemetaan final disahkan, duplikat ditinjau secara privat, dan jumlah alternatif valid setelah reservasi mencukupi. Lihat [keputusan metodologi](keputusan-metodologi.md) dan [Opsi B](opsi-b.md). Opsi B aktual: 70/70 atribut lengkap, 62 metadata lengkap, 8 metadata perlu verifikasi, 70 izin belum tersedia, 0 layak, 0 pelatihan otomatis.
