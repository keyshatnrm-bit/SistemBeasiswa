"""Empat input yang disetujui untuk snapshot v2 ini. Tidak menerima manifest dari sumber."""
import hashlib
import json
import platform
import stat
from importlib.metadata import version
from pathlib import Path

from app.modelio import checked_id

# Pin dari artefak lokal research-v2; bukan bukti izin dan bukan API untuk snapshot lain.
PINS = {
    'active': '8bcc04ea1271bd8d4c1fcf66d15071f5054053e54de8ebbd5d2dd0d7d3151a2a',
    'model': '766d1817fb29c5116e7fd57ef32ed4d61f485297d028a564b28c227bbaa9af6e',
    'metrics': '1d697ea1541ab9a071eee37e16c85f9648db8b576e06631f41c0fe7c18266ee3',
    'summary': 'ab11ce2729049df2dafad7acdeb3d58d82612f051d06d3595d437884e06765fb',
}
SIGNATURE = '21316c1cbbe12ecd4887a4cc102015b9c85b74e906238c5cc54a8f9b30d4b818'


def local(path):
    path = Path(path)
    if path.anchor.startswith(('\\', '//')) and len(path.anchor) > 1 or '..' in path.parts:
        raise ValueError('Gunakan path lokal tanpa traversal.')
    path = path.absolute()
    if platform.system() == 'Windows':
        from ctypes import windll
        # Tolak drive jaringan yang memiliki huruf drive, serta tipe tak dikenal.
        if windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6):
            raise ValueError('Gunakan drive lokal yang dapat diverifikasi.')
    for item in (*reversed(path.parents), path):
        try:
            st = item.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or stat.S_ISREG(st.st_mode) and st.st_nlink != 1):
            raise ValueError('Link/junction tidak diizinkan.')
    return path


def verified(path, key, pins):
    path = local(path)
    if not path.is_file():
        raise ValueError('Berkas wajib tidak tersedia.')
    with path.open('rb') as f:
        data = f.read(2**20 + 1)
    if len(data) <= 2**20 and key in ('metrics', 'summary'):
        from app.research_summary import matching_json_bytes
        pinned = matching_json_bytes(data, pins[key])
        if pinned is not None:
            return pinned
    if len(data) > 2**20 or hashlib.sha256(data).hexdigest() != pins[key]:
        raise ValueError('Artefak berbeda dari salinan tepercaya.')
    return data


def group(source, pins=None, *, missing_pointer=None):
    if pins is None:
        pins = MINIMAL_PINS
    active = local(source / 'models/active')
    if missing_pointer is None or active.exists():
        pointer = verified(active, 'active', pins)
    else:
        pointer = checked_id(missing_pointer).encode('ascii')
        if hashlib.sha256(pointer).hexdigest() != pins['active']:
            raise ValueError('Identitas pointer tidak cocok.')
    run = checked_id(pointer.decode('ascii').strip())
    parent = source / 'models' / run
    metrics = verified(parent / 'metrics.json', 'metrics', pins)
    report = json.loads(metrics)
    versions = {'python': platform.python_version(), 'sklearn': version('scikit-learn'), 'numpy': version('numpy')}
    if report['scope'] != 'kelompok' or report['versions'] != versions:
        raise ValueError('Lingkup/versi model tidak cocok. Jangan memuat joblib.')
    return run, {Path('models/active'): pointer, Path('models', run, 'metrics.json'): metrics,
                 Path('models', run, 'model.joblib'): verified(parent / 'model.joblib', 'model', pins)}


def _inputs(source, pins, *, missing_pointer=None):
    source = local(source)
    run, files = group(source, pins, missing_pointer=missing_pointer)
    summary = json.loads(verified(source / 'summary.json', 'summary', pins))
    # Proyeksi eksplisit untuk app.research_summary.validation_for; tanpa daftar kasus.
    runs = {k: checked_id(summary['runs'][k]) for k in ('kelompok', 'validasi')}
    if runs['kelompok'] != run or runs['validasi'] == run:
        raise ValueError('Run ringkasan tidak sesuai.')
    val = summary['validation']
    agg = {k: val[k] for k in ('n_valid', 'n_matched', 'n_submitted', 'n_fit', 'n_pool', 'overlap')}
    for k in ('wp', 'ml'):
        agg[k] = {field: val[k][field] for field in ('labels', 'n', 'confusion_matrix')}
    files[Path('summary.json')] = json.dumps(dict(n_valid=summary['n_valid'], runs=runs, validation=agg),
                                              allow_nan=False, indent=2).encode('ascii')
    return run, files


# Pin keluaran ditetapkan dari snapshot tepercaya, bukan manifest yang dikirim.
MINIMAL_PINS = {
    'active':'8bcc04ea1271bd8d4c1fcf66d15071f5054053e54de8ebbd5d2dd0d7d3151a2a',
    'metrics':'15b1d59a60e0e64b89f54c5fd712282f978ee6dd9e527da42f61831af6a98c8b',
    'model':'ada83a52f90ea8dc1f8382a00ad2bd6aaf026a0aa14cea7fba52d3f3a40213ed',
    'summary':'52f3e4543682fffe2fb2c9e2a43c3af51283245962efd12dbb746d18823a43fc',
}


def inputs(source):
    """Periksa paket pertukaran minimal; tidak pernah deserialisasi di sini."""
    return _inputs(source, MINIMAL_PINS)


def inference_files(source, *, missing_pointer=None):
    """Pemilik saja: proyeksikan snapshot lokal terverifikasi, tanpa fit baru."""
    run, files = _inputs(source, PINS, missing_pointer=missing_pointer)
    base = Path('models', run)
    files[base/'model.joblib'] = portable_model(files[base/'model.joblib'], run)
    files[base/'metrics.json'] = portable_metrics(files[base/'metrics.json'])
    return files


def portable_model(blob, run):
    import io
    import joblib
    if hashlib.sha256(blob).hexdigest() != PINS['model']:
        raise ValueError('Model sumber berbeda dari model kelompok yang ditinjau.')
    original = joblib.load(io.BytesIO(blob))
    keys = ('model','model_name','threshold','specs','features','seed','test_size','rule',
            'versions','parameter_signature','cohort','run_id')
    clean = {k: original[k] for k in keys}
    if clean['cohort'] != 'kelompok' or clean['run_id'] != run:
        raise ValueError('Versi model tidak sesuai.')
    out = io.BytesIO(); joblib.dump(clean, out, protocol=4)
    return out.getvalue()


def portable_metrics(blob):
    m = json.loads(blob)
    public = {k: m[k] for k in ('versions','scope','seed','selected','selection')}
    public['splits'] = [{key: split[key] for key in ('test_size','threshold','n_train','n_test','train_support','models')}
                        for split in m['splits']]
    return json.dumps(public, allow_nan=False, sort_keys=True, separators=(',',':')).encode('ascii')


def prepare_minimal(source, destination, *, authorized):
    raise ValueError('Gunakan npm run dev untuk penelitian dan research_owner export untuk paket privat.')
