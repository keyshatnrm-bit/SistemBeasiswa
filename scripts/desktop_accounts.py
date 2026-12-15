"""Initialize local accounts once and optionally recover them with operator confirmation."""
from pathlib import Path

from scripts.desktop import (ROOT, check_research, database_path, local, loopback_site,
                             ready, state_for)
from scripts.account_backup import backup_site_databases


_ACCOUNTS = (('admin', 'admin'), ('user', 'penilai'))


def _destination(site, target):
    from sqlalchemy.engine import make_url
    from app.store import db

    state = state_for(ROOT, create=False)
    if site.config.get('LOCAL_ACCOUNT_MODE') is not True:
        raise ValueError('Tujuan bukan database akun desktop privat.')
    # The initialized engine is authoritative, not just mutable Flask config.
    url = db.engine.url
    if (url != make_url(site.config['SQLALCHEMY_DATABASE_URI']) or url.get_backend_name() != 'sqlite'
            or url.query or not url.database):
        raise ValueError('URL database tidak sesuai dengan salinan kerja desktop.')
    actual = Path(url.database)
    if (actual not in {database_path(state / key) for key in ('research', 'latihan-v2')}
            or (target is not None and target != actual) or not local(actual).is_file()
            or (actual.parent / '.git').exists()):
        raise ValueError('Tujuan bukan database akun desktop privat.')
    return state, actual


def _provision(site, target=None, *, backup=True):
    from app.accounts import account_write
    from app.security import account_hash, desktop_only_key
    from app.store import User, _Seed, db

    migration = 'desktop-operational-accounts-v2'

    with site.test_request_context('/', base_url='http://127.0.0.1', environ_base={'REMOTE_ADDR': '127.0.0.1'}):
        try:
            state, actual = _destination(site, target)
            if site.config.get('RESEARCH_DESKTOP') is True:
                if actual.parent.name != 'research':
                    raise ValueError('Salinan kerja bukan instalasi penelitian ini.')

            # After initialization, the Admin owns account names, roles and existence.
            if db.session.get(_Seed, migration) is not None:
                return False
            db.session.rollback()
            if backup:
                backup_site_databases(state, {actual.parent.name: actual})
            with account_write():
                # Another launcher may have finished initialization during the backup.
                if db.session.get(_Seed, migration) is not None:
                    return False
                for name, role in _ACCOUNTS:
                    row = db.session.scalar(db.select(User).filter_by(username=name))
                    if row is not None and row.role != role:
                        # Never grant admin access to a legacy account, or transfer its archives.
                        from uuid import uuid4
                        row.username = 'arsip-' + uuid4().hex
                        db.session.merge(_Seed(key=f'desktop-disabled:{row.id}'))
                        db.session.flush()
                        row = None
                    if row is None:
                        row = User(username=name, role=role, password_hash=account_hash(name, name))
                        db.session.add(row)
                        db.session.flush()
                    db.session.merge(_Seed(key=desktop_only_key(row.id)))
                # Keep legacy rows and archive owners, but disable their logins.
                names = [name for name, _ in _ACCOUNTS]
                for uid in db.session.scalars(db.select(User.id).where(~User.username.in_(names))):
                    db.session.merge(_Seed(key=f'desktop-disabled:{uid}'))
                db.session.add(_Seed(key=migration))
            return True
        finally:
            db.session.remove(); db.engine.dispose()


def ensure_operational(site):
    """Called after desktop WORK initialization, before the server is opened."""
    return _provision(site)


def update_accounts(site, target):
    # Maintenance API. Do not turn repeated setup into a credential reset.
    return _provision(site, target)


def recover_defaults(site, target):
    from app.accounts import account_write
    from app.security import account_hash, retire_sessions, desktop_only_key
    from app.store import User, _Seed, db
    # Caller backs up all affected databases before explicit recovery.
    with site.test_request_context('/', base_url='http://127.0.0.1', environ_base={'REMOTE_ADDR':'127.0.0.1'}):
        try:
            _destination(site, target)
            with account_write():
                for name, role in _ACCOUNTS:
                    row = db.session.scalar(db.select(User).filter_by(username=name))
                    if row is None or row.role != role or db.session.get(_Seed, desktop_only_key(row.id)) is None:
                        raise ValueError('Akun lokal belum siap untuk pemulihan.')
                    row.password_hash = account_hash(name, name)
                    retire_sessions(row)
        finally:
            db.session.remove(); db.engine.dispose()


def setup_accounts(state):
    if state != state_for(ROOT, create=False):
        raise ValueError('Gunakan profil desktop instalasi ini.')
    # Explicit maintenance ONLY; dev/start/demo call ensure_operational instead.
    import sys
    reset = sys.stdin.isatty() and input(
        'Pulihkan sandi awal akun operasional di salinan kerja? Ketik PULIHKAN; Enter hanya memeriksa: '
    ).strip() == 'PULIHKAN'
    # An absent snapshot is normal on demo-only PCs. A damaged snapshot or
    # partially initialized local DB must never be replaced by demo fixtures.
    # Recovery is for existing WORK only. It never seeds a demo on a research PC.
    modes = [(key, mode) for key, mode in (('research', 'research'), ('latihan-v2', 'demo'))
             if local(state / key).exists()]
    if not modes:
        print('Belum ada salinan kerja. Jalankan npm run dev (penelitian) atau npm run demo (latihan).')
        return
    if any(mode == 'research' for _, mode in modes) and not check_research():
        raise ValueError('Snapshot untuk salinan kerja riset tidak tersedia.')
    existing = {key: ready(local(state / key)) for key, _ in modes}
    targets = {key: database_path(state / key) for key, _ in modes}
    # Back up existing working databases before initializing ANY missing mode.
    def backup(keys):
        sources = {key: targets[key] for key in keys}
        if sources:
            path = backup_site_databases(state, sources)
            print('Backup sebelum perubahan akun:', path, flush=True)
    backup(key for key in targets if existing[key])
    sites = {key: loopback_site(mode, state) for key, mode in modes}
    backup(key for key in targets if not existing[key])
    for key, _ in modes:
        site = sites[key]
        _provision(site, targets[key], backup=False)
        if reset:
            recover_defaults(site, targets[key])
        print(f'{key}: pemeriksaan akun lokal selesai.', flush=True)
