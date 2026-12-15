# Audit penyelarasan UAS

Baseline publik: `a4583fe`, `main` sinkron saat diperiksa. Revisi dilakukan pada `fix/uas-source-alignment` di salinan bersih; checkout lama `2f11942` berisi pekerjaan lokal dan tidak disentuh. Tidak ada push. Empat sumber ditemukan di folder lokal `ketentuan/`, bukan `sources/`. Sumber dan data responden tidak disalin ke repo.

**Rujukan lokal (`ketentuan/`):** `Project-Sistem Informasi-new.pdf`, hlm. 1–3 (objek, tugas, NIM, penilaian); `Anlisis dan metode wp.docx` dan `LAPORAN PROYEK UAS SISTEM INFORMASI.docx`, bagian *Tabel Kriteria, Jenis, Skala, dan Bobot* serta KF-02–KF-06; `FORMULIR PENGUMPULAN DATA MAHASISWA.xlsx`, header dan respons (statistik di [kesiapan data](data-readiness.md)). Keempat sumber ditemukan dan isi yang dirujuk terbaca. PDF mencantumkan beasiswa internal fakultas; dua DOCX mengacu pada Beasiswa Bank Indonesia. Kelompok perlu konfirmasi objek dan kewenangan narasumber. Aplikasi bukan kanal seleksi resmi BI.

| Rujukan / risiko | Implementasi baseline | Revisi dan batas | Verifikasi |
|---|---|---|---|
| PDF hlm. 2, tugas 2 dan DOCX tabel kriteria / tinggi | `app.store.seed_parameters`: `4,3,3,5,4`; `convert` menolak skala/masukan tidak sah. | Versi bobot laporan terpisah, dengan skala numerik legacy yang sudah terbukti sebagai baseline sementara, bukan skala final. Tidak mengubah seed/snapshot. | Bobot, normalisasi, batas kategori, dan ketidakcocokan signature/model. |
| PDF hlm. 2, tugas 4 / tinggi | `ml.engine.rank`: tanda eksponen, S dan V, ranking stabil benar; `_row` menerima skor positif di luar rentang. `app.views.wp` dan `app.relational.Run.freeze` mengarsipkan signature dan konfigurasi. | Batasi skor pada domain 1–5 di engine; pertahankan determinisme dan format arsip. | Range invalid, tie, S/V, integritas arsip. |
| Workbook dan PDF hlm. 2, tugas 5 / tinggi | `app.intake.stage_upload` membaca template internal; `ml.research` mengharapkan data lima kriteria dan izin eksplisit. | Adapter audit terpisah; klasifikasi kesiapan dan duplikat untuk ditinjau, tidak mengimpor sebagai lima kriteria. | Fixture workbook, kolom acak, nilai kosong, privasi, pemeriksaan kohor. |
| DOCX KF-02/04 dan PDF hlm. 2, tugas 4 / tinggi | `app.manage` memberi CRUD alternatif dan penilaian ke Penilai; belum ada gerbang yang berbasis verifikasi administrasi. `app.security` memeriksa role dan CSRF di server. | Pisahkan master, penilaian dan verifikasi tanpa menetapkan status lama otomatis; pertahankan mode lama dan lindungi snapshot. | Akses backend lintas peran, CSRF, transisi, WP hanya pada kandidat yang memenuhi syarat. |
| PDF hlm. 2, tugas 5–7 / tinggi | `ml.engine.train` memilih dengan CV dalam latih; threshold dan scaler berasal dari latih. `app.commands.train_command` menguji minimum sebelum mengeluarkan holdout. `app.modelio` menolak spesifikasi usang; `ml.validasi_lanjutan` memisahkan perbandingan manual. | Periksa minimum setelah holdout; jangan latih workbook yang belum lolos atau membuat label narasumber. | Integrasi dengan fixture, tidak ada irisan, model stale, status validasi belum lengkap. |
| PDF hlm. 2, personalisasi / sedang | `ml.individual.profile` sudah umum untuk web. `app.commands._individual_specs` masih tetap 0088 pada CLI. | CLI memakai formula yang sama; `0088` tetap default kompatibilitas dan preset builder lama. | `test_individual.py`, `test_uas_ml.py`: profil 0061, 0069, 0251, CLI dan isolasi model kelompok. |
| Operasional launcher dan snapshot / tinggi | `scripts/npm-launcher.cjs`, `scripts/runtime-standalone.cjs` dan `scripts/desktop_runtime.py` memisahkan demo sintetis, riset privat, dan pin runtime. Bytecode yang ditulis oleh pemanggilan Python langsung dapat menggagalkan verifikasi pohon runtime. | Launcher dan pin tidak diubah. Pakai `-B` dan `PYTHONDONTWRITEBYTECODE=1` untuk eksekusi langsung; jika perlu, verifikasi sumber runtime resmi sebelum pemulihan. | `npm run doctor`, `npm run demo`, `npm test`. |

