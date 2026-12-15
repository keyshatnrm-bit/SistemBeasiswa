"""Kontrak impor & unduh; hanya fixture teknis, tanpa data survei atau DB terkonfigurasi."""
import csv
import io

from flask import Flask, session
import pytest
from openpyxl import Workbook, load_workbook

from app import intake
from app.security import bind_login, secure
from app.store import Assessment, Criterion, Scale, Student, User, db, matrix, seed_parameters, spec


HEADERS = ['id_alternatif', 'consent', 'C1', 'C2', 'C3', 'C4', 'C5']
ROW = ['A001', 'ya', '3.25', '1000000', '1', 'Tingkat Universitas', 'Anggota aktif']


def csv_data(rows):
    out = io.StringIO(newline='')
    csv.writer(out).writerows(rows)
    return out.getvalue().encode('utf-8')


def workbook(rows, extra_sheet=False):
    out = io.BytesIO()
    book = Workbook()
    for row in rows:
        book.active.append(row)
    if extra_sheet:
        book.create_sheet('lain')
    book.save(out)
    book.close()
    return out.getvalue()


@pytest.fixture
def site():
    # Uji blueprint aktual dengan ekstensi DB & pengaman aktual, terpisah dari modul ML.
    app = Flask('app')
    app.config.update(TESTING=True, SECRET_KEY='khusus-uji', SQLALCHEMY_DATABASE_URI='sqlite:///:memory:')
    # Template induk memakai url_for endpoint navigasi; tidak memerlukan model ML.
    for endpoint in ['login', 'index', 'prediction', 'dashboard', 'wp', 'logout']:
        app.add_url_rule('/' + endpoint, 'web.' + endpoint, lambda: '')
    db.init_app(app)
    secure(app)
    app.register_blueprint(intake.bp)
    with app.app_context():
        db.create_all()
        seed_parameters()
        db.session.add_all(User(role=r, username=r, password_hash='!') for r in ('penilai', 'admin', 'pimpinan'))
        db.session.commit()
    return app


def client_as(site, role):
    c = site.test_client()
    with site.test_request_context():
        bind_login(User.query.filter_by(role=role).one())
        login = dict(session)
    with c.session_transaction() as s:
        s.update(login, _csrf='uji')
    return c


def upload(client, rows, filename='uji.csv'):
    payload = workbook(rows) if filename.endswith('.xlsx') else csv_data(rows)
    return client.post('/import', data={'file': (io.BytesIO(payload), filename), 'csrf_token': 'uji'})


@pytest.mark.parametrize(('col', 'invalid'), [(1, 'tidak'), (1, ''), (1, 'ya/tidak'), (1, True),
    (0, 'ID-PRIVAT'), (2, 4.001), (2, 'NaN'), (2, '1_0'), (3, -1), (3, '1.000.000'),
    (4, 0), (4, 1.2), (5, 'KATEGORI-PRIVAT'), (6, '=1+1')])
def test_xlsx_refuses_bad_last_row_without_echo(site, col, invalid):
    bad = ['A002', *ROW[1:]]
    bad[col] = invalid
    source = workbook([HEADERS, ROW, bad])
    with site.app_context(), pytest.raises(ValueError, match='Baris 3') as err:
        intake.stage_upload('NAMA-PRIVAT.xlsx', source, spec())
    assert 'PRIVAT' not in str(err.value) and '=1+1' not in str(err.value)


@pytest.mark.parametrize('head', [HEADERS[:-1], HEADERS[1:], [*HEADERS, 'HEADER-PRIVAT'],
                                  [*HEADERS, ' consent '], [h for h in HEADERS if h != 'consent']])
def test_header_is_an_allow_list(site, head):
    with site.app_context(), pytest.raises(ValueError, match='Header') as err:
        intake.stage_upload('f.csv', csv_data([head, ROW]), spec())
    assert 'PRIVAT' not in str(err.value)


@pytest.mark.parametrize(('name', 'content'), [('f.xls', b'x'), ('f.xlsx', b'tidak-valid'),
    ('f.csv', b'\xff'), ('f.xlsx', workbook([HEADERS, ROW], extra_sheet=True)),
    ('f.csv', csv_data([HEADERS])), ('f.csv', csv_data([HEADERS, ROW[:-1]])),
    ('f.csv', csv_data([HEADERS, ROW, ROW]))])
def test_invalid_files(site, name, content):
    with site.app_context(), pytest.raises(ValueError):
        intake.stage_upload(name, content, spec())


def test_non_personal_prefixes_are_supported(site):
    with site.app_context():
        assert intake.stage_upload('f.csv', csv_data([HEADERS, ['QA000', *ROW[1:]]]), spec())[0][1] == 'QA000'


