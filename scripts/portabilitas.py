"""Instalasi lokal terpisah. Jalankan dari root: python -m scripts.portabilitas -h."""
import argparse
import random
from contextlib import contextmanager
from pathlib import Path
import shutil


from app import create_app
from app.relational import initialize
from app.store import db
from scripts import portabilitas_riset as riset
from scripts.portabilitas_riset import local

INSTANCE = Path(__file__).resolve().parents[1] / 'instance'
MODES = ('kosong', 'demo', 'riset')


def directory(mode):
    if mode not in MODES:
        raise ValueError('Mode tidak dikenal.')
    return local(INSTANCE / ('portabilitas-' + mode))


@contextmanager
def new_directory(mode):
    target = directory(mode)
    target.parent.mkdir(mode=0o700, exist_ok=True)
    target.mkdir(mode=0o700)  # eksklusif; folder lama tidak pernah dibersihkan
    try:
        yield target
        (target / 'ready').write_text(mode, encoding='ascii')
    except BaseException:
        shutil.rmtree(target)
        raise


def site_at(target):
    return create_app({'SCHEMA_RELATIONAL': True,
                       'SQLALCHEMY_DATABASE_URI': 'sqlite:///' + (target / 'web.sqlite3').as_posix(),
                       'SQLALCHEMY_ENGINE_OPTIONS': {'hide_parameters': True},
                       'MODEL_DIR': str(target / 'models'), 'RESEARCH_SUMMARY': target / 'summary.json'})


def opened(mode):
    if mode == 'riset':
        raise ValueError('Gunakan npm run dev untuk penelitian dan research_owner export untuk paket privat.')
    target = directory(mode)
    marker = local(target / 'ready')
    if not marker.is_file() or marker.read_text(encoding='ascii') != mode or not local(target / 'web.sqlite3').is_file():
        raise ValueError('Instalasi mode ini belum siap.')
    return site_at(target)


def kosong_app():
    return opened('kosong')


def demo_app():
    return opened('demo')


def riset_app():
    raise ValueError('Gunakan npm run dev untuk penelitian dan research_owner export untuk paket privat.')


def restore(source, *, authorized):
    raise ValueError('Gunakan npm run dev untuk penelitian dan research_owner export untuk paket privat.')


def seed_demo():
    from app.modelio import publish
    from app.store import add_records, freeze_run, matrix, signature, spec
    from ml.engine import rank, train

    rng = random.Random(88)
    choices = (('2.8', '3.1', '3.4', '3.6', '3.9'), ('100', '1500000', '2500000', '4100000', '5900000'),
               ('1', '2', '3', '4', '5'), ('Tidak ada', 'Tingkat Nasional', 'Tingkat Internasional'),
               ('Tidak mengikuti organisasi', 'Anggota pasif', 'Anggota aktif'))
    keys = ('C1', 'C2', 'C3', 'C4', 'C5')
    add_records([(f'DEMO{i:03d}', {k: rng.choice(v) for k, v in zip(keys, choices)}) for i in range(64)])
    db.session.flush()
    cols = spec()
    codes, scores = matrix(cols)
    bundle, report = train(codes, scores, cols, seed=88)
    run = publish(bundle, dict(report, scope='kelompok', fixture='sintetis'), 'kelompok')
    threshold = bundle['threshold']
    db.session.add(freeze_run(signature(cols), dict(specs=cols, rows=rank(codes, scores, cols, threshold),
        threshold=threshold, model_run=run, matrix=dict(zip(codes, scores)), basis='median_model_latih')))
    db.session.commit()


def install(mode):
    if mode not in ('kosong', 'demo'):
        raise ValueError('Mode instalasi tidak dikenal.')
    with new_directory(mode) as target, site_at(target).app_context():
        try:
            initialize()
            if mode == 'demo':
                seed_demo()
        finally:
            db.session.remove()
            db.engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    for mode in ('kosong', 'demo'):
        sub.add_parser(mode)
    prep = sub.add_parser('siapkan', help='Dinonaktifkan; lihat scripts.research_owner --help')
    prep.add_argument('--sumber', required=True, type=Path)
    prep.add_argument('--tujuan', required=True, type=Path)
    prep.add_argument('--berizin', action='store_true', required=True)
    for mode in ('periksa', 'restore'):
        p = sub.add_parser(mode)
        p.add_argument('--sumber', required=True, type=Path)
        if mode == 'restore':
            p.add_argument('--berizin', action='store_true', required=True,
                           help='Pemilik mengizinkan artefak ini pada mesin lokal dengan ACL terbatas.')
    args = parser.parse_args()
    try:
        if args.mode == 'siapkan':
            riset.prepare_minimal(args.sumber, args.tujuan, authorized=args.berizin)
        elif args.mode == 'periksa':
            riset.inputs(args.sumber)  # hash/metadata saja; tidak memuat model atau menulis
        elif args.mode == 'restore':
            restore(args.sumber, authorized=args.berizin)
        else:
            install(args.mode)
    except (OSError, ValueError, KeyError):
        # Jangan bocorkan nilai/path dari exception I/O, JSON atau SQL.
        parser.exit(2, 'Ditolak: periksa izin, versi, checksum, dan tujuan baru.\n')
    print('Selesai:', args.mode)


if __name__ == '__main__':
    main()