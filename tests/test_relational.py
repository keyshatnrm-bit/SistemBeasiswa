"""Uji skema final dengan fixture; tidak pernah menulis ke basis penelitian."""
import json
import hashlib
from pathlib import Path
import pytest
from sqlalchemy import inspect
from app import create_app
from app.store import db, spec, signature, add_records, matrix
from ml.engine import rank


def test_fresh_training_site_without_instance(tmp_path, monkeypatch):
    from app import relational_site
    monkeypatch.setattr(relational_site, '__file__', str(tmp_path / 'app' / 'relational_site.py'))
    monkeypatch.setenv('RELATIONAL_SNAPSHOT', 'latihan-v2')
    monkeypatch.delenv('RELATIONAL_DATABASE_URL', raising=False)
    app = relational_site.create_app()
    assert app.test_cli_runner().invoke(args=['init-db']).exit_code == 0
    assert (tmp_path / 'instance/latihan-v2/web.sqlite3').is_file()
    assert app.test_client().get('/prediksi').status_code == 200


def test_validation_overlay_is_explicit_and_bound_to_snapshot(tmp_path, monkeypatch):
    from app import relational_site
    monkeypatch.setattr(relational_site, '__file__', str(tmp_path / 'app' / 'relational_site.py'))
    monkeypatch.setenv('RELATIONAL_SNAPSHOT', 'salinan-arsip')
    directory = tmp_path / 'instance/salinan-arsip'; directory.mkdir(parents=True)
    (directory/'migration.json').write_text('{}'); (directory/'web.sqlite3').touch()
    original = directory/'summary.json'; original.write_bytes(b'{}')
    next_dir = directory.parent / 'validasi-berikut'; next_dir.mkdir()
    (next_dir/'summary.json').write_text('{}'); meta=next_dir/'provenance.json'
    monkeypatch.setenv('VALIDATION_SNAPSHOT', 'validasi-berikut')
    with pytest.raises(RuntimeError): relational_site.create_app()
    meta.write_text(json.dumps({'baseline_summary_sha256': hashlib.sha256(original.read_bytes()).hexdigest()}))
    assert relational_site.create_app().config['RESEARCH_SUMMARY'] == next_dir/'summary.json'
    monkeypatch.setenv('VALIDATION_SNAPSHOT', '../x')
    with pytest.raises(RuntimeError): relational_site.create_app()


def test_final_snapshot_alias_is_classified_by_resolved_path(tmp_path, monkeypatch):
    from app import relational_site
    monkeypatch.setattr(relational_site, '__file__', str(tmp_path/'app'/'relational_site.py'))
    monkeypatch.setenv('RELATIONAL_SNAPSHOT', './RESEARCH-v2')
    monkeypatch.delenv('VALIDATION_SNAPSHOT', raising=False)
    base = tmp_path/'instance/research-v2'; base.mkdir(parents=True)
    (base/'migration.json').write_text('{}'); (base/'web.sqlite3').touch()
    (base/'summary.json').write_text(json.dumps({'runs': {'kelompok': 'a'*32}, 'n_valid': 10}))
    (base/'models').mkdir(); (base/'models/active').write_text('a'*32)
    # Alias tetap final: tanpa overlay tervalidasi situs harus menolak.
    with pytest.raises(RuntimeError): relational_site.create_app()


def test_training_snapshot_alias_is_classified_by_resolved_path(tmp_path, monkeypatch):
    from app import relational_site
    monkeypatch.setattr(relational_site, '__file__', str(tmp_path/'app'/'relational_site.py'))
    monkeypatch.setenv('RELATIONAL_SNAPSHOT', './LATIHAN-v2')
    monkeypatch.delenv('VALIDATION_SNAPSHOT', raising=False)
    app = relational_site.create_app()
    assert (tmp_path/'instance/latihan-v2').is_dir()
    assert app.config['RESEARCH_SUMMARY'] is None


def test_final_default_uses_verified_overlay_only(tmp_path, monkeypatch):
    from app import relational_site
    monkeypatch.setattr(relational_site, '__file__', str(tmp_path/'app'/'relational_site.py'))
    for name in ('RELATIONAL_SNAPSHOT', 'VALIDATION_SNAPSHOT'):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path/'instance'; base = root/'research-v2'; base.mkdir(parents=True)
    (base/'migration.json').write_text('{}'); (base/'web.sqlite3').touch()
    group = 'a'*32; base_summary = base/'summary.json'
    base_summary.write_text(json.dumps({'runs': {'kelompok': group}, 'n_valid': 110}))
    modeldir = base/'models'; modeldir.mkdir(); (modeldir/'active').write_text(group)
    overlay = root/'validasi-berikut'; overlay.mkdir()
    (overlay/'provenance.json').write_text(json.dumps({'baseline_summary_sha256': hashlib.sha256(base_summary.read_bytes()).hexdigest()}))
    with pytest.raises(RuntimeError): relational_site.create_app()  # tidak diam-diam memakai 9 kasus
    metric = {'n': 10, 'labels': [0, 1], 'confusion_matrix': [[2, 1], [2, 5]]}
    v = dict(n_valid=10, n_matched=11, n_submitted=11, n_fit=70, n_pool=100, overlap=0, wp=metric, ml=metric)
    summary = overlay/'summary.json'; data = {'n_valid': 110, 'runs': {'kelompok': group, 'validasi': 'b'*32}, 'validation': v}
    summary.write_text(json.dumps(data)); site = relational_site.create_app()
    assert site.config['RESEARCH_SUMMARY'] == summary and Path(site.config['MODEL_DIR']) == modeldir
    v['overlap'] = 1; summary.write_text(json.dumps(data))
    with pytest.raises(RuntimeError): relational_site.create_app()


