"""Integration checks using only an ephemeral database and technical fixtures."""
import re
import secrets

import pytest
from werkzeug.security import generate_password_hash


def test_factory_available():
    import app
    assert callable(getattr(app, 'create_app', None))


@pytest.fixture
def site(tmp_path):
    from app import create_app
    from app.store import db, seed_parameters, User
    app = create_app({'TESTING': True, 'SECRET_KEY': secrets.token_hex(),
                      'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:', 'MODEL_DIR': str(tmp_path)})
    password = secrets.token_urlsafe(15)
    with app.app_context():
        db.create_all(); seed_parameters()
        db.session.add_all([User(username=r,password_hash=generate_password_hash(password),role=r)
                            for r in ('admin','penilai','pimpinan')]); db.session.commit()
    return app, password


def token(client, path):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html)[1]


def signin(c, role, password):
    return c.post('/login',data={'username':role,'password':password,'csrf_token':token(c,'/login')})


def test_evaluation_is_aggregate_role_protected(site):
    app, password = site
    for role, expected in [('admin',200),('pimpinan',200),('penilai',403)]:
        c=app.test_client(); assert signin(c,role,password).status_code==302
        page=c.get('/evaluasi'); assert page.status_code==expected
        if expected==200: assert 'Belum dilatih' in page.text
    assert app.test_client().get('/evaluasi').status_code==302


def test_external_validation_summary_is_bound_to_group_run(tmp_path):
    from app.research_summary import validation_for
    import json
    p = tmp_path / 'summary.json'
    cm = {'confusion_matrix': [[1, 1], [0, 1]], 'n': 3, 'labels': [0, 1]}
    sample = dict(runs={'kelompok':'g','validasi':'v'}, validation=dict(n_submitted=4,n_matched=4,n_valid=3,n_pool=7,n_fit=5,overlap=0,wp=cm,ml=cm,individuals=['NOT_FOR_DISPLAY']))
    p.write_text(json.dumps(sample), encoding='utf-8')
    assert validation_for(p, 'other') is None
    v=validation_for(p, 'g'); assert v is not None
    assert v['n']==3 and v['wp']==v['ml']==2 and 'NOT_FOR_DISPLAY' not in str(v)
    assert v['wp_matrix'] == v['ml_matrix'] == [[1,1],[0,1]]
    sample['validation']['overlap']=1; p.write_text(json.dumps(sample),encoding='utf-8')
    assert validation_for(p,'g') is None


def test_public_empty_and_csrf(site):
    c=site[0].test_client()
    assert c.get('/').status_code==200
    assert c.get('/dashboard').status_code==302
    assert c.post('/login',data={'username':'admin'}).status_code==400
    assert 'belum' in c.get('/prediksi').get_data(as_text=True).lower()


def test_auth_scopes_and_empty_wp(site):
    c=site[0].test_client(); password=site[1]
    assert signin(c,'pimpinan','incorrect-fixture').status_code==401
    assert signin(c,'pimpinan',password).status_code==302
    assert c.get('/dashboard').status_code==200
    assert c.post('/wp',data={'csrf_token':token(c,'/dashboard')}).status_code==403
    assert c.post('/logout',data={'csrf_token':token(c,'/dashboard')}).status_code==302
    assert c.get('/wp').status_code==302
    assert signin(c,'penilai',password).status_code==302
    assert c.post('/wp',data={'csrf_token':token(c,'/wp')}).status_code==422


def test_archive_view_supports_older_nonstandard_payload(site):
    from app.store import WPRun, db
    app, password = site
    with app.app_context():
        db.session.add(WPRun(signature='x' * 64, payload={'lama': True}))
        db.session.commit()
    c = app.test_client()
    assert signin(c, 'pimpinan', password).status_code == 302
    for url in ('/wp', '/dashboard'):
        page = c.get(url)
        assert page.status_code == 200 and 'tidak memuat hasil' in page.text
    assert c.get('/wp/1/laporan.csv').status_code == 409


def test_weight_shares_display_match_engine_with_large_weights(site):
    from app.store import Criterion, WPRun, db, spec
    app, password = site
    with app.app_context():
        for criterion in Criterion.query.all():
            criterion.weight = 1e308
        db.session.flush()
        db.session.add(WPRun(signature='x' * 64, payload={'specs': spec(), 'rows': [], 'threshold': None}))
        db.session.commit()
    client = app.test_client()
    assert signin(client, 'penilai', password).status_code == 302
    page = client.get('/wp')
    assert page.status_code == 200 and '>0.200000<' in page.text and '>-0.200000<' in page.text


