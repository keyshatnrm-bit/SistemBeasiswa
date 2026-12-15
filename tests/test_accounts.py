"""Uji web dengan database relasional sementara; tidak memakai snapshot atau model riset."""
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
import secrets
from threading import Barrier

import pytest
from sqlalchemy import inspect
from werkzeug.security import check_password_hash

from app import create_app
from app.relational import initialize
from app.store import User, db


@pytest.fixture
def app(tmp_path):
    app = create_app(dict(TESTING=True, SECRET_KEY=secrets.token_hex(), LOCAL_ACCOUNT_MODE=True,
                          SCHEMA_RELATIONAL=True, MODEL_DIR=str(tmp_path / 'models'),
                          SQLALCHEMY_DATABASE_URI='sqlite:///' + (tmp_path / 'uji.db').as_posix()))
    with app.app_context():
        initialize(seed=False)
        assert len(inspect(db.engine).get_table_names()) == 13
    yield app
    with app.app_context():
        db.session.remove()
        db.engine.dispose()


class Fields(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.fields = {}
        self.feed(response.get_data(as_text=True))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'input' and a.get('name'):
            self.fields[a['name']] = a


def token(client, path='/login'):
    return Fields(client.get(path)).fields['csrf_token']['value']


def submit(client, path, *, form=None, **kwargs):
    return client.post(path, data=dict(csrf_token=token(client), **(form or {})), **kwargs)


def new_form(username, password, **extra):
    return dict(username=username, password=password, confirm_password=password, **extra)


def test_setup_creates_one_admin_and_closes(app):
    client = app.test_client()
    assert client.get('/setup').status_code == 200
    assert b'/setup' in client.get('/login').data
    pw = secrets.token_urlsafe(16)
    f = new_form('uji-awal', pw)
    assert client.post('/setup', data=f).status_code == 400
    response = submit(client, '/setup', form=f)
    assert response.status_code == 302 and response.location.endswith('/login')
    assert client.get('/setup').status_code in (403, 404, 409)
    assert b'/setup' not in client.get('/login').data
    assert submit(client, '/setup', form=new_form('uji-kedua', pw)).status_code in (403, 404, 409)
    with app.app_context():
        u = User.query.one()
        assert u.role == 'admin' and u.username == f['username']
        assert u.password_hash != pw and check_password_hash(u.password_hash, pw)
    assert submit(client, '/login', form=f).status_code == 302


def test_two_independent_setup_requests(app):
    ready = Barrier(2)
    def first(i):
        client = app.test_client()
        f = new_form('calon-' + str(i), secrets.token_urlsafe(16))
        f['csrf_token'] = token(client)
        ready.wait(timeout=15)
        return client.post('/setup', data=f).status_code
    with ThreadPoolExecutor(2) as pool:
        status = sorted(pool.map(first, range(2)))
    assert status[0] == 302 and status[1] in (403, 404, 409)
    with app.app_context():
        assert User.query.filter_by(role='admin').count() == 1


@pytest.mark.parametrize('pw', ['7', '123', 'kata', '!@', ' a '])
def test_local_passwords(app, pw):
    c = app.test_client()
    assert submit(c, '/setup', form=new_form('awal', pw)).status_code == 302
    assert submit(c, '/login', form=dict(username='awal', password=pw)).status_code == 302


@pytest.mark.parametrize(('pw', 'confirm'), [('', ''), ('  ', '  '), ('x', 'y'), ('x' * 129, 'x' * 129)])
def test_invalid_password(app, pw, confirm):
    c = app.test_client()
    f = new_form('awal', pw)
    f['confirm_password'] = confirm
    assert submit(c, '/setup', form=f).status_code == 400
    with app.app_context():
        assert User.query.count() == 0


@pytest.mark.parametrize('flag,kwargs', [(False, {}), ('true', {}), (True, {'base_url': 'http://luar.invalid'}),
    (True, {'environ_overrides': {'REMOTE_ADDR': '192.0.2.2'}}), (True, {'headers': {'Forwarded': 'for=localhost'}})])
def test_setup_requires_trusted_local_request(app, flag, kwargs):
    app.config['LOCAL_ACCOUNT_MODE'] = flag
    c = app.test_client()
    assert c.get('/setup', **kwargs).status_code == 403
    assert b'/setup' not in c.get('/login', **kwargs).data
    res = submit(c, '/setup', form=new_form('awal', secrets.token_urlsafe(16)), **kwargs)
    assert res.status_code in (400, 403)
    with app.app_context():
        assert User.query.count() == 0


def login_as(app, username, pw):
    c = app.test_client()
    assert submit(c, '/login', form=dict(username=username, password=pw)).status_code == 302
    return c


@pytest.fixture
def admin(app):
    pw = secrets.token_urlsafe(18)
    assert submit(app.test_client(), '/setup', form=new_form('awal', pw)).status_code == 302
    return login_as(app, 'awal', pw)


def uid_for(app, name):
    with app.app_context():
        return User.query.filter_by(username=name).one().id


@pytest.mark.parametrize('role', ['penilai', 'pimpinan'])
def test_admin_manages_users_and_nonadmins_cannot(app, admin, role):
    url = '/manage/users'
    pw = secrets.token_urlsafe(14)
    f = new_form('petugas', pw, role=role)
    assert admin.get(url).status_code == 200
    assert submit(admin, url + '/new', form=f).status_code == 302
    assert submit(admin, url + '/new', form=f).status_code == 400
    uid = uid_for(app, 'petugas')
    worker = login_as(app, 'petugas', pw)
    edit, reset, delete = [url + f'/{uid}/{a}' for a in ['edit', 'reset', 'delete']]
    for page in [url, url + '/new', edit, reset, delete]:
        assert worker.get(page).status_code == 403
        if page != url:
            assert submit(worker, page, form=f).status_code == 403
    assert pw.encode() not in admin.get(url).data
    bad = dict(f, password='x', confirm_password='y')
    assert submit(admin, edit, form=bad).status_code == 400
    # Form edit lama tetap menangani penggantian sandi dengan konfirmasi.
    assert submit(admin, edit, form=new_form('ubah', '7', role='pimpinan')).status_code == 302
    assert worker.get('/akun').status_code == 302
    worker = login_as(app, 'ubah', '7')
    assert 'confirm_password' in Fields(admin.get(reset)).fields
    assert submit(admin, reset, form=new_form('tidak-dipakai', '!')).status_code == 302
    assert worker.get('/akun').status_code == 302
    worker = login_as(app, 'ubah', '!')
    assert submit(admin, delete).status_code == 302
    assert worker.get('/akun').status_code == 302


def test_self_password_requires_current_password_and_rotates_session(app, admin):
    pw, new = secrets.token_urlsafe(18), secrets.token_urlsafe(16)
    submit(admin, '/manage/users/new', form=new_form('penilai', pw, role='penilai'))
    worker, stale = (login_as(app, 'penilai', pw) for _ in range(2))
    page = worker.get('/akun')
    assert page.status_code == 200 and b'penilai' in page.data
    f = new_form('ignored', new, current_password='')
    assert submit(worker, '/akun', form=f).status_code == 400
    f['current_password'] = pw
    assert submit(worker, '/akun', form=dict(f, role='admin')).status_code in (400, 403)
    assert submit(worker, '/akun', form=f).status_code == 302
    assert stale.get('/akun').status_code == 302
    assert submit(stale, '/login', form=dict(username='penilai', password=pw)).status_code == 401
    fresh = login_as(app, 'penilai', new)
    assert fresh.get('/manage/users').status_code == 403
    assert submit(fresh, '/logout').status_code == 302
    assert fresh.get('/akun').status_code == 302
    assert fresh.get('/prediksi').status_code == 200


def test_last_admin_and_self_reset_are_protected(app, admin):
    base = '/manage/users/' + str(uid_for(app, 'awal'))
    for path, f in [('/edit', dict(username='awal', role='penilai')),
                    ('/edit', new_form('awal', '7', role='admin')),
                    ('/reset', new_form('awal', '7')), ('/delete', {})]:
        assert submit(admin, base + path, form=f).status_code in (400, 403)
    assert admin.get('/manage/users').status_code == 200
    with app.app_context():
        assert User.query.filter_by(role='admin').count() == 1


@pytest.mark.parametrize('action', ['edit', 'delete'])
def test_concurrent_admin_mutations_recheck_actor(app, admin, action):
    pw = secrets.token_urlsafe(16)
    assert submit(admin, '/manage/users/new', form=new_form('kedua', pw, role='admin')).status_code == 302
    second = login_as(app, 'kedua', pw)
    ready = Barrier(2)
    def change(pair):
        actor, target = pair
        page = f'/manage/users/{uid_for(app, target)}/{action}'
        form = dict(csrf_token=token(actor), username=target, role='penilai')
        ready.wait(timeout=15)
        return actor.post(page, data=form).status_code
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(change, [(admin, 'kedua'), (second, 'awal')]))
    with app.app_context():
        assert User.query.filter_by(role='admin').count() == 1


