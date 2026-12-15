"""Desktop account boundaries using only disposable accounts and SQLite files."""
import shutil

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.accounts import account_write
from app.relational import initialize
from app.store import User, _Seed, db


# All accounts deliberately share a synthetic password: only the marker matters.
PASSWORD = 'x'
MARKED = ('fixture-admin', 'fixture-reviewer')
ORDINARY = 'fixture-unmarked'


def make_app(directory, filename, *, desktop):
    return create_app(dict(TESTING=True, SECRET_KEY='synthetic-key-shared-for-cookie-tests',
                           LOCAL_ACCOUNT_MODE=desktop, SCHEMA_RELATIONAL=True,
                           MODEL_DIR=str(directory / 'models'), INDIVIDUAL_DIR=directory / 'runs',
                           SQLALCHEMY_DATABASE_URI='sqlite:///' + (directory / filename).as_posix()))


@pytest.fixture
def desktop(tmp_path):
    app = make_app(tmp_path, 'desktop.db', desktop=True)
    with app.app_context():
        initialize(seed=False)
        with account_write():
            password_hash = generate_password_hash(PASSWORD)
            for name, role in [(ORDINARY, 'admin'), (MARKED[0], 'admin'), (MARKED[1], 'penilai')]:
                user = User()
                user.username, user.role, user.password_hash = name, role, password_hash
                db.session.add(user)
                db.session.flush()
                if name in MARKED:
                    db.session.execute(db.insert(_Seed).values(key=f'desktop-only:{user.id}'))
        db.engine.dispose()
    yield app
    with app.app_context():
        db.engine.dispose()


@pytest.fixture
def public(desktop, tmp_path):
    # A separate factory and copied DB, even sharing the desktop signing key.
    shutil.copyfile(tmp_path / 'desktop.db', tmp_path / 'public.db')
    app = make_app(tmp_path, 'public.db', desktop=False)
    yield app
    with app.app_context():
        db.engine.dispose()


@pytest.fixture(params=['public-copy', 'forwarded', 'x-forwarded', 'other-peer', 'other-host'])
def boundary(request, desktop, public):
    cases = {
        'public-copy': (public, {}),
        'forwarded': (desktop, {'headers': {'Forwarded': 'for=127.0.0.1'}}),
        'x-forwarded': (desktop, {'headers': {'X-Forwarded-For': '127.0.0.1'}}),
        'other-peer': (desktop, {'environ_overrides': {'REMOTE_ADDR': '192.0.2.7'}}),
        'other-host': (desktop, {'base_url': 'https://public.invalid'}),
    }
    return cases[request.param]


def submit(client, path, form, **context):
    assert client.get('/login', **context).status_code == 200
    with client.session_transaction(**context) as state:
        csrf = state['_csrf']
    return client.post(path, data=dict(form, csrf_token=csrf), **context)


def login(client, name, password=PASSWORD, **context):
    return submit(client, '/login', dict(username=name, password=password), **context)


@pytest.mark.parametrize('name', MARKED)
def test_boundary_denies_marked_login_but_not_other_accounts(boundary, name):
    app, context = boundary
    client = app.test_client()
    denied = login(client, name, **context)
    assert denied.status_code == 401
    assert b'Nama pengguna atau kata sandi salah.' in denied.data
    with client.session_transaction(**context) as state:
        assert 'uid' not in state and 'auth' not in state
    assert login(client, ORDINARY, **context).status_code == 302
    assert client.get('/akun', **context).status_code == 200


@pytest.mark.parametrize('name', MARKED)
def test_boundary_clears_a_valid_desktop_session(desktop, boundary, name):
    from urllib.parse import urlsplit

    local = desktop.test_client()
    assert login(local, name).status_code == 302
    assert local.get('/akun').status_code == 200
    app, context = boundary
    remote = app.test_client()
    # Send the real synthetic cookie even across hosts; cookie scoping must not
    # be the reason access is denied.
    domain = urlsplit(context.get('base_url', 'http://localhost')).hostname
    cookie_name = desktop.config['SESSION_COOKIE_NAME']
    cookie = local.get_cookie(cookie_name)
    assert cookie is not None and domain is not None
    remote.set_cookie(cookie_name, cookie.value, domain=domain)
    with remote.session_transaction(**context) as state:
        assert state['uid'] and state['auth']
    response = remote.get('/akun', **context)
    assert response.status_code == 302 and response.location.endswith('/login')
    with remote.session_transaction(**context) as state:
        assert 'uid' not in state and 'auth' not in state


