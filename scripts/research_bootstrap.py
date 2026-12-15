"""Verify the closed projection before opening a private mutable research WORK."""
from contextlib import closing
import hashlib
from io import BytesIO
import json
import platform
import sqlite3
from importlib.metadata import version

from scripts.desktop import database_path, initializing, local, ready
from scripts.portabilitas_riset import MINIMAL_PINS, SIGNATURE
from scripts.private_files import private_acl

REFERENCE = ('assessment','aturan_versi','criterion','detail_bobot','detail_perhitungan_wp',
             'hasil_wp','konfigurasi_wp','perhitungan_wp','skala_penilaian','student')
REFERENCE_PIN = '02cffc7552f80efc65a7dca98710a8c54935add47de02257d421735f82ad15c3'
VALIDATION_PIN = '05f959a0071a41c2f3911e8eaec75fd70f2be5ed3ee43feb1e8eb70924df7327'


def compact(value):
    return json.dumps(value,sort_keys=True,allow_nan=False,separators=(',',':')).encode('ascii')


def check_reference(c, *, seed):
    # Bind both schema and the content of every immutable reference/archive table.
    # Mutable accounts, owner generations, predictions are deliberately NOT reset on restart.
    c.execute('pragma trusted_schema=off')
    c.execute('pragma query_only=on')
    h=hashlib.sha256()
    def feed(row):
        h.update(compact(row)+b'\n')
    if c.execute('pragma integrity_check').fetchall()!=[('ok',)] or c.execute('pragma foreign_key_check').fetchone():
        raise ValueError('Salinan SQLite tidak utuh.')
    for row in c.execute('select type,name,tbl_name,sql from sqlite_master order by type,name'):
        feed(row)
    for table in REFERENCE:  # literals only, never SQL from a manifest
        feed(table)
        n=len(c.execute('pragma table_info('+table+')').fetchall())
        order=','.join(str(i+1) for i in range(n))
        for row in c.execute('select * from '+table+' order by '+order):
            feed(row)
    if h.hexdigest()!=REFERENCE_PIN:
        raise ValueError('Skema/isi referensi research-v2 tidak cocok. WORK tidak ditimpa.')
    if seed and any(c.execute('select 1 from '+t+' limit 1').fetchone() for t in ('user','prediction','parameter_seed')):
        raise ValueError('Seed riset masih mengandung akun, prediksi, atau metadata lokal.')


# SHA-256 of the reviewed secure-delete/VACUUM projection, independent of any input.
SEED_PIN = '727ed0a5041ac9ff2d09e97e17582b9c82e75669fb033ee44fe7f4b5872af16f'


def check_bytes(blob, pin):
    if type(blob) is not bytes or hashlib.sha256(blob).hexdigest() != pin:
        raise ValueError('Proyeksi model atau identitas snapshot tidak cocok.')


def validate_inputs(seed, active, metrics, validation):
    from app.research_summary import validation_for
    check_bytes(seed, SEED_PIN)
    check_bytes(active, MINIMAL_PINS['active'])
    check_bytes(metrics, MINIMAL_PINS['metrics'])
    check_bytes(validation, VALIDATION_PIN)
    run = active.decode('ascii')
    metric = json.loads(metrics)
    expected = {'python':platform.python_version(), 'sklearn':version('scikit-learn'), 'numpy':version('numpy')}
    if (metric['versions'] != expected or metric['scope'] != 'kelompok' or not validation_for(validation, run)
            or [(s['test_size'], set(s['models'])) for s in metric['splits']] !=
            [(q, {'DecisionTreeClassifier', 'MLPClassifier'}) for q in (.3, .2)]):
        raise ValueError('Versi model, empat evaluasi, atau validasi akhir berbeda.')
    with closing(sqlite3.connect(':memory:')) as c:
        c.deserialize(seed)
        check_reference(c, seed=True)
    return run


FILES = ('work-seed.sqlite3', 'group.joblib', 'metrics.json', 'validation.json', 'active')


def validate(files):
    if set(files) != set(FILES):
        raise ValueError('Payload riset harus memuat tepat lima berkas.')
    check_bytes(files['group.joblib'], MINIMAL_PINS['model'])
    return validate_inputs(files['work-seed.sqlite3'], files['active'], files['metrics.json'], files['validation.json'])


def research_site(state, files):
    from app import create_app
    from app.store import db, signature
    import joblib
    from sqlalchemy.engine import URL
    files = dict(files)  # retain the same immutable bytes through validation, WORK creation and load
    run=validate(files)
    model=joblib.load(BytesIO(files['group.joblib']))  # only the independently pinned, reviewed projection
    if (model.get('cohort'),model.get('run_id'),model.get('parameter_signature'))!=('kelompok',run,SIGNATURE):
        raise ValueError('Model tidak kompatibel.')
    from scripts.desktop import ROOT
    state = local(state)
    if state.is_relative_to(ROOT) or any((p / '.git').exists() for p in (state, *state.parents)):
        raise ValueError('WORK harus di luar checkout.')
    private_acl(state)
    dest=local(state/'research')
    if not ready(dest):
        with initializing(dest) as stage:
            target = database_path(stage)
            target.touch(mode=0o600, exist_ok=False)
            private_acl(stage, target)
            target.write_bytes(files['work-seed.sqlite3'])
    target=database_path(dest)
    private_acl(dest,target)
    # Unlike immutable=1, mode=ro sees committed WAL transactions of an existing WORK.
    with closing(sqlite3.connect(target.as_uri()+'?mode=ro',uri=True)) as c:
        c.execute('begin')
        check_reference(c,seed=False)
    individual=local(dest/'individual')
    individual.mkdir(mode=0o700,exist_ok=True)
    private_acl(individual)
    site=create_app(dict(SCHEMA_RELATIONAL=True, LOCAL_ACCOUNT_MODE=True, RESEARCH_DESKTOP=True,
        MODEL_DIR=str(local(dest/'models')), RESEARCH_SUMMARY=files['validation.json'],
        PORTABLE_METRICS=files['metrics.json'], INDIVIDUAL_ENABLED=True,
        INDIVIDUAL_DIR=individual, SQLALCHEMY_DATABASE_URI=URL.create('sqlite',database=str(target)),
        SQLALCHEMY_ENGINE_OPTIONS={'hide_parameters':True}))
    site.extensions['portable_group']=(run,model)
    with site.app_context():
        try:
            if signature()!=SIGNATURE:
                raise ValueError('Parameter WORK berbeda dari model penelitian.')
        finally:
            db.session.remove(); db.engine.dispose()
    return site
