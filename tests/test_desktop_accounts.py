"""Synthetic tests: provisioning never points at a project database."""
from importlib.util import find_spec
from unittest.mock import Mock
import secrets

import pytest
from werkzeug.security import check_password_hash


def test_only_requested_accounts_changed_in_place(tmp_path, monkeypatch):
    assert find_spec('scripts.desktop_accounts'), 'Explicit account provisioner is missing'
    from scripts.desktop_accounts import update_accounts
    from scripts.desktop import ROOT, demo_at, state_for
    from app.relational import initialize
    from app.store import db, User, _Seed

    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    state = state_for(ROOT)
    dest = state / 'latihan-v2'; dest.mkdir(mode=0o700)
    app = demo_at(dest)
    with app.app_context():
        initialize(seed=False)
        prior = secrets.token_urlsafe(24)
        from werkzeug.security import generate_password_hash
        admin = User(username='admin', password_hash=generate_password_hash(prior), role='admin')
        other = User(); other.username, other.password_hash, other.role = 'untouched', secrets.token_hex(20), 'admin'
        db.session.add_all([admin, other]); db.session.flush()
        original = (other.id, other.role, other.password_hash); admin_id = admin.id
        owner = f'individual-owner:{admin_id}:{secrets.token_hex(16)}'
        marker = _Seed(); marker.key = owner
        db.session.add(marker); db.session.commit()
    for _ in range(2):
        update_accounts(app, dest / 'web.sqlite3')
        with app.app_context():
            for uname, expected in [('admin', 'admin'), ('user', 'penilai')]:
                row = User.query.filter_by(username=uname).one()
                assert row.role == expected and check_password_hash(row.password_hash, prior if uname == 'admin' else uname)
                assert db.session.get(_Seed, f'desktop-only:{row.id}') is not None
            assert User.query.filter_by(username='admin').one().id == admin_id
            got = User.query.filter_by(username='untouched').one()
            assert (got.id, got.role, got.password_hash) == original
            from app.security import account_allowed_here
            with app.test_request_context('/', base_url='http://127.0.0.1', environ_base={'REMOTE_ADDR':'127.0.0.1'}):
                assert not account_allowed_here(got)
            assert User.query.count() == 3 and db.session.get(_Seed, owner) is not None
    app.config['LOCAL_ACCOUNT_MODE'] = False
    with pytest.raises(ValueError):
        update_accounts(app, dest / 'web.sqlite3')
    app.config['LOCAL_ACCOUNT_MODE'] = True
    with pytest.raises(ValueError):
        update_accounts(app, state / 'research' / 'web.sqlite3')


def test_backup_failure_prevents_every_account_write(tmp_path, monkeypatch):
    assert find_spec('scripts.desktop_accounts'), 'Explicit account provisioner is missing'
    from scripts import desktop_accounts as a
    from scripts.desktop import ROOT, state_for
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    state = state_for(ROOT)
    for name in ('research', 'latihan-v2'):
        dest = state / name; dest.mkdir(mode=0o700)
        (dest / 'desktop-ready').write_text(name, encoding='ascii')
        (dest / 'web.sqlite3').touch()
    monkeypatch.setattr(a, 'check_research', lambda: True)
    monkeypatch.setattr(a, 'backup_site_databases', Mock(side_effect=OSError('denied')))
    change = Mock(); monkeypatch.setattr(a, '_provision', change)
    with pytest.raises(OSError):
        a.setup_accounts(state)
    assert not change.called