def test_account_write_rechecks_desktop_restriction_under_lock(public):
    from flask import request, session

    @public.before_request
    def mark_actor_after_initial_session_check():
        if request.path == '/manage/users/new' and request.method == 'POST':
            with account_write():
                db.session.execute(db.insert(_Seed).values(key=f"desktop-only:{session['uid']}"))

    client = public.test_client()
    assert login(client, ORDINARY).status_code == 302
    form = dict(username='unexpected', role='penilai', password='synthetic-only',
                confirm_password='synthetic-only')
    assert submit(client, '/manage/users/new', form).status_code == 403
    with public.app_context():
        assert User.query.filter_by(username='unexpected').first() is None


def test_marker_survives_edits_but_not_reuse_of_deleted_account_id(desktop):
    manager = desktop.test_client()
    assert login(manager, ORDINARY).status_code == 302
    target = MARKED[1]
    with desktop.app_context():
        uid = User.query.filter_by(username=target).one().id
        marker = f'desktop-only:{uid}'
        other = f'{marker}0'
        db.session.execute(db.insert(_Seed).values(key=other))
        db.session.commit()

    page = f'/manage/users/{uid}'
    renamed = 'fixture-renamed'
    assert submit(manager, page + '/edit', dict(username=renamed, role='penilai')).status_code == 302
    assert submit(manager, page + '/reset', dict(password='y', confirm_password='y')).status_code == 302
    worker = desktop.test_client()
    assert login(worker, renamed, 'y').status_code == 302
    assert submit(worker, '/akun', dict(current_password='y', password='z', confirm_password='z')).status_code == 302
    proxy = {'headers': {'X-Real-IP': '127.0.0.1'}}
    assert login(worker, renamed, 'z', **proxy).status_code == 401

    assert submit(manager, page + '/delete', {}).status_code == 302
    with desktop.app_context():
        assert db.session.get(_Seed, marker) is None
        assert db.session.get(_Seed, other) is not None
        admin_id = User.query.filter_by(username=MARKED[0]).one().id
        assert db.session.get(_Seed, f'desktop-only:{admin_id}') is not None

    form = dict(username=renamed, role='penilai', password='z', confirm_password='z')
    assert submit(manager, '/manage/users/new', form).status_code == 302
    with desktop.app_context():
        assert User.query.filter_by(username=renamed).one().id == uid
    assert login(worker, renamed, 'z', **proxy).status_code == 302


def test_failed_deletion_preserves_marker(desktop):
    from sqlalchemy import text

    with desktop.app_context():
        uid = User.query.filter_by(username=MARKED[1]).one().id
        db.session.execute(text("CREATE TRIGGER reject_delete BEFORE DELETE ON user "
                                "BEGIN SELECT RAISE(ABORT, 'fixture'); END"))
        db.session.commit()
    client = desktop.test_client()
    assert login(client, ORDINARY).status_code == 302
    assert submit(client, f'/manage/users/{uid}/delete', {}).status_code == 400
    with desktop.app_context():
        assert db.session.get(User, uid) is not None
        assert db.session.get(_Seed, f'desktop-only:{uid}') is not None


@pytest.mark.parametrize('initial', ['admin', 'user'])
def test_unmarked_legacy_shared_password_needs_desktop_even_after_rename(desktop, initial):
    # Rows that predate desktop-only markers can be opened by a public factory.
    with desktop.app_context():
        account = User.query.filter_by(username=ORDINARY).one()
        account.password_hash = generate_password_hash(initial)
        db.session.commit()
    client = desktop.test_client()
    assert login(client, ORDINARY, initial).status_code == 302
    desktop.config['LOCAL_ACCOUNT_MODE'] = False
    assert client.get('/akun').status_code == 302
    assert login(client, ORDINARY, initial).status_code == 401
