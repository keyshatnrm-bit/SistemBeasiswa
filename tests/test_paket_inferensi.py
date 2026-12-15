"""Verifikasi paket inferensi tanpa sidik per anggota kohor (fixture)."""
import hashlib
import io
import json

import joblib
import pytest


def test_paket_tanpa_manifest_atau_baris(tmp_path, monkeypatch):
    from scripts import portabilitas as p, portabilitas_riset as r
    assert hasattr(r, 'prepare_minimal'), 'jalur pertukaran model tanpa metadata anggota kohor belum tersedia'
    monkeypatch.setattr(p, 'INSTANCE', tmp_path / 'work')
    p.install('demo')
    src = p.directory('demo'); run = (src/'models/active').read_text(); run_dir = src/'models'/run
    raw = joblib.load(run_dir/'model.joblib'); raw['cohort_code_hashes'] = ['PRIVAT']; raw['source_sha256'] = 'PRIVAT'
    joblib.dump(raw, run_dir/'model.joblib')
    metrics = json.loads((run_dir/'metrics.json').read_bytes()); metrics['notes'] = 'PRIVAT'
    (run_dir/'metrics.json').write_text(json.dumps(metrics))
    cm = dict(n=2, labels=[0,1], confusion_matrix=[[1,0],[0,1]])
    (src/'summary.json').write_text(json.dumps(dict(n_valid=64, runs=dict(kelompok=run,validasi='a'*32),
        validation=dict(n_valid=2,n_matched=2,n_submitted=2,n_pool=62,n_fit=43,overlap=0,wp=cm,ml=cm), note='PRIVAT')))
    digest = lambda b: hashlib.sha256(b).hexdigest()
    paths = dict(active='models/active', model=f'models/{run}/model.joblib', metrics=f'models/{run}/metrics.json',summary='summary.json')
    monkeypatch.setattr(r, 'PINS', {k:digest((src/v).read_bytes()) for k,v in paths.items()})
    expected = r.inference_files(src); monkeypatch.setattr(r, 'MINIMAL_PINS', {k:digest(expected[type(src)(v)]) for k,v in paths.items()})
    dest=tmp_path/'transfer'
    with pytest.raises(ValueError): r.prepare_minimal(src, dest, authorized=False)
    assert not dest.exists()
    with pytest.raises(ValueError,match='npm run dev'): r.prepare_minimal(src,dest,authorized=True)
    assert not dest.exists()
    for item,blob in expected.items():  # owner-side SYNTHETIC projection, never a self-granted install
        f=dest/item; f.parent.mkdir(parents=True,exist_ok=True); f.write_bytes(blob)
    assert r.inputs(dest)[0]==run
    assert {x.relative_to(dest).as_posix() for x in dest.rglob('*') if x.is_file()} == set(paths.values())
    for name in paths.values(): assert b'PRIVAT' not in (dest/name).read_bytes()
    clean = joblib.load(io.BytesIO((dest/paths['model']).read_bytes()))
    assert 'cohort_code_hashes' not in clean and 'source_sha256' not in clean
    assert [int(x) for x in clean['model'].predict([[1]*5,[5]*5])] == list(raw['model'].predict([[1]*5,[5]*5]))
    assert 'train_id_digest' not in (dest/paths['metrics']).read_text() and 'test_id_digest' not in (dest/paths['metrics']).read_text()
    with pytest.raises(ValueError, match='npm run dev'): p.restore(dest,authorized=True)
    assert not p.directory('riset').exists()
    (dest/paths['model']).write_bytes(b'changed')
    with pytest.raises(ValueError): r.inputs(dest)