def test_uninstalled_research_is_not_opened_by_default(tmp_path, monkeypatch):
    from scripts import desktop_accounts as a
    from scripts.desktop import ROOT, state_for
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    state = state_for(ROOT)
    dest = state / 'latihan-v2'; dest.mkdir()
    (dest / 'desktop-ready').write_text(dest.name)
    (dest / 'web.sqlite3').touch()
    touched = []
    def demo_only(mode, _state):
        assert mode == 'demo' and _state == state
        touched.append(mode)
        return object()
    monkeypatch.setattr(a, 'check_research', lambda: pytest.fail('unrequested research access'))
    monkeypatch.setattr(a, 'loopback_site', demo_only)
    backup = Mock(); monkeypatch.setattr(a, 'backup_site_databases', backup)
    write = Mock(); monkeypatch.setattr(a, '_provision', write)
    a.setup_accounts(state)
    assert touched == ['demo'] and not (state / 'research').exists()
    backup.assert_called_once_with(state, {'latihan-v2': state / 'latihan-v2/web.sqlite3'})
    assert write.call_count == 1


def test_migrate_conflicting_legacy_role_keeps_history(tmp_path, monkeypatch):
    from scripts import desktop_accounts as a
    from scripts.desktop import ROOT, state_for, demo_at
    from app.relational import initialize
    from app.store import db, User, _Seed
    from app.security import account_allowed_here
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    dest = state_for(ROOT) / 'latihan-v2'; dest.mkdir()
    site = demo_at(dest)
    with site.app_context():
        initialize(seed=False)
        row = User(username='admin', role='pimpinan', password_hash='synthetic')
        db.session.add(row); db.session.flush(); uid = row.id
        token = f'individual-owner:{uid}:' + secrets.token_hex(16)
        db.session.add(_Seed(key=token)); db.session.commit()
    a.ensure_operational(site)
    with site.test_request_context('/',base_url='http://127.0.0.1',environ_base={'REMOTE_ADDR':'127.0.0.1'}):
        retired = db.session.get(User, uid)
        assert retired.role == 'pimpinan' and not account_allowed_here(retired)
        assert db.session.get(_Seed, token) is not None
        assert User.query.filter_by(username='admin').one().id != uid
        assert User.query.count() == 3
        db.session.remove(); db.engine.dispose()



def test_startup_preserves_passwords_history_and_takes_backup_once(tmp_path, monkeypatch):
    from scripts import desktop_accounts as a
    from scripts.desktop import ROOT, state_for, demo_at
    from app.relational import initialize
    from app.store import db, User, _Seed
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    state = state_for(ROOT)
    dest = state / 'latihan-v2'; dest.mkdir()
    (dest / 'desktop-ready').write_text(dest.name, encoding='ascii')
    site = demo_at(dest)
    changed = secrets.token_urlsafe(28)
    with site.app_context():
        initialize(seed=False)
        user = User(username='admin', role='admin', password_hash=generate_password_hash(changed))
        db.session.add(user); db.session.flush()
        uid = user.id; owner = f'individual-owner:{uid}:{secrets.token_hex(16)}'
        db.session.add(_Seed(key=owner)); db.session.commit()
    assert callable(getattr(a, 'ensure_operational', None))
    for i in range(2):
        a.ensure_operational(site)
        with site.app_context():
            assert User.query.count() == 2
            assert check_password_hash(db.session.get(User, uid).password_hash, changed)
            new = User.query.filter_by(username='user').one()
            assert new.role == 'penilai' and check_password_hash(new.password_hash, new.username)
            assert db.session.get(_Seed, owner) is not None
            assert all(db.session.get(_Seed, f'desktop-only:{who}') for who in (uid, new.id))
    assert len(list((state / 'account-backups').glob('*/*.sqlite3'))) == 1
    a.recover_defaults(site, dest / 'web.sqlite3')
    with site.app_context():
        assert check_password_hash(db.session.get(User, uid).password_hash, 'admin')
        assert db.session.get(_Seed, owner) is not None
        db.session.remove(); db.engine.dispose()


@pytest.fixture
def initialized_work(tmp_path, monkeypatch):
    from app.relational import initialize
    from app.store import db
    from scripts.desktop import ROOT, demo_at, state_for
    from scripts.desktop_accounts import ensure_operational

    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    state = state_for(ROOT)
    dest = state / 'latihan-v2'
    dest.mkdir()
    site = demo_at(dest)
    with site.app_context():
        initialize(seed=False)
    assert ensure_operational(site) is True
    yield dest, site
    with site.app_context():
        db.engine.dispose()