def test_seed_categories_and_dynamic_exact_match(site):
    from app.store import convert
    with site.app_context():
        *_, c4, c5 = spec()
        assert [convert(c4, s) for s in ('Tidak ada', 'Tingkat Jurusan/Fakultas', 'Tingkat Universitas',
            'Tingkat Regional/Provinsi', 'Tingkat Nasional', 'Tingkat Internasional')] == [1, 2, 2, 3, 4, 5]
        assert [convert(c5, s) for s in ('Tidak mengikuti organisasi', 'Anggota pasif', 'Anggota aktif',
            'Pengurus / Koordinator Divisi', 'Pengurus Inti (Ketua / Wakil / Sekretaris / Bendahara)')] == [1, 2, 3, 4, 5]
    for rules in [[], [{'type': 'category', 'value': 'Ada', 'score': 2}]*2]:
        with pytest.raises(ValueError, match='Baris 2, BARU'):
            intake.stage_upload('f.csv', b'consent;id_alternatif;BARU\nya;A001;Ada', [{'code': 'BARU', 'scales': rules}])


def test_import_rollback_existing_and_denied_consent(site):
    c = client_as(site, 'penilai')
    assert upload(c, [HEADERS, ROW]).status_code == 302
    for bad in [ROW, ['A003', 'tidak', *ROW[2:]], ['A003', *ROW[1:5], 'KATEGORI-PRIVAT', ROW[-1]]]:
        res = upload(c, [HEADERS, ['A002', *ROW[1:]], bad], 'NAMA-PRIVAT.csv')
        assert res.status_code == 422
        assert all(term not in res.get_data(as_text=True) for term in ('PRIVAT', 'A002', 'A003', 'A001'))
    with site.app_context():
        assert matrix() == (['A001'], [[3, 1, 1, 2, 3]])
        assert Assessment.query.count() == 5


def test_retrieve_exports_after_dynamic_import(site, tmp_path):
    with site.app_context():
        site_criterion = Criterion(code='Z', name='Kriteria uji', weight=2, kind='benefit',
            scales=[Scale(score=4, rule={'type': 'category', 'value': 'kategori uji'})])
        db.session.add(site_criterion)
        db.session.commit()
    c = client_as(site, 'penilai')
    head = HEADERS + ['Z']
    src = workbook([head, [*ROW, 'kategori uji'], ['A002', *ROW[1:], 'kategori uji']])
    path = tmp_path / 'asal.xlsx'
    path.write_bytes(src)
    with path.open('rb') as f:
        assert c.post('/import', data={'file': (f, 'salinan.XLSX'), 'csrf_token': 'uji'}).status_code == 302
    assert path.read_bytes() == src
    with site.app_context():
        assert matrix() == (['A001', 'A002'], [[3, 1, 1, 2, 3, 4]] * 2)
        site_criterion = Criterion.query.filter_by(code='Z').one()
        site_criterion.scales[0].score = 5
        db.session.commit()
    expected = [['id_alternatif', *head[2:]], *[[code, '3', '1', '1', '2', '3', '5'] for code in ('A001', 'A002')]]
    res = c.get('/import/skor.csv')
    assert res.status_code == 200 and 'attachment' in res.headers['Content-Disposition']
    assert list(csv.reader(io.StringIO(res.data.decode('utf-8-sig')))) == expected
    book = load_workbook(io.BytesIO(c.get('/import/skor.xlsx').data), read_only=True)
    try:
        assert [[str(v) for v in row] for row in book.active.values] == expected
    finally:
        book.close()


def test_multiple_files_are_not_partially_processed(site):
    c = client_as(site, 'penilai')
    files = [(io.BytesIO(csv_data([HEADERS, ROW])), 'satu.csv'),
             (io.BytesIO(csv_data([HEADERS, ['A002', 'tidak', *ROW[2:]]])), 'dua.csv')]
    res = c.post('/import', data={'csrf_token': 'uji', 'file': files})
    assert res.status_code == 422
    with site.app_context():
        assert Student.query.count() == 0


def test_access_csrf_and_upload_form(site):
    for path in ('/import', '/import/skor.csv', '/import/skor.xlsx'):
        assert site.test_client().get(path).status_code == 302
        for role in ('admin', 'pimpinan'):
            assert client_as(site, role).get(path).status_code == 403
    c = client_as(site, 'penilai')
    form = c.get('/import')
    assert form.status_code == 200 and b'name="csrf_token"' in form.data and b'name="file"' in form.data
    assert c.post('/import').status_code == 400
    assert c.post('/import', data={'csrf_token': 'uji'}).status_code == 422
    with site.app_context():
        assert not Student.query.count()
