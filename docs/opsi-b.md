# Opsi B — draft enam kriteria berbasis workbook

Baseline `f21867d` pada `fix/uas-source-alignment`. PDF dosen hlm. 2 membolehkan 5–6 kriteria dengan justifikasi narasumber, meminta split 70:30 dan 80:20, sedikitnya 60 alternatif, dan 10 pembanding manual. Kedua DOCX kelompok menetapkan lima kriteria, termasuk pendapatan rupiah dan tanggungan. Workbook `FORMULIR PENGUMPULAN DATA MAHASISWA.xlsx` tidak mengukur keduanya; ia mengukur kebutuhan ekonomi ordinal, motivasi, dan kesediaan edukasi. Opsi B menyesuaikan definisi dengan instrumen, bukan mengisi nilai yang tidak pernah dikumpulkan. Konflik objek internal fakultas vs BI/GenBI dan relevansi C3/C6 masih perlu disahkan. Tidak ada sumber asli yang diedit. Profil ini adalah draft teknis terisolasi; `train` menolak penerbitan model pada factory Opsi B sampai pengesahan eksplisit tersedia.

| Kode | Header workbook | Kriteria draft | Bobot |
|---|---|---|---:|
| C1 | Berapa IPK terakhir yang kamu peroleh? | IPK | 20 |
| C2 | Bagaimana kondisi ekonomi keluarga dalam memenuhi kebutuhan pendidikan dan sehari-hari? | Tingkat kebutuhan ekonomi keluarga | 30 |
| C3 | Motivasi & Rencana Karier | Motivasi dan rencana karier | 10 |
| C4 | Tingkat Prestasi Tertinggi | Tingkat prestasi | 15 |
| C5 | Keterlibatan Sosial/Organisasi | Keterlibatan sosial/organisasi | 15 |
| C6 | Kesediaan Edukasi BI & GenBI | Kesediaan edukasi BI dan GenBI | 10 |

Semua **benefit**: skor tinggi berarti nilai preferensi draft tinggi. Khusus C2, makin membutuhkan makin tinggi skor, jadi eksponen `+0,30`, bukan `−0,30`. Dukungan *cost* untuk konfigurasi lama tidak berubah. Skala bersifat kategori eksplisit, bukan urutan kemunculan atau *fuzzy matching*. IPK memakai empat interval sebagai label, dengan skor 2–5; tidak ada opsi skor 1 atau konversi titik tengah. Lihat tabel kategori di `ml/option_b.py`.

## Kesiapan dan gerbang penelitian

70 respons, 62 berisi ketiga metadata dan 8 tanpa ketiganya. Metadata, ID pseudonim, serta bukti izin bukan fitur ML. Kondisi ekonomi bukan rupiah. Tidak ditemukan kolom izin penelitian atau keputusan manual; tidak ada izin atau label yang dibuat otomatis. Duplikat ditandai untuk verifikasi, tidak dihapus. Status atribut, metadata, pencocokan izin, dan kesiapan dicatat terpisah. Kesiapan data tidak menggantikan pengesahan konfigurasi atau verifikasi administrasi di aplikasi.

`train` ditolak pada draft Opsi B. Setelah konfigurasi disahkan, rilis penelitian tersendiri harus memeriksa kohor berizin, verifikasi administrasi, dan minimal 10 keputusan narasumber asli yang cocok dengan ID. Sisihkan kohor pembanding sebelum seluruh split dan CV. Syarat proyek ini tetap **60 alternatif valid setelah holdout**, sehingga perlu minimal 70 kasus unik yang siap untuk holdout 10. Bila hanya 62 kasus siap, maksimum 52 tersisa: kurang 8. Dengan izin yang belum tersedia sekarang, tidak ada model penelitian. Tidak ada toggle untuk menganggap persetujuan atau pengesahan sudah terjadi.

## ERD, DFD, dan algoritme

Tidak ada perubahan struktur tabel: `Criterion` dan `ScaleRule` mendapat baris baru; `Assessment` tetap menghubungkan satu alternatif dengan satu kriteria, bukan kolom C6 baru. `applicant_review` tetap terpisah. Arsip WP memuat versi penilaian berdasarkan signature skala/bobot/jenis, matriks, hasil, dan referensi model apabila digunakan. Arsip lima kriteria tetap terbaca; model lima fitur tetap tidak kompatibel dengan enam kriteria. Model dan DB Opsi B tidak memakai berkas demo atau riset.

Alur data: workbook → audit lokal dan pencocokan izin → peninjauan privat → master pseudonim dan verifikasi oleh Admin → penilaian oleh Penilai → WP/arsip → laporan Pimpinan. Pada Opsi B, impor hanya menyimpan **nilai mentah enam kategori** untuk kandidat yang sudah lolos administrasi. Tidak membuat master dan tidak menimpa penilaian; satu baris salah membatalkan batch. Ekspor skor hanya memuat pseudonim dan skor konversi. Workbook asli bukan template impor.

WP: `wᵢ = bobotᵢ / Σbobot`, `S = ∏xᵢ^wᵢ`, `V = S / ΣS`. Urutan peringkat stabil saat seri. Untuk uji ML, setiap split membentuk label `S >= median(S data latih)`; pada validasi internal, median dan scaler dihitung ulang dalam fold latih. Decision Tree dan MLP memakai enam skor, bukan metadata. Pemilihan model memakai macro-F1 CV internal split pertama; confusion matrix, akurasi, precision/recall/F1 per kelas dilaporkan per split. Label ini mengukur reproduksi WP, bukan keputusan resmi.

Usulan eksperimen individual memakai C1–C5 dan tidak memakai C6 masih menunggu konfirmasi dosen. Draft Opsi B tidak mengaktifkannya; modul eksperimen dan rumus NIM lama tetap utuh. Tidak ada bobot keenam hasil NIM.

## Menjalankan dan menguji

Dari akar repo, siapkan `$python` dan `PYTHONDONTWRITEBYTECODE=1` sesuai [panduan audit workbook](data-readiness.md). Gunakan direktori baru di luar Git:

```powershell
$draft = Join-Path $env:LOCALAPPDATA ('Beasiswa-Opsi-B-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $draft | Out-Null
$factory = 'app:create_option_b_app(''' + ($draft -replace '\\', '/') + ''')'
& $python -B -m flask --app $factory init-db --option-b
& $python -B -m flask --app $factory create-admin
& $python -B -m flask --app $factory run --host 127.0.0.1
```

Untuk mencoba WP, impor, dua split ML, evaluasi, dan prediksi tanpa data asli, jalankan `& $python -B -m pytest -q tests/test_option_b_integration.py`. Tes memakai DB dan model temporer tersendiri dengan fixture teknis; metriknya bukan bukti penelitian. Pada server draft normal, prediksi tidak tersedia tanpa model yang kompatibel.

Rollback: hentikan server Opsi B. Simpan `option-b-draft.sqlite3` dan `option-b-draft-models` secara privat, lalu jalankan `npm run demo` atau factory lama sesuai tujuan. Jangan arahkan launcher historis ke database Opsi B. Tidak perlu menghapus atau memigrasikan data.