def _post(client, path, form, **context):
    assert client.get('/login', **context).status_code == 200
    with client.session_transaction() as session:
        csrf = session['_csrf']
    return client.post(path, data=dict(form, csrf_token=csrf), **context)


def _login(site, name, password):
    client = site.test_client()
    assert _post(client, '/login', dict(username=name, password=password)).location == '/dashboard'
    return client


def _restart(dest):
    from scripts.desktop import demo_at, entry_page
    from scripts.desktop_accounts import ensure_operational

    backups = dest.parent / 'account-backups'
    before = set(backups.glob('*/*.sqlite3'))
    assert len(before) == 1
    site = demo_at(dest)  # New factory/session against the same committed WORK.
    assert ensure_operational(site) is False
    assert set(backups.glob('*/*.sqlite3')) == before
    assert entry_page(site) == '/login'
    return site


def test_restart_preserves_admin_role_edit_and_archive(initialized_work):
    from app.store import User, _Seed, db
    from ml.individual_store import Archive

    dest, site = initialized_work
    admin = _login(site, 'admin', 'admin')
    worker = _login(site, 'user', 'user')
    assert worker.get('/individual').status_code == 200
    with site.app_context():
        uid = User.query.filter_by(username='user').one().id
        marker = db.session.scalars(db.select(_Seed.key).where(
            _Seed.key.startswith(f'individual-owner:{uid}:'))).one()
    owner = marker.rsplit(':', 1)[1]
    archive = Archive(site.config['INDIVIDUAL_DIR'])
    record = ({'example': 'worksheet'}, {'example': 'aggregate'})
    ident = archive.save(owner, *record)

    password = secrets.token_urlsafe(18)
    form = dict(username='user', role='pimpinan', password=password, confirm_password=password)
    assert _post(admin, f'/manage/users/{uid}/edit', form).location == '/manage/users'
    site = _restart(dest)

    with site.app_context():
        row = db.session.get(User, uid)
        assert (row.username, row.role) == ('user', 'pimpinan')
        assert db.session.get(_Seed, marker) is not None
    assert Archive(site.config['INDIVIDUAL_DIR']).fetch(owner, ident, 'both') == record
    worker = _login(site, 'user', password)
    assert worker.get('/akun').status_code == 200
    assert worker.get('/individual').status_code == 403
    assert _post(worker, f'/manage/users/{uid}/edit', form).status_code == 403
    assert _post(site.test_client(), '/login', dict(username='user', password=password),
                 environ_overrides={'REMOTE_ADDR': '192.0.2.1'}).status_code == 401


@pytest.mark.parametrize('action', ['rename', 'delete'])
def test_restart_does_not_recreate_default_after_admin_post(initialized_work, action):
    from app.store import User, db

    dest, site = initialized_work
    admin = _login(site, 'admin', 'admin')
    name = 'admin' if action == 'rename' else 'user'
    with site.app_context():
        uid = User.query.filter_by(username=name).one().id
    if action == 'rename':
        result = _post(admin, f'/manage/users/{uid}/edit', dict(username='operator', role='admin'))
    else:
        result = _post(admin, f'/manage/users/{uid}/delete', {})
    assert result.location == '/manage/users'

    site = _restart(dest)
    assert _post(site.test_client(), '/login', dict(username=name, password=name)).status_code == 401
    if action == 'rename':
        assert _login(site, 'operator', 'admin').get('/manage/users').status_code == 200
    with site.app_context():
        assert User.query.filter_by(username=name).first() is None
        if action == 'rename':
            assert db.session.get(User, uid).username == 'operator'
        else:
            assert db.session.get(User, uid) is None
        db.session.remove(); db.engine.dispose()