def test_nonlocal_forms_and_cli_enforce_strong_passwords(app, admin):
    page = '/manage/users/new'
    local = Fields(admin.get(page)).fields
    assert local['password']['minlength'] == '1' and local['password']['maxlength'] == '128'
    assert 'value' not in local['password'] and 'confirm_password' in local
    outside = {'environ_overrides': {'REMOTE_ADDR': '192.0.2.7'}}
    assert Fields(admin.get(page, **outside)).fields['password']['minlength'] == '12'
    f = new_form('baru', 'abc', role='penilai')
    assert submit(admin, page, form=f, **outside).status_code == 400
    assert submit(admin, page, form=new_form('baru', secrets.token_urlsafe(16), role='penilai'), **outside).status_code == 302
    # CLI tanpa request lokal tidak boleh memakai pengecualian localhost.
    runner = app.test_cli_runner()
    assert runner.invoke(args=['create-admin', '--username', 'cli'], input='x\nx\n').exit_code != 0
    assert runner.invoke(args=['create-admin', '--username', 'cli'], input=' ' * 12 + '\n' + ' ' * 12 + '\n').exit_code != 0
    pw = secrets.token_urlsafe(20)
    result = runner.invoke(args=['create-admin', '--username', 'cli'], input=pw + '\n' + pw + '\n')
    assert result.exit_code == 0 and pw not in result.output


