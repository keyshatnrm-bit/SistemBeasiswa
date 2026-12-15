"""Synthetic regressions: never open the owner's instance or train a model."""
import hashlib
import sqlite3

import pytest

from scripts import research_bootstrap as bootstrap


def test_unpinned_seed_rejected_before_parsing_even_if_other_pins_match(monkeypatch):
    files = {'active': b'run', 'metrics.json': b'{}', 'group.joblib': b'not a pickle',
             'validation.json': b'{}', 'work-seed.sqlite3': b'not sqlite'}
    for key, name in [('active', 'active'), ('metrics', 'metrics.json'), ('model', 'group.joblib')]:
        monkeypatch.setitem(bootstrap.MINIMAL_PINS, key, hashlib.sha256(files[name]).hexdigest())
    monkeypatch.setattr(bootstrap, 'VALIDATION_PIN', hashlib.sha256(files['validation.json']).hexdigest())
    monkeypatch.setattr(bootstrap.json, 'loads', lambda *a: pytest.fail('parsed before seed pin'))
    monkeypatch.setattr(sqlite3, 'connect', lambda *a: pytest.fail('opened SQLite before seed pin'))
    with pytest.raises(ValueError):
        bootstrap.validate(files)


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    """Generated closed owner snapshot; fixture hashes replace release pins only in this test."""
    from contextlib import closing
    import io
    import json
    import platform
    from importlib.metadata import version
    import joblib
    from scripts import desktop, portabilitas_riset as r, research_payload as p

    def sha(blob):
        return hashlib.sha256(blob).hexdigest()

    def dump(value):
        return json.dumps(value).encode()

    def model_bytes(value):
        output = io.BytesIO()
        joblib.dump(value, output, protocol=4)
        return output.getvalue()

    instance = tmp_path / 'instance'
    src = instance / 'research-v2'
    overlay = instance / 'validasi-berikut'
    run = '1' * 32
    group = src / 'models' / run
    group.mkdir(parents=True); overlay.mkdir()
    valid = src / 'models' / ('2' * 32); valid.mkdir()
    indiv = src / 'models' / ('3' * 32); indiv.mkdir()
    val_overlay = overlay / 'models' / ('4' * 32); val_overlay.mkdir(parents=True)
    for folder in (valid, indiv, val_overlay):
        (folder / 'model.joblib').write_bytes(b'not opened; outside active verified projection')
        (folder / 'metrics.json').write_bytes(b'not opened')
        (folder / 'split-30.csv').write_bytes(b'private evaluation records untouched')
    (valid / 'split-20.csv').write_bytes(b'private records untouched')
    (src / 'migration.json').write_bytes(b'{}')
    (src / 'backup-v1.sqlite3').write_bytes(b'private backup untouched')
    (overlay / 'validasi-kasus.csv').write_bytes(b'private row-level input untouched')
    with closing(sqlite3.connect(':memory:')) as c:
        for table in ('student', 'user', 'prediction', 'parameter_seed'):
            c.execute('create table ' + table + '(id integer primary key)')
            c.execute('insert into ' + table + ' values(1)')
        c.commit(); raw = c.serialize()
    with closing(sqlite3.connect(':memory:')) as c:
        c.deserialize(raw)
        c.execute('pragma secure_delete=on')
        for table in ('user', 'prediction', 'parameter_seed'):
            c.execute('delete from ' + table)
        c.commit(); c.execute('vacuum'); seed = c.serialize()
        logical = hashlib.sha256()
        for row in c.execute('select type,name,tbl_name,sql from sqlite_master order by type,name'):
            logical.update(bootstrap.compact(row) + b'\n')
        for item in ('student', [1]):
            logical.update(bootstrap.compact(item) + b'\n')
    (src / 'web.sqlite3').write_bytes(raw)
    cm = dict(n=10, labels=[0, 1], confusion_matrix=[[5, 0], [0, 5]])
    runs = dict(kelompok=run, validasi='2'*32, individual='3'*32)
    agg = dict(n_valid=10, n_matched=10, n_submitted=10, n_pool=50, n_fit=40, overlap=0, wp=cm, ml=cm)
    summary = dict(n_valid=60, runs=runs, validation=agg)
    baseline = dump(summary); final = dump(dict(summary, runs=dict(runs, validasi='4'*32), extra='source-only'))
    prov = dump(dict(baseline_summary_sha256=sha(baseline)))
    for path, blob in [(src/'summary.json', baseline), (overlay/'summary.json', final),
                       (overlay/'provenance.json', prov)]:
        path.write_bytes(blob)
    versions = {'python': platform.python_version(), 'sklearn': version('scikit-learn'), 'numpy': version('numpy')}
    clean = dict(model='fixture', model_name='fixture', threshold=1, specs=[], features=[], seed=1,
                 test_size=.3, rule={}, versions=versions, parameter_signature=r.SIGNATURE, cohort='kelompok', run_id=run)
    splits = [dict(test_size=s, threshold=1, n_train=40, n_test=10, train_support={},
                   models={'DecisionTreeClassifier': {}, 'MLPClassifier': {}}) for s in (.3, .2)]
    metrics = dict(versions=versions, scope='kelompok', seed=1, selected='fixture', selection={}, splits=splits)
    raw_model = model_bytes(dict(clean, case_hashes=['source-only']))
    raw_metrics = dump(dict(metrics, case_hashes=['source-only']))
    for path, blob in [(group/'model.joblib', raw_model), (group/'metrics.json', raw_metrics),
                       (src/'models/active', run.encode())]:
        path.write_bytes(blob)
    projected = {'work-seed.sqlite3':seed, 'active':run.encode(), 'group.joblib':model_bytes(clean),
                 'metrics.json':bootstrap.compact(metrics), 'validation.json':bootstrap.compact(
                     dict(n_valid=60, runs=dict(kelompok=run, validasi='4'*32), validation=agg))}
    monkeypatch.setattr(desktop, 'SOURCE_DB_SHA256', sha(raw))
    monkeypatch.setattr(desktop, 'FINAL_SUMMARY_SHA256', sha(final))
    monkeypatch.setattr(p, 'PROVENANCE', sha(prov)); monkeypatch.setattr(p, 'MIGRATION', sha(b'{}'))
    monkeypatch.setattr(bootstrap, 'REFERENCE', ('student',))
    monkeypatch.setattr(bootstrap, 'REFERENCE_PIN', logical.hexdigest())
    monkeypatch.setattr(bootstrap, 'SEED_PIN', sha(seed))
    monkeypatch.setattr(bootstrap, 'VALIDATION_PIN', sha(projected['validation.json']))
    for key, filename, original in [('active','active',run.encode()), ('metrics','metrics.json',raw_metrics),
                                    ('model','group.joblib',raw_model)]:
        monkeypatch.setitem(bootstrap.MINIMAL_PINS, key, sha(projected[filename]))
        monkeypatch.setitem(r.PINS, key, sha(original))
    monkeypatch.setitem(r.PINS, 'summary', sha(baseline))
    return group, projected


