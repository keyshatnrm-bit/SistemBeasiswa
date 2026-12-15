"""Salin snapshot v1 ke basis SQLite v2 baru; sumber dibuka read-only, tidak diubah."""
import argparse
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from sqlalchemy import func, select
from app import create_app
from app.relational import SHARED, ScaleRule, Run, Cell, initialize
from app.store import db, matrix, spec, signature, Student

ROOT = Path(__file__).resolve().parents[1] / 'instance'


def backup(source, dst):
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro', uri=True)) as src, closing(sqlite3.connect(dst)) as copy:
        src.backup(copy)
        if copy.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or copy.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Cadangan SQLite tidak lolos pemeriksaan integritas.')


def migrate(source, out):
    source=source.resolve(strict=True); out=out.resolve(); src=(source/'web.sqlite3').resolve(strict=True)
    if out.is_relative_to(source): raise ValueError('Gunakan direktori saudara baru, bukan direktori sumber.')
    out.mkdir(exist_ok=False); dest=out/'web.sqlite3'; saved=out/'backup-v1.sqlite3'; backup(src,saved)
    common={'MODEL_DIR':str(out/'models'), 'SQLALCHEMY_ENGINE_OPTIONS':{'hide_parameters':True}}
    v1=create_app(dict(common,SQLALCHEMY_DATABASE_URI='sqlite:///'+saved.as_posix()))
    v2=create_app(dict(common,SCHEMA_RELATIONAL=True,SQLALCHEMY_DATABASE_URI='sqlite:///'+dest.as_posix()))
    with v1.app_context():
        oldspec=spec(); oldmatrix=matrix(); db.session.remove(); db.engine.dispose()
    with closing(sqlite3.connect(saved.as_uri()+'?mode=ro',uri=True)) as c, v2.app_context():
        c.row_factory=sqlite3.Row
        expected={t.name for t in SHARED}|{'scale','wp_run'}
        if {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}!=expected:
            raise ValueError('Tabel sumber tidak sesuai snapshot v1. Tidak ada cutover.')
        initialize(seed=False)
        try:
            for t in SHARED:
                # Nama tabel dari metadata program, bukan dari argumen pengguna.
                rows=[dict(r) for r in c.execute(f'SELECT * FROM "{t.name}"')]
                if rows:
                    if t.name=='prediction':
                        from datetime import datetime
                        for r in rows: r['created_at']=datetime.fromisoformat(r['created_at'])
                    db.session.execute(t.insert(),rows)
            for r in c.execute('SELECT * FROM scale ORDER BY id'):
                rule=ScaleRule(id=r['id'],criterion_id=r['criterion_id'],score=r['score']); rule.rule=json.loads(r['rule']); db.session.add(rule)
            from datetime import datetime
            for r in c.execute('SELECT * FROM wp_run ORDER BY id'):
                run=Run.freeze(r['signature'],json.loads(r['payload'])); run.id=r['id']; run.created_at=datetime.fromisoformat(r['created_at']); db.session.add(run)
            db.session.flush(); db.session.expire_all()
            if signature()!=signature(oldspec) or matrix()!=oldmatrix: raise ValueError('Spesifikasi atau matriks berbeda. Tidak ada cutover.')
            for r in c.execute('SELECT id,payload FROM wp_run'):
                migrated=db.session.get(Run,r['id'])
                if migrated is None or migrated.payload!=json.loads(r['payload']): raise ValueError('Hasil arsip tidak setara.')
            audit=dict(students=db.session.scalar(select(func.count()).select_from(Student)),runs=Run.query.count(),cells=Cell.query.count(),
                       scales=ScaleRule.query.count(),config_signature=signature(),schema='relasional-v2',backup_sha256=hashlib.sha256(saved.read_bytes()).hexdigest())
            db.session.commit()
        finally:
            db.session.remove(); db.engine.dispose()
    # Model harus berasal dari snapshot lokal tepercaya; salin utuh, jangan latih ulang.
    if (source/'models').is_dir(): shutil.copytree(source/'models',out/'models')
    if (source/'summary.json').is_file(): shutil.copyfile(source/'summary.json',out/'summary.json')
    # Penanda siap ditulis terakhir: folder parsial tidak dapat dipilih oleh factory snapshot.
    (out/'migration.json').write_text(json.dumps(audit,indent=2),encoding='utf-8'); return audit


def main():
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--source',default='research'); ap.add_argument('--out',required=True); args=ap.parse_args()
    src=(ROOT/args.source).resolve(); out=(ROOT/args.out).resolve()
    if src.parent!=ROOT or out.parent!=ROOT: ap.error('Gunakan dua nama folder langsung di instance/.')
    try: result=migrate(src,out)
    except (FileExistsError,FileNotFoundError,ValueError) as exc: ap.exit(2,f'Migrasi dihentikan: {exc}\n')
    print(f"Terverifikasi: {result['students']} alternatif, {result['runs']} arsip, {result['cells']} sel beku. Sumber tidak ditulis.")

if __name__=='__main__': main()