def test_individual_identity_survives_rename_reset_but_not_deletion(app, admin):
    from app.store import _Seed
    pw = secrets.token_urlsafe(16)
    url = '/manage/users'
    assert submit(admin, url + '/new', form=new_form('target', pw, role='penilai')).status_code == 302
    uid = uid_for(app, 'target')
    page = f'{url}/{uid}'
    app.config['INDIVIDUAL_DIR'] = Path(app.config['MODEL_DIR']).parent / 'individual'
    owned = {f'individual-owner:{uid}:' + secrets.token_hex(16)}
    unrelated = {f'individual-owner:{uid}0:a', 'other:marker'}
    def keys():
        return set(db.session.scalars(db.select(_Seed.key)))
    with app.app_context():
        db.session.add_all([_Seed(key=k) for k in owned | unrelated])
        db.session.commit()
    assert submit(admin, page + '/edit', form=dict(username='baru', role='penilai')).status_code == 302
    assert submit(admin, page + '/reset', form=new_form('baru', pw)).status_code == 302
    with app.app_context():
        assert owned | unrelated <= keys()
    assert submit(admin, page + '/delete').status_code == 302
    with app.app_context():
        assert owned.isdisjoint(keys()) and unrelated <= keys()
        assert db.session.get(User, uid) is None


def test_local_login_cooldown_expires_without_locking_account(app, monkeypatch):
    from time import monotonic
    pw = secrets.token_urlsafe(16)
    client = app.test_client()
    assert submit(client, '/setup', form=new_form('awal', pw)).status_code == 302
    for _ in range(5):
        assert submit(client, '/login', form=dict(username='awal', password='')).status_code == 401
    response = submit(client, '/login', form=dict(username='awal', password=pw))
    assert response.status_code == 429 and 0 < int(response.headers['Retry-After']) <= 30
    after = monotonic() + 31
    monkeypatch.setattr('app.security.monotonic', lambda: after)
    assert submit(client, '/login', form=dict(username='awal', password=pw)).status_code == 302


def test_setup_head_is_read_only(app):
    client = app.test_client()
    assert client.head('/setup').status_code == 200
    with app.app_context():
        assert User.query.count() == 0


def test_restore_role_does_not_restore_old_session(app, admin):
    pw = secrets.token_urlsafe(16)
    url = '/manage/users'
    assert submit(admin, url + '/new', form=new_form('lain', pw, role='admin')).status_code == 302
    old = login_as(app, 'lain', pw)
    page = f"{url}/{uid_for(app, 'lain')}/edit"
    for role in ('penilai', 'admin'):
        assert submit(admin, page, form=dict(username='lain', role=role)).status_code == 302
    assert old.get(url).status_code == 302


def test_delete_rolls_back_identity_retirement_if_user_delete_fails(app, admin):
    from app.store import _Seed
    from sqlalchemy import text
    pw = secrets.token_urlsafe(16)
    assert submit(admin, '/manage/users/new', form=new_form('dipakai', pw, role='penilai')).status_code == 302
    uid = uid_for(app, 'dipakai')
    marker = f'individual-owner:{uid}:tetap'
    with app.app_context():
        db.session.add(_Seed(key=marker))
        # Simulasikan penolakan DELETE oleh DB tanpa mengubah skema aplikasi.
        db.session.execute(text("CREATE TRIGGER uji_tolak BEFORE DELETE ON user "
                                "BEGIN SELECT RAISE(ABORT, 'dibatalkan'); END"))
        db.session.commit()
    assert submit(admin, f'/manage/users/{uid}/delete').status_code == 400
    with app.app_context():
        assert db.session.get(User, uid) is not None and db.session.get(_Seed, marker) is not None


def test_legacy_post_cannot_omit_confirmation(app, admin):
    pw = secrets.token_urlsafe(16)
    form = dict(username='percobaan', password=pw, role='admin')
    assert submit(admin, '/manage/users/new', form=form).status_code == 400
    with app.app_context():
        assert User.query.count() == 1
