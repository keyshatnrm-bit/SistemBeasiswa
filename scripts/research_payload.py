"""Read the portable research projection. Never search other checkouts or user state."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from scripts.desktop import local, source_db_bytes
from scripts.private_files import read_small
from scripts.research_bootstrap import compact, validate, validate_inputs

FILES = ('work-seed.sqlite3', 'group.joblib', 'metrics.json', 'validation.json', 'active')
MISSING = 'Payload riset tidak lengkap. Sediakan lima berkas research-private/ atau snapshot instance/ pemilik.'
MIGRATION = '7b5e125fccd145e191c11691c3444e019976da441ab4d03554694e0d9358c9fc'
PROVENANCE = '48578d4bf86bf5c06d79f24d1d07c58378b6bdfd333644d0e4d9eadcf3399bcb'
SOURCE_NAMES = {'research-v2': {'migration.json','summary.json','web.sqlite3','models'},
                'validasi-berikut': {'summary.json','provenance.json','models'}}


def _source_tree(root, *, overlay, run_ids):
    """Reject links/unexpected paths; never read row-level CSV evaluation files."""
    if not root.is_dir():
        raise FileNotFoundError(MISSING)
    expected_root_files = ({'summary.json','provenance.json','validasi-kasus.csv'} if overlay else
                           {'migration.json','summary.json','web.sqlite3','backup-v1.sqlite3'})
    expected_root_dirs = {'models'}
    entries = list(root.iterdir())
    present_files = {p.name for p in entries if p.is_file()}
    present_dirs = {p.name for p in entries if p.is_dir()}
    if expected_root_files - present_files or expected_root_dirs - present_dirs:
        raise FileNotFoundError(MISSING)
    if present_files - expected_root_files or present_dirs - expected_root_dirs:
        raise ValueError('Snapshot sumber memuat link atau file tambahan.')
    for entry in entries:
        local(entry)  # metadata only: never open backups, CSVs or non-active models
    model_dir = root/'models'
    expected_runs = {run_ids['validasi']} if overlay else set(run_ids.values())
    expected_files = set() if overlay else {'active'}
    children = [local(p) for p in model_dir.iterdir()]
    if ({p.name for p in children if p.is_dir()} != expected_runs or
            {p.name for p in children if p.is_file()} != expected_files):
        raise ValueError('Direktori run tidak sesuai dengan ringkasan terpin.')
    for path in children:
        if not path.is_dir():
            continue
        files = [local(p) for p in path.iterdir()]
        names = {f.name for f in files}
        required = {'model.joblib', 'metrics.json'}
        if not required <= names:
            raise FileNotFoundError(MISSING)
        if names - required - {'split-20.csv','split-30.csv'} or any(not f.is_file() for f in files):
            raise ValueError('Direktori model memuat link atau file tambahan.')


def _pinned(path, digest):
    from app.research_summary import matching_json_bytes
    blob = read_small(path)
    actual = matching_json_bytes(blob, digest)
    if actual is None:
        raise ValueError('Identitas snapshot tidak cocok.')
    return actual


def projection(instance):
    """Build the five pinned files in memory. The owner's checkout is read-only."""
    from app.research_summary import final_summary_for
    from scripts import portabilitas_riset as r
    from scripts.desktop import FINAL_SUMMARY_SHA256
    source = local(instance / 'research-v2')
    overlay = local(instance / 'validasi-berikut')
    baseline = _pinned(source / 'summary.json', r.PINS['summary'])
    summary = _pinned(overlay / 'summary.json', FINAL_SUMMARY_SHA256)
    runs = json.loads(baseline)['runs']
    run = runs['kelompok']
    _pinned(source / 'migration.json', MIGRATION)
    provenance = _pinned(overlay / 'provenance.json', PROVENANCE)
    final = final_summary_for(baseline, summary, run, provenance)
    if not final:
        raise ValueError('Overlay validasi tidak terikat pada snapshot sumber.')
    _source_tree(source, overlay=False, run_ids=runs)
    _source_tree(overlay, overlay=True, run_ids=final['runs'])
    _, blobs = r.group(source, r.PINS)
    model_dir = Path('models', run)
    raw_db = source_db_bytes(source / 'web.sqlite3')
    with closing(sqlite3.connect(':memory:')) as db:
        db.deserialize(raw_db)
        db.execute('pragma trusted_schema=off')
        db.execute('pragma secure_delete=on')
        for table in ('user', 'prediction', 'parameter_seed'):
            db.execute('delete from ' + table)
        db.commit(); db.execute('vacuum')
        seed = db.serialize()
    v = final['validation']
    agg = {k:v[k] for k in ('n_valid','n_matched','n_submitted','n_pool','n_fit','overlap')}
    agg.update({k:{field:v[k][field] for field in ('labels','n','confusion_matrix')} for k in ('wp','ml')})
    validation = compact(dict(n_valid=final['n_valid'],
        runs={k:final['runs'][k] for k in ('kelompok','validasi')}, validation=agg))
    active = blobs[Path('models/active')]
    metrics = r.portable_metrics(blobs[model_dir/'metrics.json'])
    validate_inputs(seed, active, metrics, validation)
    files = {'work-seed.sqlite3':seed, 'active':active, 'metrics.json':metrics, 'validation.json':validation,
             'group.joblib':r.portable_model(blobs[model_dir/'model.joblib'], run)}
    validate(files)
    return files


def load(project):
    try:
        project = local(project)
        folder = local(project / 'research-private')
        if not folder.exists():
            return projection(project / 'instance')
        if not folder.is_dir():
            raise ValueError('research-private/ harus berupa direktori.')
        names = {entry.name for entry in folder.iterdir()}
        if names - set(FILES):
            raise ValueError('Payload memuat berkas tambahan.')
        if names != set(FILES):
            raise FileNotFoundError(MISSING)
        from scripts.private_files import private_acl
        private_acl(folder, *(folder / name for name in FILES))
        files = {name:read_small(folder / name) for name in FILES}
        validate(files)
        return files
    except FileNotFoundError:
        raise FileNotFoundError(MISSING) from None
