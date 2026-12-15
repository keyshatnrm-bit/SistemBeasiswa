"""Uji teknis dengan basis data sementara. Bukan bukti UAT mahasiswa."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import random
import secrets

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.security import _auth_stamp
from app.store import User, add_records, db, spec


@pytest.fixture
def site(tmp_path):
    from app.individual import bp
    site = create_app(dict(TESTING=True, SCHEMA_RELATIONAL=True, SECRET_KEY=secrets.token_hex(32),
                           SQLALCHEMY_DATABASE_URI='sqlite:///' + (tmp_path/'fixture.db').as_posix(),
                           MODEL_DIR=str(tmp_path/'group-models'), LOCAL_ACCOUNT_MODE=True, INDIVIDUAL_ENABLED=True,
                           INDIVIDUAL_DIR=tmp_path/'individual'))
    if bp.name not in site.blueprints:
        site.register_blueprint(bp)
    with site.app_context():
        from app.relational import initialize
        initialize()
        columns = spec()
        choices = [('2.8', '3.3', '3.65', '3.8'), ('700000', '1600000', '2800000', '6000000'),
                   ('1', '2', '4', '5'), tuple(r['value'] for r in columns[3]['scales']),
                   tuple(r['value'] for r in columns[4]['scales'])]
        rng = random.Random(113)
        add_records([(f'PrivateSource{i:03d}', {c['code']: rng.choice(v) for c, v in zip(columns, choices)})
                     for i in range(64)])
        for role in ('pimpinan', 'admin', 'penilai'):
            account = User()
            account.username, account.role = 'fixture_'+role, role
            account.password_hash = generate_password_hash(secrets.token_urlsafe())
            db.session.add(account)
        db.session.commit()
    yield site
    with site.app_context():
        db.session.remove()
        db.engine.dispose()


def client_for(site, role):
    client = site.test_client()
    csrf = secrets.token_urlsafe()
    with site.app_context(), client.session_transaction() as session:
        account = User.query.filter_by(username='fixture_'+role).one()
        session.update(uid=account.id, auth=_auth_stamp(account), _csrf=csrf)
    return client, csrf


def submit(client, csrf, digits='0088'):
    return client.post('/individual', data={'digits': digits, 'csrf_token': csrf})


def run_once(client, csrf, digits='0088'):
    r = submit(client, csrf, digits)
    assert r.status_code == 303
    return r.location


def test_gates_no_disk(site):
    assert site.test_client().get('/individual').status_code == 302
    denied, token = client_for(site, 'pimpinan')
    assert denied.get('/individual').status_code == 403 and submit(denied, token).status_code == 403
    admin, token = client_for(site, 'admin')
    assert admin.post('/individual', data={'digits':'0088'}).status_code == 400
    for value in ('088', '００８８', '0088\n'):
        assert submit(admin, token, value).status_code == 400
    for setting in (False, 'True', 1, None):
        site.config['INDIVIDUAL_ENABLED'] = setting
        assert admin.get('/individual').status_code == 403
        assert submit(admin, token).status_code == 403
    del site.config['INDIVIDUAL_ENABLED']
    assert admin.get('/individual').status_code == 403
    assert not site.config['INDIVIDUAL_DIR'].exists()


def test_full_run_owner_and_exports(site):
    from app.store import run_model, signature
    admin, token = client_for(site, 'admin')
    assessor, _ = client_for(site, 'penilai')
    with site.app_context():
        original = signature()
    location = run_once(admin, token)
    page = admin.get(location)
    assert page.status_code == 200
    for text in ('0088', 'DecisionTreeClassifier', 'MLPClassifier', 'F1 berbobot', 'Median S latih'):
        assert text in page.get_data(as_text=True)
    assert location in admin.get('/individual').get_data(as_text=True)
    assert location not in assessor.get('/individual').get_data(as_text=True)
    worksheet = admin.get(location + '/lembar')
    aggregate = admin.get(location + '/agregat')
    assert worksheet.status_code == aggregate.status_code == 200
    for r in (worksheet, aggregate):
        assert 'attachment;' in r.headers['Content-Disposition']
        assert r.cache_control.no_store
        assert b'PrivateSource' not in r.data
        assert str(site.config['INDIVIDUAL_DIR']) not in r.get_data(as_text=True)
    assert worksheet.mimetype == 'text/html' and b'Kasus 3' in worksheet.data
    assert b'0088' in worksheet.data and b'S = ' in worksheet.data and b'V = ' in worksheet.data
    assert aggregate.is_json
    a = aggregate.get_json()
    assert set(a) == {'status', 'split', 'n_valid', 'n_excluded', 'models', 'threshold', 'n_train', 'n_test'}
    assert a['n_valid'] == 64
    for metrics in a['models'].values():
        assert set(metrics) == {'accuracy', 'confusion_matrix', 'per_class', 'macro', 'weighted_f1'}
    for path in ('', '/lembar', '/agregat'):
        assert assessor.get(location+path).status_code == 404
        site.config['INDIVIDUAL_ENABLED'] = False
        assert admin.get(location+path).status_code == 403
        site.config['INDIVIDUAL_ENABLED'] = True
    assert admin.get('/individual/not-a-uuid/lembar').status_code == 404
    assert not Path(site.config['MODEL_DIR']).exists()
    with site.app_context():
        assert signature() == original and run_model().query.count() == 0


def test_recycled_account_never_inherits_private_run(site):
    old, token = client_for(site, 'penilai')
    location = run_once(old, token)
    with site.app_context():
        account = User.query.filter_by(role='penilai').one()
        ident, name = account.id, account.username
    admin, csrf = client_for(site, 'admin')
    assert admin.post(f'/manage/users/{ident}/delete', data={'csrf_token': csrf}).status_code == 302
    with site.app_context():
        account = User()
        account.username, account.role = name, 'penilai'
        account.password_hash = generate_password_hash(secrets.token_urlsafe())
        db.session.add(account); db.session.commit()
        assert account.id == ident
    fresh, _ = client_for(site, 'penilai')
    assert location not in fresh.get('/individual').get_data(as_text=True)
    for path in ('', '/lembar', '/agregat'):
        assert fresh.get(location + path).status_code == 404


def test_parallel_runs_are_complete_after_reopen(site):
    def submit_one(digits):
        client, token = client_for(site, 'penilai')
        return run_once(client, token, digits)
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(submit_one, ['0088', '9123'])
    assert first != second
    # Factory baru, DB dan direktori sama, tetapi kunci sesi berbeda.
    from app.individual import bp
    fresh = create_app(dict(site.config, SECRET_KEY=secrets.token_hex(32)))
    if bp.name not in fresh.blueprints:
        fresh.register_blueprint(bp)
    try:
        reader, _ = client_for(fresh, 'penilai')
        history = reader.get('/individual').get_data(as_text=True)
        for loc, digits, n in [(first, '0088', 20), (second, '9123', 13)]:
            assert loc in history
            assert digits in reader.get(loc+'/lembar').get_data(as_text=True)
            assert reader.get(loc+'/agregat').get_json()['n_test'] == n
    finally:
        with fresh.app_context():
            db.session.remove(); db.engine.dispose()


def test_delete_account_purges_only_that_owners_archive_even_when_opt_out(site):
    from app.individual import Archive
    from app.store import _Seed

    owner, _ = client_for(site, 'penilai')
    run_once(owner, _)
    with site.app_context():
        account = User.query.filter_by(username='fixture_penilai').one()
        user_id = account.id
        marker = db.session.scalar(db.select(_Seed.key).where(
            _Seed.key.startswith(f'individual-owner:{user_id}:')))
        owner_token = marker.rsplit(':', 1)[-1]
        archive = Archive(site.config['INDIVIDUAL_DIR'])
        assert len(archive.history(owner_token)) == 1
        private_id = archive.save(owner_token, {'private': 'PURGE-THIS-OWNER-ONLY-9f7f6'}, {'status': 'ok'})
        other_token = secrets.token_hex(16)
        other_id = archive.save(other_token, {'marker': 'keep'}, {'status': 'ok'})
        archive_path = archive.path
        assert b'PURGE-THIS-OWNER-ONLY-9f7f6' in archive_path.read_bytes()

    # Cleanup remains required after an administrator disables the feature.
    site.config['INDIVIDUAL_ENABLED'] = False
    admin, csrf = client_for(site, 'admin')
    assert admin.post(f'/manage/users/{user_id}/delete', data={'csrf_token': csrf}).status_code == 302
    with site.app_context():
        assert db.session.get(User, user_id) is None
        assert not db.session.scalar(db.select(_Seed.key).where(
            _Seed.key.startswith(f'individual-owner:{user_id}:')))
        archive = Archive(site.config['INDIVIDUAL_DIR'])
        assert archive.history(owner_token) == []
        assert archive.fetch(owner_token, private_id, 'sheet') is None
        assert len(archive.history(other_token)) == 1
        assert archive.fetch(other_token, other_id, 'sheet') == ({'marker': 'keep'},)
        assert b'PURGE-THIS-OWNER-ONLY-9f7f6' not in archive_path.read_bytes()
        assert not list(archive_path.parent.glob('individual.sqlite3-*'))


def test_missing_archive_location_preserves_account_and_owner(site):
    from app.store import _Seed
    owner, csrf = client_for(site, 'penilai')
    run_once(owner, csrf)
    with site.app_context():
        ident = User.query.filter_by(role='penilai').one().id
    site.config.update(INDIVIDUAL_ENABLED=False, INDIVIDUAL_DIR=None)
    admin, csrf = client_for(site, 'admin')
    assert admin.post(f'/manage/users/{ident}/delete', data={'csrf_token': csrf}).status_code == 400
    with site.app_context():
        assert db.session.get(User, ident) is not None
        assert db.session.scalar(db.select(_Seed.key).where(_Seed.key.startswith(f'individual-owner:{ident}:')))


def test_deleted_account_cannot_publish_in_flight_run(site, monkeypatch):
    from app import individual
    from app.store import _Seed
    owner, csrf = client_for(site, 'penilai')
    with site.app_context():
        uid = User.query.filter_by(role='penilai').one().id
    run_once(owner, csrf)
    with site.app_context():
        marker = db.session.scalar(db.select(_Seed.key).where(_Seed.key.startswith(f'individual-owner:{uid}:')))
    admin, token = client_for(site, 'admin')
    def finish_training(*args):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(1) as pool:
            deleted = pool.submit(admin.post, f'/manage/users/{uid}/delete', data={'csrf_token': token}).result(timeout=15)
        assert deleted.status_code == 302
        return {'test': 'pending'}, {'status': 'ok'}
    monkeypatch.setattr(individual, 'experiment', finish_training)
    assert submit(owner, csrf).status_code == 403
    assert individual.Archive(site.config['INDIVIDUAL_DIR']).history(marker.rsplit(':', 1)[-1]) == []


def test_configuration_requires_private_external_directory(site):
    admin, token = client_for(site, 'admin')
    for unsafe in (None, True, 'relative-output', Path(__file__).resolve().parents[1]/'instance'):
        site.config['INDIVIDUAL_DIR'] = unsafe
        assert submit(admin, token).status_code == 503


def test_foreign_database_in_destination_left_untouched(site):
    import sqlite3
    from contextlib import closing
    root = site.config['INDIVIDUAL_DIR']
    root.mkdir()
    path = root/'individual.sqlite3'
    with closing(sqlite3.connect(path)) as cn, cn:
        cn.execute('CREATE TABLE unrelated (id INTEGER PRIMARY KEY)')
    original = path.read_bytes()
    admin, token = client_for(site, 'admin')
    assert submit(admin, token).status_code == 503
    assert path.read_bytes() == original


def test_password_change_retains_history_after_new_session(site):
    old, token = client_for(site, 'penilai')
    location = run_once(old, token)
    admin, csrf = client_for(site, 'admin')
    for path in ('', '/lembar', '/agregat'):
        assert admin.get(location + path).status_code == 404
    with site.app_context():
        ident = User.query.filter_by(role='penilai').one().id
    password = secrets.token_urlsafe(24)
    assert admin.post(f'/manage/users/{ident}/reset', data=dict(
        csrf_token=csrf, password=password, confirm_password=password)).status_code == 302
    assert admin.post(f'/manage/users/{ident}/edit', data=dict(
        csrf_token=csrf, username='fixture_baru', role='penilai')).status_code == 302
    fresh, _ = client_for(site, 'baru')
    assert location in fresh.get('/individual').get_data(as_text=True)
    for path in ('', '/lembar', '/agregat'):
        assert old.get(location+path).status_code == 302
        assert fresh.get(location+path).status_code == 200


def test_account_delete_aborts_if_private_archive_cannot_be_purged(site, monkeypatch):
    from app.individual import Archive, StorageError
    from app.store import _Seed

    owner, _ = client_for(site, 'penilai')
    run_once(owner, _)
    with site.app_context():
        ident = User.query.filter_by(username='fixture_penilai').one().id
        marker = db.session.scalar(db.select(_Seed.key).where(
            _Seed.key.startswith(f'individual-owner:{ident}:')))
    def fail(_archive, _owner):
        raise StorageError
    monkeypatch.setattr(Archive, 'purge_owner', fail)
    admin, csrf = client_for(site, 'admin')
    response = admin.post(f'/manage/users/{ident}/delete', data={'csrf_token': csrf})
    assert response.status_code == 400
    assert 'Arsip individual tidak dapat dibersihkan' in response.get_data(as_text=True)
    with site.app_context():
        assert db.session.get(User, ident) is not None
        assert db.session.scalar(db.select(_Seed.key).where(_Seed.key == marker)) == marker
        assert len(Archive(site.config['INDIVIDUAL_DIR']).history(marker.rsplit(':', 1)[-1])) == 1


@pytest.mark.parametrize('role', ['admin', 'penilai'])
def test_permission_covers_menu_and_all_individual_resources(site, role):
    client, token = client_for(site, role)
    assert 'MODE LATIHAN — DATA SINTETIS' in client.get('/dashboard').text
    site.config.update(RESEARCH_DESKTOP=True)
    assert 'MODE PENELITIAN — 110 ALTERNATIF' in client.get('/dashboard').text
    loc = run_once(client, token)
    for path in ('/individual', loc, loc + '/lembar'):
        assert 'MODE PENELITIAN — 110 ALTERNATIF' in client.get(path).text
    assert 'akun bersama' in client.get('/individual').text.lower()
    for ctx in ({'headers': {'Via': '1.1 synthetic-proxy'}},
                {'environ_overrides': {'REMOTE_ADDR': '192.0.2.11'}}, {}):
        if not ctx:
            site.config['INDIVIDUAL_ENABLED'] = False
        assert 'href="/individual"' not in client.get('/dashboard', **ctx).text
        for path in ('/individual', loc, loc + '/lembar', loc + '/agregat'):
            assert client.get(path, **ctx).status_code == 403
        assert client.post('/individual', data={'digits':'1042', 'csrf_token':token}, **ctx).status_code == 403


def test_feature_switch_rechecked_before_publication(site, monkeypatch):
    from app import individual
    client, token = client_for(site, 'admin')
    site.config['RESEARCH_DESKTOP'] = True
    assert client.get('/individual').status_code == 200
    def disable(*_):
        site.config['INDIVIDUAL_ENABLED'] = False
        return {}, {}
    monkeypatch.setattr(individual, 'experiment', disable)
    assert submit(client, token).status_code == 403