def test_final_validation_matrices_must_share_actual_support(tmp_path):
    from app.research_summary import validation_for
    summary = {
        'runs': {'kelompok': 'g', 'validasi': 'v'},
        'validation': {
            'n_valid': 3, 'n_matched': 3, 'n_submitted': 3,
            'n_pool': 7, 'n_fit': 5, 'overlap': 0,
            'wp': {'labels': [0, 1], 'n': 3, 'confusion_matrix': [[2, 0], [0, 1]]},
            'ml': {'labels': [0, 1], 'n': 3, 'confusion_matrix': [[1, 0], [1, 1]]},
        },
    }
    path = tmp_path/'summary.json'; path.write_text(json.dumps(summary))
    assert validation_for(path, 'g') is None


def _load_report_renderer():
    import importlib.util
    path = Path(__file__).resolve().parents[1]/'scripts/laporan/render.py'
    spec = importlib.util.spec_from_file_location('report_renderer_fixture', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _report_fixture(root):
    base = root/'instance/research-v2'; base.mkdir(parents=True)
    group = 'a'*32
    baseline = {'n_valid': 110, 'runs': {'kelompok': group}}
    baseline_bytes = json.dumps(baseline).encode()
    (base/'summary.json').write_bytes(baseline_bytes)
    (base/'models').mkdir(); (base/'models/active').write_text(group)
    overlay = root/'instance/validasi-berikut'; overlay.mkdir()
    metric = {'n': 10, 'labels': [0, 1], 'confusion_matrix': [[2, 1], [2, 5]]}
    summary = {'n_valid': 110, 'runs': {'kelompok': group, 'validasi': 'b'*32},
               'validation': {'n_valid': 10, 'n_matched': 11, 'n_submitted': 11,
                              'n_pool': 100, 'n_fit': 70, 'overlap': 0,
                              'wp': metric, 'ml': metric}}
    (overlay/'summary.json').write_text(json.dumps(summary))
    (overlay/'provenance.json').write_text(json.dumps({
        'baseline_summary_sha256': hashlib.sha256(baseline_bytes).hexdigest()}))
    return overlay/'summary.json', summary


def _read_renderer_summary(renderer, path, root):
    from argparse import Namespace
    return renderer.read_summary(Namespace(summary=path), root=root)


def test_report_from_md_does_not_read_or_authenticate_summary(tmp_path, monkeypatch):
    renderer = _load_report_renderer()
    markdown_path = tmp_path/'report.md'; markdown_path.write_text('# Static public draft')
    monkeypatch.setattr(renderer, 'MD', markdown_path)
    source = renderer.source_for_args(type('Args', (), {'from_md': True, 'summary': tmp_path/'missing.json'})())
    assert source == '# Static public draft'


def test_report_renderer_rejects_mismatched_final_fixture(tmp_path):
    renderer = _load_report_renderer()
    summary_path, _ = _report_fixture(tmp_path)
    base_summary = tmp_path/'instance/research-v2/summary.json'
    base_summary.write_bytes(base_summary.read_bytes()+b' ')
    with pytest.raises(ValueError):
        _read_renderer_summary(renderer, summary_path, tmp_path)


def test_report_renderer_rejects_inconsistent_validation_matrix_pair(tmp_path):
    renderer = _load_report_renderer()
    summary_path, summary = _report_fixture(tmp_path)
    summary['validation']['ml'] = dict(summary['validation']['ml'], confusion_matrix=[[1, 0], [1, 8]])
    summary_path.write_text(json.dumps(summary))
    with pytest.raises(ValueError, match='matriks validasi'):
        _read_renderer_summary(renderer, summary_path, tmp_path)


def test_report_renderer_accepts_verified_final_fixture(tmp_path):
    renderer = _load_report_renderer()
    summary_path, expected = _report_fixture(tmp_path)
    assert _read_renderer_summary(renderer, summary_path, tmp_path) == expected


def _report_metrics_fixture():
    valid = 110
    experiments = []
    for split, n_train, n_test, support in (
        ('70:30', 77, 33, [20, 13]), ('80:20', 88, 22, [13, 9])):
        for model in ('DecisionTreeClassifier', 'MLPClassifier'):
            cm = [[support[0], 0], [0, support[1]]]
            experiments.append({
                'model': model, 'split': split, 'n_train': n_train, 'n_test': n_test,
                'threshold': 0.5, 'accuracy': 1.0, 'confusion_matrix': cm,
                'macro': {'f1': 1.0},
                'per_class': {str(i): {'support': support[i], 'precision': 1.0,
                                       'recall': 1.0, 'f1': 1.0} for i in (0, 1)},
            })
    wp = {'confusion_matrix': [[2, 1], [2, 5]], 'percent': 70.0}
    ml = {'confusion_matrix': [[1, 0], [1, 8]], 'percent': 90.0}
    return {
        'n_raw': valid, 'n_valid': valid, 'n_excluded': 0, 'reasons': {},
        'labels': {'0': 55, '1': 55}, 'weights': [4, 3, 3, 5, 4],
        'experiments': experiments, 's_range': [0.0, 1.0], 'v_range': [0.0, 2.0],
        'sum_v': 10.0, 'threshold': 0.5,
        'selection': {'cv_mean': {'MLPClassifier': 0.8, 'DecisionTreeClassifier': 0.7}},
        'selected': {'model_name': 'MLPClassifier'},
        'validation': {'n_valid': 10, 'n_matched': 10, 'n_submitted': 10,
                       'n_pool': 100, 'n_fit': 70, 'overlap': 0,
                       'model': 'MLPClassifier', 'threshold': 0.5,
                       'wp': wp, 'ml': ml},
    }


def test_report_metrics_rejects_validation_matrices_with_different_actual_support():
    renderer = _load_report_renderer()
    with pytest.raises(ValueError, match='Support aktual'):
        renderer.metrics(_report_metrics_fixture())
    valid_case = _report_metrics_fixture()
    valid_case['validation']['ml']['confusion_matrix'] = [[1, 2], [4, 3]]
    valid_case['validation']['ml']['percent'] = 40.0
    assert renderer.metrics(valid_case)['validasi']


def test_v2_roundtrip_and_history(tmp_path):
    from app.relational import initialize, Run, ScaleRule, Result, Cell
    from app.store import Criterion
    site = create_app({'SCHEMA_RELATIONAL':True, 'SQLALCHEMY_DATABASE_URI':'sqlite:///:memory:', 'MODEL_DIR':str(tmp_path)})
    with site.app_context():
        initialize(); initialize()
        names = inspect(db.engine).get_table_names()
        assert 'scale' not in names and 'wp_run' not in names
        assert all('JSON' not in str(c['type']).upper() for t in names for c in inspect(db.engine).get_columns(t))
        assert ScaleRule.query.count() == 26
        ordered = spec(); raw=dict(C1='3.5',C2='100',C3='2',C4='Tidak ada',C5='Anggota aktif')
        add_records([('QA001',raw),('QA002',raw)]); codes, x=matrix(); rows=rank(codes,x,ordered)
        payload={'specs':ordered,'rows':rows,'matrix':dict(zip(codes,x)),'basis':'median_model_latih','threshold':None,'model_run':None}
        r=Run.freeze(signature(ordered),payload); db.session.add(r); db.session.commit(); rid=r.id
        assert Result.query.count()==2 and Cell.query.count()==10
        Criterion.query.filter_by(code='C1').one().weight=7; db.session.commit(); db.session.remove()
        old=db.session.get(Run,rid); assert old is not None and old.payload==payload and signature()!=old.signature
        with pytest.raises(ValueError): Run.freeze(signature(ordered),dict(payload,matrix={'QA001':x[0]}))


def test_snapshot_migration_preserves_source_and_refuses_repeat(tmp_path):
    from database.migrasi_relasi import migrate
    from app.store import WPRun
    source=tmp_path/'old'; source.mkdir(); path=source/'web.sqlite3'
    site=create_app({'SQLALCHEMY_DATABASE_URI':'sqlite:///'+path.as_posix()})
    with site.app_context():
        from app.store import seed_parameters
        db.create_all(); seed_parameters(); cols=spec(); sig=signature(cols)
        raw=dict(C1='3.7',C2='10000',C3='3',C4='Tidak ada',C5='Anggota aktif'); add_records([('QA001',raw)])
        ids,x=matrix(); p={'rows':rank(ids,x,cols), 'specs':cols,'matrix':dict(zip(ids,x)),'basis':'median_model_latih','threshold':None,'model_run':None}
        db.session.add(WPRun(signature=sig,payload=p)); db.session.commit(); db.session.remove(); db.engine.dispose()
    before=hashlib.sha256(path.read_bytes()).digest(); target=tmp_path/'new'
    audit=migrate(source,target); assert audit['students']==1 and audit['cells']==5 and audit['runs']==1
    assert hashlib.sha256(path.read_bytes()).digest()==before and (target/'backup-v1.sqlite3').is_file()
    with pytest.raises(FileExistsError): migrate(source,target)
    assert audit['config_signature']==sig
