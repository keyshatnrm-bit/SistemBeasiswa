# Railway deployment

Ruang Beasiswa demo akademik memakai SQLite persisten, skema relasional v2, enam kriteria Opsi B, 64 alternatif sintetis, WP, dan model ML demo.

## Konfigurasi

Wajib:

- `SECRET_KEY`: kunci sesi persisten, acak, minimal 32 byte.
- `COOKIE_SECURE=1`: cookie HTTPS Railway.
- `ADMIN_PASSWORD`: password kuat akun `admin`.
- `PENILAI_PASSWORD`: password kuat akun `penilai`.
- `PIMPINAN_PASSWORD`: password kuat akun `pimpinan`.

Opsional: `RAILWAY_DATA_DIR`, default `/data`.

Jangan commit nilai environment variable.

## Railway

1. Hubungkan repository dan branch `deploy/railway` melalui koneksi Railway.
2. Tambahkan persistent volume mount `/data`.
3. Set environment variables.
4. Railway memakai `Dockerfile`.

Build command: Docker build default.
Start command: `gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 2 --timeout 120 wsgi_railway:app`.
Healthcheck: `/healthz`.

Startup idempotent. Marker `railway-synthetic-demo-v1` mengunci bootstrap. Schema, akun, fixture, arsip WP, dan model demo hanya dibuat sekali. Fixture memakai 64 alternatif QA dan 384 penilaian yang sama untuk database, WP, dan training. Model demo dilatih di memori dari fixture tetap, dipasang melalui `portable_group` dan `PORTABLE_METRICS`, bukan `publish()`. Model riset Opsi B tetap ditolak. Database, arsip WP, dan akun ada di `/data`; model demo tidak perlu disimpan ke filesystem.

## Akun

Startup membuat tiga akun dari environment variables: username `admin`, `penilai`, `pimpinan`. Password tidak disimpan di repository. Setelah login, admin dapat mengelola akun.

## Batasan

Demo memakai data sintetis. Bukan keputusan penerimaan resmi. Model ML dilatih saat startup dari fixture demo dan hanya aktif jika signature fitur, konfigurasi, dan runtime cocok. SQLite memakai satu Gunicorn worker. Docker/Linux belum dapat diuji jika Docker tidak tersedia di laptop.