## Menjalankan draft dan rollback

Dari akar repo, gunakan runtime terverifikasi (`$python` dari [audit workbook](data-readiness.md)). Buat direktori lokal baru di luar repo dan jangan pakai lokasi snapshot:

```powershell
$draft = Join-Path $env:LOCALAPPDATA ('Beasiswa-UAS-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $draft | Out-Null
$factory = 'app:create_uas_app(''' + ($draft -replace '\\', '/') + ''')'
& $python -B -m flask --app $factory init-db --uas-draft
& $python -B -m flask --app $factory create-admin
& $python -B -m flask --app $factory run --host 127.0.0.1
```

Buat akun Penilai dan Pimpinan melalui Admin. Admin mencatat ID pseudonim, memeriksa izin dan berkas di luar sistem, lalu menetapkan status. Penilai melengkapi penilaian kandidat yang lolos dan menjalankan WP. Pimpinan melihat status dan mengekspor hasil dari arsip. Jangan gunakan workbook asli sebagai berkas impor. Untuk data sah yang sudah lengkap, operator dapat menjalankan `train`, `train --reserve-ids <daftar-validasi>` atau `train --individual --nim 0251` melalui factory yang sama. Eksperimen individual dan validasi tidak mengganti model publik.

`init-db --uas-draft` menolak basis berisi tabel. Factory menyimpan `uas-draft.sqlite3` dan `uas-draft-models` terpisah. Tabel tambahan `applicant_review` menyimpan keputusan saat ini, bukan dokumen atau riwayat verifikasi. Tidak ada migrasi dari demo/riset atau konversi status otomatis. Untuk rollback, hentikan server draft; simpan direktori latihan utuh dan kembali ke `npm run demo` atau runtime penelitian yang berizin. Jangan menjalankan mode legacy pada database draft untuk seleksi karena mode legacy tidak memfilter status administrasi. Tidak perlu menghapus tabel, data, atau model.

## Opsi B

Implementasi profil enam kriteria draft tercatat di [docs/opsi-b.md](opsi-b.md). Audit workbook aktual melalui adapter Opsi B menghasilkan: 70 respons, 70/70 atribut lengkap, 62 metadata lengkap, 8 metadata perlu verifikasi, 70 izin belum tersedia, 0 layak, 0 pelatihan otomatis. Profil baru tidak menimpa lima kriteria, model lama, demo, atau snapshot penelitian.

## Bukti dan batas

- Baseline `npm test`: 13 Node lulus; 284 Python lulus, 2 dilewati. Demo terverifikasi: 64 alternatif sintetis, 320 penilaian, 1 arsip WP, model siap dan `/login` tersedia. Riset privat tidak tersedia di checkout ini; `npm run dev` menolak paket yang tidak lengkap tanpa beralih ke demo. Inventaris source QA diperbarui untuk 68 berkas; pin runtime dan checksum snapshot penelitian tidak berubah.
- Regresi awal: 13 Node lulus; 324 Python lulus, 1 gagal dan 2 dilewati. Inisialisasi ulang v2 menolak tabel `applicant_review`; diperbaiki agar pengecualian hanya berlaku saat review draft aktif.
- Regresi final `npm test`: 13 Node lulus; 325 Python lulus, 2 dilewati, 0 gagal (334,33 detik untuk Python).
- Pemeriksaan terarah setelah perbaikan: 26 lulus untuk profil WP dan peran; suite peran/manajemen/impor/web 21 lulus. Smoke test `init-db --uas-draft` melalui Flask CLI berhasil. `git diff --check` tidak menemukan kesalahan whitespace.
- Benchmark teknis, 96 baris sintetis: WP 1,8 ms; latih/evaluasi 5,47 detik pertama dan median 1,00 detik setelah pemanasan; prediksi 0,71 ms per baris. Pengukuran lokal, bukan bukti akurasi atau kinerja riset.
- Uji model mengukur reproduksi label WP, bukan keputusan narasumber. Ambang dan scaler dipasang pada data latih (termasuk fold dalam CV). Profil identik antarbaris masih dapat muncul di split berbeda; audit duplikat dan verifikasi pengisian berulang sebelum dataset nyata dirilis. Tidak ada model atau label manual baru dari workbook.
- NIM `0061`: bobot `[1,1,7,2,2]`, seed `61`; `0069`: `[1,1,7,10,5]`, seed `69`; `0251`: `[1,3,6,2,2]`, seed `251`. Ketiganya memakai 80:20. Lembar program membantu verifikasi, tidak menggantikan hitungan tangan bertanggal, dua skenario UAT, jurnal, kontribusi atas nama masing-masing, atau refleksi mahasiswa. Deklarasikan penggunaan AI sesuai PDF hlm. 3.
