-- MySQL 8.0.21+; khusus skema ORM. Gunakan pemeriksa integrasi_mysql.
-- Lima VIEW baca-saja (TEMPTABLE), hak pemanggil. Tidak menyalin baris.
CREATE ALGORITHM=TEMPTABLE SQL SECURITY INVOKER VIEW v1_skala_kategori AS
SELECT s.id AS skala_id, x.kategori
FROM scale AS s
CROSS JOIN JSON_TABLE(s.rule, '$' COLUMNS (
    tipe VARCHAR(16) PATH '$.type', kategori TEXT PATH '$.value'
)) AS x
WHERE x.tipe = 'category';

CREATE ALGORITHM=TEMPTABLE SQL SECURITY INVOKER VIEW v1_skala_rentang AS
SELECT s.id AS skala_id, x.batas_bawah, x.batas_atas,
       x.inklusif_bawah, x.inklusif_atas, x.bulat
FROM scale AS s
CROSS JOIN JSON_TABLE(s.rule, '$' COLUMNS (
    tipe VARCHAR(16) PATH '$.type', batas_bawah TEXT PATH '$.min',
    batas_atas TEXT PATH '$.max', inklusif_bawah TINYINT PATH '$.min_inclusive',
    inklusif_atas TINYINT PATH '$.max_inclusive', bulat TINYINT PATH '$.integer'
)) AS x
WHERE x.tipe = 'range';

CREATE ALGORITHM=TEMPTABLE SQL SECURITY INVOKER VIEW v1_wp_bobot AS
SELECT w.id AS run_id, c.kriteria_ke, c.kode, c.nama, c.bobot, c.jenis
FROM wp_run AS w
CROSS JOIN JSON_TABLE(w.payload, '$.specs[*]' COLUMNS (
    kriteria_ke FOR ORDINALITY, kode VARCHAR(64) PATH '$.code',
    nama VARCHAR(120) PATH '$.name', bobot DOUBLE PATH '$.weight',
    jenis VARCHAR(8) PATH '$.kind'
)) AS c;

CREATE ALGORITHM=TEMPTABLE SQL SECURITY INVOKER VIEW v1_wp_aturan AS
SELECT w.id AS run_id, x.kriteria_ke, x.aturan_ke, x.skor, x.tipe, x.kategori,
       x.batas_bawah, x.batas_atas, x.inklusif_bawah, x.inklusif_atas, x.bulat
FROM wp_run AS w
CROSS JOIN JSON_TABLE(w.payload, '$.specs[*]' COLUMNS (
    kriteria_ke FOR ORDINALITY,
    NESTED PATH '$.scales[*]' COLUMNS (
        aturan_ke FOR ORDINALITY, skor INT PATH '$.score', tipe VARCHAR(16) PATH '$.type',
        kategori TEXT PATH '$.value', batas_bawah TEXT PATH '$.min', batas_atas TEXT PATH '$.max',
        inklusif_bawah TINYINT PATH '$.min_inclusive', inklusif_atas TINYINT PATH '$.max_inclusive',
        bulat TINYINT PATH '$.integer'
    )
)) AS x
WHERE x.aturan_ke IS NOT NULL;

CREATE ALGORITHM=TEMPTABLE SQL SECURITY INVOKER VIEW v1_wp_hasil AS
SELECT w.id AS run_id, h.hasil_ke, h.kode, h.nilai_s, h.nilai_v, h.peringkat, h.label_wp
FROM wp_run AS w
CROSS JOIN JSON_TABLE(w.payload, '$.rows[*]' COLUMNS (
    hasil_ke FOR ORDINALITY, kode VARCHAR(64) PATH '$.code', nilai_s DOUBLE PATH '$.s',
    nilai_v DOUBLE PATH '$.v', peringkat INT PATH '$.rank', label_wp INT PATH '$.label'
)) AS h;