def test_cli_refuses_small_dataset(site):
    result=site[0].test_cli_runner().invoke(args=['train','--seed','88'])
    assert result.exit_code!=0 and '60' in result.output


def test_role_dashboards_and_frozen_report(site):
    import csv
    from io import StringIO
    from app.store import Criterion, WPRun, add_records, db

    app, password = site
    with app.app_context():
        raw = dict(C1='3.25', C2='0', C3='2', C4='Tidak ada', C5='Anggota aktif')
        add_records([('A001', raw), ('A002', dict(raw, C1='4'))]); db.session.commit()
    assessor, admin, leader = (app.test_client() for _ in range(3))
    for client, role in [(assessor, 'penilai'), (admin, 'admin'), (leader, 'pimpinan')]:
        assert signin(client, role, password).status_code == 302
    run = assessor.post('/wp', data={'csrf_token': token(assessor, '/wp')})
    assert run.status_code == 302
    assert 'A002' in assessor.get(run.location).text
    with app.app_context():
        archive = WPRun.query.one()
        path = f'/wp/{archive.id}/laporan.csv'
        rows = archive.payload['rows']
        assert [r['rank'] for r in rows] == [1, 2]
        assert [r['code'] for r in rows] == ['A002', 'A001']
        assert all(r['label'] is None for r in rows) and archive.payload['threshold'] is None
        assert sum(r['v'] for r in rows) == pytest.approx(1)
        cid = Criterion.query.filter_by(code='C1').one().id
    assert 'Alternatif valid: 2' in leader.get('/dashboard').text
    assert 'Belum berlabel: 2' in leader.get('/dashboard').text
    page = leader.get(run.location).text
    assert 'Eksponen bertanda' in page and 'Matriks skor' in page
    response = assessor.post('/wp', data={'basis':'median_seluruh_alternatif','csrf_token':token(assessor,'/wp')})
    with app.app_context():
        d = WPRun.query.order_by(WPRun.id.desc()).first()
        assert d is not None
        assert d.payload['basis']=='median_seluruh_alternatif' and d.payload['matrix']['A001']==[3,1,2,1,3]
        assert sorted(r['label'] for r in d.payload['rows'])==[0,1]
    assert response.status_code==302
    report = leader.get(path)
    assert report.status_code == 200 and report.cache_control.no_store
    reader = csv.DictReader(StringIO(report.text)); csv_rows = list(reader)
    assert set(reader.fieldnames) == {'run', 'alternatif', 'S', 'V', 'peringkat', 'label_wp', 'ambang_S'}
    assert [(r['alternatif'], float(r['S']), float(r['V']), r['label_wp']) for r in csv_rows] == [
        (r['code'], r['s'], r['v'], '') for r in rows]
    assert assessor.get(path).status_code == admin.get(path).status_code == 403
    assert admin.get('/wp').status_code == 403
    assert 'A002' not in admin.get('/dashboard').text
    assert 'A002' in leader.get('/dashboard').text
    edit = f'/manage/criteria/{cid}/edit'
    assert admin.post(edit, data=dict(code='C1', name='IPK', weight='9', kind='benefit',
                                      csrf_token=token(admin, edit))).status_code == 302
    assert 'parameter historis' in leader.get(run.location).text
    assert leader.get(path).data == report.data
    assert assessor.post('/wp', data={'csrf_token': token(assessor, '/wp')}).status_code == 302
    with app.app_context():
        assert WPRun.query.count() == 3
        assert WPRun.query.order_by(WPRun.id.desc()).first().payload['rows'] != rows


