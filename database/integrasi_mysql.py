"""Pemeriksaan read-only; hanya --terapkan membuat view, tidak pernah mengubah tabel."""
import argparse
import os
import re
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.store import db

VIEWS = ("v1_skala_kategori", "v1_skala_rentang", "v1_wp_bobot", "v1_wp_aturan", "v1_wp_hasil")


class TargetTidakSesuai(ValueError):
    pass


def periksa(conn, nama):
    """Tidak membaca data aplikasi. Kembalikan nama view versi ini yang sudah ada."""
    if conn.dialect.name != "mysql" or conn.scalar(text("SELECT DATABASE()")) != nama or not nama:
        raise TargetTidakSesuai("Dialek atau nama database tidak sesuai.")
    versi = conn.scalar(text("SELECT VERSION()"))
    angka = re.match(r"(\d+)\.(\d+)\.(\d+)", versi)
    if not angka or "mariadb" in versi.lower() or tuple(map(int, angka.groups())) < (8, 0, 21):
        raise TargetTidakSesuai("Proyeksi memerlukan MySQL 8.0.21+ (JSON null pada JSON_TABLE).")
    meta = inspect(conn)
    tables = set(meta.get_table_names())
    for t in db.metadata.sorted_tables:
        if t.name not in tables or not set(t.c.keys()) <= {c["name"] for c in meta.get_columns(t.name)}:
            raise TargetTidakSesuai("Kolom atau tabel inti ORM tidak sesuai.")
        if list(t.primary_key.columns.keys()) != meta.get_pk_constraint(t.name)["constrained_columns"]:
            raise TargetTidakSesuai("Kunci primer tabel inti tidak sesuai.")
    if tables.intersection(VIEWS):
        raise TargetTidakSesuai("Nama view sudah ditempati tabel. Tidak ditimpa.")
    ada = set(meta.get_view_names())
    return tuple(v for v in VIEWS if v in ada)


def pasang(conn, nama):
    if periksa(conn, nama):
        raise TargetTidakSesuai("View versi ini sudah ada (lengkap/sebagian). Tidak ditimpa.")
    path = Path(__file__).with_name("integrasi_v1.sql")
    ddl = "\n".join(s for s in path.read_text(encoding="utf-8").splitlines() if not s.startswith("--"))
    statements = [s.strip() for s in ddl.split(";") if s.strip()]
    if len(statements) != len(VIEWS) or any(not s.startswith(
        f"CREATE ALGORITHM=TEMPTABLE SQL SECURITY INVOKER VIEW {v} AS\nSELECT ")
        for s, v in zip(statements, VIEWS)
    ):
        raise TargetTidakSesuai("DDL versi ini tidak sesuai daftar proyeksi.")
    for statement in statements:
        conn.exec_driver_sql(statement)
    if periksa(conn, nama) != VIEWS:
        raise TargetTidakSesuai("Pemasangan tidak lengkap. Periksa metadata sebelum mengulang.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Nama database yang sudah diperiksa operator.")
    parser.add_argument("--terapkan", action="store_true", help="Buat lima view baru pada target tersebut.")
    args = parser.parse_args()
    try:
        url = make_url(os.environ.get("INTEGRASI_MYSQL_URL", ""))
        if url.drivername != "mysql+pymysql" or not url.database or url.database != args.database:
            raise TargetTidakSesuai("Target eksplisit INTEGRASI_MYSQL_URL / --database tidak cocok.")
        engine = create_engine(url, hide_parameters=True)
        try:
            with engine.connect() as conn:
                if args.terapkan:
                    pasang(conn, args.database)
                ada = periksa(conn, args.database)
                print(f"Metadata diperiksa: {len(ada)}/{len(VIEWS)} nama view tersedia.")
        finally:
            engine.dispose()
    except TargetTidakSesuai as err:
        print(str(err), file=sys.stderr)
        return 2
    except (OSError, ValueError, SQLAlchemyError):
        print("Gagal memeriksa/memasang. Periksa koneksi, hak akses dan metadata; "
              "DDL MySQL yang sudah berhasil mungkin tersimpan.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
