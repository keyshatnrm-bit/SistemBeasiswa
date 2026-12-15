"""Private SQLite snapshots for the desktop account setup, without loading the app."""
from collections.abc import Mapping
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3
import tempfile

from scripts import desktop


_SITE_LABELS = frozenset({'research', 'latihan-v2'})


def _check_db(db, *, optional=False):
    # Don't resolve first: local() must see even dangling links in the family.
    desktop.local(db)
    if (db.parent / '.git').exists():
        raise ValueError('Backup source is inside a checkout.')
    present = db.is_file()
    for suffix in ('-wal', '-shm', '-journal'):
        sidecar = desktop.local(db.with_name(db.name + suffix))
        if sidecar.exists() and not (present and sidecar.is_file()):
            raise ValueError('Unexpected SQLite sidecar.')
    if optional and not db.exists():
        return False
    if not present or not db.stat().st_size:
        raise ValueError('Expected an existing initialized database.')
    return True


def _sources(state, sources):
    databases = {}
    for label, supplied in sources.items():
        if label not in _SITE_LABELS or supplied != state / label / 'web.sqlite3':
            raise ValueError('Unexpected account backup source.')
        web = state / label / 'web.sqlite3'
        _check_db(web)
        databases[label + '.sqlite3'] = web
        archive = web.parent / 'individual' / 'individual.sqlite3'
        if _check_db(archive, optional=True):
            databases[label + '.individual.sqlite3'] = archive
    return databases


def _snapshot(source, destination):
    # Never open an existing backup for write. The directory is private and new.
    destination.touch(mode=0o600, exist_ok=False)
    with (closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as reader,
          closing(sqlite3.connect(destination.as_uri() + '?mode=rw', uri=True)) as writer):
        # Pin a read snapshot first. A blocked read then raises after SQLite's
        # normal busy timeout rather than retrying forever inside backup().
        reader.execute('BEGIN')
        reader.execute('SELECT count(*) FROM sqlite_schema').fetchone()
        reader.backup(writer)
        # Leave a standalone file, even if the source is in WAL mode.
        writer.execute('PRAGMA journal_mode=DELETE').fetchone()
        if writer.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('Account backup failed SQLite integrity_check.')


def backup_site_databases(state: Path, sources: Mapping[str, Path]) -> Path:
    """Snapshot the selected sites in a new private state/account-backups run.

    Each selected web.sqlite3 becomes <label>.sqlite3; an existing adjacent
    individual/individual.sqlite3 becomes <label>.individual.sqlite3. SQLite
    snapshots are consistent per file, not transactional across databases.
    The caller supplies an existing private installation state and must not
    replace its directories or database paths during the operation.
    """
    state = desktop.local(state)
    canonical = state.resolve(strict=True)
    repo = desktop.ROOT.resolve(strict=True)
    if (not state.is_dir() or canonical.is_relative_to(repo) or repo.is_relative_to(canonical)
            or any((p / '.git').exists() for p in (canonical, *canonical.parents))):
        raise ValueError('Private state must be outside a checkout.')
    if not isinstance(sources, Mapping) or not sources:
        raise ValueError('No account backup sources.')
    databases = _sources(state, sources)
    root = desktop.local(state / 'account-backups')
    if (root / '.git').exists():
        raise ValueError('Backup destination is inside a checkout.')
    root.mkdir(mode=0o700, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-')
    run = Path(tempfile.mkdtemp(dir=root, prefix=stamp))  # exclusive mkdir, mode 0700
    try:
        for filename, db in databases.items():
            _check_db(db)  # earlier snapshots may have taken time
            _snapshot(db, run / filename)
    except BaseException:
        shutil.rmtree(run)
        raise
    return run