def test_consent_import_to_minimal_score_exports(site):
    import csv
    from io import BytesIO, StringIO
    from openpyxl import Workbook, load_workbook
    from app.store import Assessment, Student, signature

    app, password = site
    assessor, leader = app.test_client(), app.test_client()
    assert signin(assessor, 'penilai', password).status_code == 302
    assert signin(leader, 'pimpinan', password).status_code == 302
    head = ['consent', 'id_alternatif', 'C5', 'C4', 'C3', 'C2', 'C1']
    row = ['ya', 'A001', 'Anggota aktif', 'Tidak ada', 1, 0, 4]

    def upload(blob, name):
        return assessor.post('/import', data={'file': (BytesIO(blob), name), 'csrf_token': token(assessor, '/import')})

    def csv_bytes(rows):
        out = StringIO(newline=''); csv.writer(out).writerows(rows)
        return out.getvalue().encode('utf-8-sig')

    assert upload(csv_bytes([head, row, ['tidak', 'A002', *row[2:]]]), 'uji.csv').status_code == 422
    with app.app_context():
        assert not Student.query.count() and not Assessment.query.count()
    assert upload(csv_bytes([head, row]), 'uji.csv').status_code == 302
    buf = BytesIO(); book = Workbook(); sheet = book.active
    sheet.append(head); sheet.append(['ya', 'A002', *row[2:]])
    book.save(buf); book.close()
    assert upload(buf.getvalue(), 'uji.xlsx').status_code == 302
    assert leader.get('/import').status_code == 403
    with app.app_context():
        assert Student.query.count() == 2 and Assessment.query.count() == 10
        parameter_sig = signature()
    for ext in ('csv', 'xlsx'):
        path = '/import/skor.' + ext
        report = assessor.get(path)
        assert report.status_code == 200 and report.cache_control.no_store
        assert report.headers['X-Parameter-Signature'] == parameter_sig
        if ext == 'xlsx':
            book = load_workbook(BytesIO(report.data), read_only=True)
            try:
                exported = [list(map(str, r)) for r in book.active.values]
            finally:
                book.close()
        else:
            exported = list(csv.reader(StringIO(report.data.decode('utf-8-sig'))))
        assert exported == [['id_alternatif','C1','C2','C3','C4','C5'], ['A001','5','1','1','1','3'], ['A002','5','1','1','1','3']]
        assert leader.get(path).status_code == 403


def test_frozen_training_threshold_and_public_model_version(site):
    import random
    from app.modelio import active_bundle, publish
    from app.store import Criterion, Prediction, WPRun, add_records, db, matrix, spec
    from ml.engine import train

    app, password = site
    rand = random.Random(32)
    columns = (['2.8','3.1','3.4','3.6','4'], ['0','2000000','4000000','6000000'],
               ['1','2','3','4','5'], ['Tidak ada','Tingkat Nasional','Tingkat Internasional'],
               ['Tidak mengikuti organisasi', 'Anggota pasif', 'Anggota aktif'])
    with app.app_context():
        criteria = spec()
        codes = [c['code'] for c in criteria]
        records = [(f'A{i:03d}', dict(zip(codes, [rand.choice(col) for col in columns]))) for i in range(64)]
        add_records(records); db.session.commit()
        bundle, report = train(*matrix(), criteria, seed=88)
        model_id = publish(bundle, report, 'kelompok')
        assert active_bundle()['run_id'] == model_id
        frozen = bundle['threshold']
    client, assessor = app.test_client(), app.test_client()
    assert signin(assessor, 'penilai', password).status_code == 302
    page = client.get('/prediksi')
    assert 'bukan keputusan resmi' in page.text and '<select' in page.text and 'Tingkat Nasional' in page.text
    inputs = dict(records[0][1], model_run=model_id, csrf_token=token(client, '/prediksi'))
    response = client.post('/prediksi', data=inputs)
    assert response.status_code == 200 and 'HASIL MODEL' in response.text
    assert assessor.post('/wp', data={'csrf_token': token(assessor, '/wp')}).status_code == 302
    with app.app_context():
        archive = WPRun.query.one()
        assert archive.payload['model_run'] == model_id and archive.payload['threshold'] == frozen
        assert {row['label'] for row in archive.payload['rows']} == {0, 1}
        assert all(row['label'] == int(row['s'] >= frozen) for row in archive.payload['rows'])
        assert Prediction.query.count() == 1
        replacement = publish(bundle, report, 'kelompok')
        assert replacement != model_id
    response = client.post('/prediksi', data=inputs)
    assert response.status_code == 409 and 'HASIL MODEL' not in response.text
    with app.app_context():
        c = Criterion.query.filter_by(code='C2').one(); c.weight = 2; db.session.commit()
        assert active_bundle() is None
    assert 'disabled' in client.get('/prediksi').text
    response = client.post('/prediksi', data=dict(inputs, model_run=replacement))
    assert response.status_code == 409 and 'HASIL MODEL' not in response.text
    assert assessor.post('/wp', data={'csrf_token': token(assessor, '/wp')}).status_code == 302
    with app.app_context():
        old, new = WPRun.query.order_by(WPRun.id).all()
        assert old.payload['model_run'] == model_id and old.payload['threshold'] == frozen
        assert new.payload['model_run'] is None and new.payload['threshold'] is None
        assert all(r['label'] is None for r in new.payload['rows'])
        assert Prediction.query.count() == 1