def test_source_projection_is_exact_and_preserves_source(tmp_path, snapshot):
    from scripts.research_payload import load
    group, expected = snapshot
    original = {p:p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    assert load(tmp_path) == expected
    assert original == {p:p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


@pytest.mark.parametrize('damage,expected', [('model-missing', FileNotFoundError), ('extra', ValueError),
    ('seed-pin', ValueError), ('logical-pin', ValueError), ('validation-pin', ValueError), ('db-changed', ValueError)])
def test_bad_source_never_loads_model(tmp_path, snapshot, monkeypatch, damage, expected):
    import joblib
    from scripts.research_payload import load
    group, _ = snapshot
    if damage == 'model-missing':
        (group / 'model.joblib').unlink()
    elif damage == 'extra':
        (group / 'unexpected').touch()
    elif damage == 'db-changed':
        with (group.parents[1] / 'web.sqlite3').open('ab') as f:
            f.write(b'changed')
    else:
        pin = {'seed-pin':'SEED_PIN', 'logical-pin':'REFERENCE_PIN', 'validation-pin':'VALIDATION_PIN'}[damage]
        monkeypatch.setattr(bootstrap, pin, '0' * 64)
    monkeypatch.setattr(joblib, 'load', lambda *_: pytest.fail('deserialized model before checks'))
    with pytest.raises(expected) as err:
        load(tmp_path)
    assert str(tmp_path) not in str(err.value)


def test_research_site_enables_individual_and_preserves_mutable_work(tmp_path, snapshot, monkeypatch):
    from app import store
    from scripts.research_payload import load
    _, files = snapshot
    assert load(tmp_path) == files
    state = tmp_path/'private-state'; state.mkdir(mode=0o700)
    monkeypatch.setattr(store, 'signature', lambda: bootstrap.SIGNATURE)
    for _ in range(2):
        site = bootstrap.research_site(state, files)
        assert site.config['INDIVIDUAL_ENABLED'] is True
        assert site.config['INDIVIDUAL_DIR'].is_dir()
        assert site.extensions['portable_group'][0] == files['active'].decode()
        with sqlite3.connect(state/'research/web.sqlite3') as c:
            if not _:
                c.execute('insert into user values(7)')
            else:
                assert c.execute('select count(*) from user').fetchone()[0] == 1
