"""Backup tests use only SQLite files constructed under pytest's temporary directory."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import stat

import pytest

from scripts import desktop
from scripts.account_backup import backup_site_databases


def make_db(state, label):
    directory = state / label
    directory.mkdir(mode=0o700, parents=True)
    db = directory / 'web.sqlite3'
    with closing(sqlite3.connect(db)) as con, con:
        con.execute('CREATE TABLE example(value TEXT)')
        con.execute('INSERT INTO example VALUES (?)', (label,))
    return db


def rows(db):
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as con:
        return con.execute('SELECT value FROM example ORDER BY rowid').fetchall()


@pytest.mark.parametrize(('site', 'other'), [('research', 'latihan-v2'), ('latihan-v2', 'research')])
def test_optional_archive_snapshot(tmp_path, site, other):
    sources = {label: make_db(tmp_path, label) for label in (site, other)}
    archive = tmp_path / site / 'individual/individual.sqlite3'
    archive.parent.mkdir()
    absent = tmp_path / other / 'individual'
    if site == 'latihan-v2':
        absent.mkdir()  # missing file is fine whether or not its directory exists
    directory_existed = absent.exists()
    with closing(sqlite3.connect(archive)) as writer:
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('CREATE TABLE example(value TEXT)')
        writer.execute("INSERT INTO example VALUES ('archive only')")
        writer.commit()
        writer.execute("INSERT INTO example VALUES ('uncommitted')")
        out = backup_site_databases(tmp_path, sources)
        assert rows(out / (site + '.individual.sqlite3')) == [('archive only',)]
    assert {p.name for p in out.iterdir()} == {
        'research.sqlite3', site + '.individual.sqlite3', 'latihan-v2.sqlite3'}
    assert absent.exists() == directory_existed
    assert not (absent / 'individual.sqlite3').exists()


def test_backup_family_includes_committed_wal_but_not_uncommitted_rows(tmp_path):
    state = tmp_path / 'private #50%'
    sources = {label: make_db(state, label) for label in ('research', 'latihan-v2')}
    with closing(sqlite3.connect(sources['research'])) as writer:
        assert writer.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute("INSERT INTO example VALUES ('committed')")
        writer.commit()
        writer.execute("INSERT INTO example VALUES ('pending')")
        backup = backup_site_databases(state, sources)
        assert backup.parent == state / 'account-backups'
        assert {p.name for p in backup.iterdir()} == {'research.sqlite3', 'latihan-v2.sqlite3'}
        assert rows(backup / 'research.sqlite3') == [('research',), ('committed',)]
        assert rows(backup / 'latihan-v2.sqlite3') == [('latihan-v2',)]
        writer.commit()
    second = backup_site_databases(state, {'research': sources['research']})
    assert second != backup
    assert rows(second / 'research.sqlite3') == [('research',), ('committed',), ('pending',)]
    assert rows(backup / 'research.sqlite3') == [('research',), ('committed',)]


@pytest.mark.parametrize('case', ['empty', 'unknown', 'traversal', 'other-site', 'external',
                                  'relative', 'dotdot', 'missing', 'directory', 'empty-file'])
def test_refuses_invalid_sources_without_creating_an_output(tmp_path, case):
    state = tmp_path / 'state'
    db = make_db(state, 'research')
    external = make_db(tmp_path / 'another state', 'research')
    before = external.read_bytes()
    label = {'unknown': 'demo', 'traversal': '../research', 'other-site': 'latihan-v2'}.get(case, 'research')
    path = {'relative': Path('research/web.sqlite3'), 'external': external,
            'dotdot': db.parent / '..' / 'research/web.sqlite3'}.get(case, db)
    if case in ('missing', 'directory', 'empty-file'):
        db.unlink()
        if case == 'directory':
            db.mkdir()
        elif case == 'empty-file':
            db.touch()
    with pytest.raises((ValueError, OSError)):
        backup_site_databases(state, {} if case == 'empty' else {label: path})
    assert not (state / 'account-backups').exists()
    assert external.read_bytes() == before
    if case == 'missing':
        assert not db.exists()


@pytest.mark.parametrize('which', ['web', 'archive'])
@pytest.mark.parametrize('suffix', ['', '-wal', '-shm', '-journal'])
def test_rejects_hardlink_anywhere_in_either_sqlite_family(tmp_path, which, suffix):
    db = make_db(tmp_path, 'research')
    candidate = db
    if which == 'archive':
        candidate = db.parent / 'individual/individual.sqlite3'
        candidate.parent.mkdir()
        candidate.write_bytes(db.read_bytes())
    linked = candidate.with_name(candidate.name + suffix)
    linked.unlink(missing_ok=True)
    other = tmp_path / 'unrelated'
    other.write_bytes(b'untouched')
    os.link(other, linked)
    with pytest.raises(ValueError):
        backup_site_databases(tmp_path, {'research': db})
    assert other.read_bytes() == b'untouched'
    assert not (tmp_path / 'account-backups').exists()


@pytest.mark.parametrize('location', ['state', 'site', 'individual', 'account-backups'])
def test_rejects_redirected_directories(tmp_path, location):
    state = tmp_path / 'state'
    db = make_db(state, 'research')
    target = tmp_path / 'target'
    link = {'state': state, 'site': db.parent, 'individual': db.parent / 'individual',
            'account-backups': state / 'account-backups'}[location]
    if link.exists():
        link.rename(target)
    else:
        target.mkdir()
    if os.name == 'nt':
        from _winapi import CreateJunction
        CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    original = {p.relative_to(target) for p in target.rglob('*')}
    with pytest.raises(ValueError):
        backup_site_databases(state, {'research': db})
    assert {p.relative_to(target) for p in target.rglob('*')} == original


@pytest.mark.parametrize('location', ['checkout', 'checkout-child', 'checkout-ancestor', 'other-checkout'])
def test_state_must_be_outside_a_checkout(tmp_path, monkeypatch, location):
    repo = tmp_path / 'checkout'
    repo.mkdir()
    monkeypatch.setattr(desktop, 'ROOT', repo)
    state = {'checkout': repo, 'checkout-child': repo / 'state', 'checkout-ancestor': tmp_path,
             'other-checkout': tmp_path / 'foreign/state'}[location]
    db = make_db(state, 'research')
    if location == 'other-checkout':
        (state.parent / '.git').touch()  # linked worktree marker, not necessarily a directory
    with pytest.raises(ValueError):
        backup_site_databases(state, {'research': db})
    assert not (state / 'account-backups').exists()


def test_integrity_failure_removes_only_failed_run_and_preserves_sources(tmp_path):
    db = make_db(tmp_path, 'research')
    sources = {'research': db}
    old = backup_site_databases(tmp_path, sources)
    original = (old / 'research.sqlite3').read_bytes()
    archive = db.parent / 'individual/individual.sqlite3'
    archive.parent.mkdir()
    with closing(sqlite3.connect(archive)) as con, con:
        con.execute('CREATE TABLE flags(n CHECK(n >= 0))')
        con.execute('PRAGMA ignore_check_constraints=ON')
        con.execute('INSERT INTO flags VALUES (-1)')
    before = {p: p.read_bytes() for p in (db, archive)}
    with pytest.raises(ValueError, match='integrity_check'):
        backup_site_databases(tmp_path, sources)
    assert set(old.parent.iterdir()) == {old}
    assert (old / 'research.sqlite3').read_bytes() == original
    assert all(p.read_bytes() == data for p, data in before.items())


def test_reads_database_in_readonly_mode_and_preserves_main_file_and_wal(tmp_path, monkeypatch):
    db = make_db(tmp_path, 'research')
    wal = db.with_name('web.sqlite3-wal')
    connect = sqlite3.connect
    source_opens = []

    def checked_connect(path, **kwargs):
        if path == db.as_uri() + '?mode=ro' and kwargs.get('uri'):
            source_opens.append(path)
        return connect(path, **kwargs)

    with closing(connect(db)) as writer:
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute("INSERT INTO example VALUES ('in WAL')")
        writer.commit()
        before = db.read_bytes(), wal.read_bytes()
        monkeypatch.setattr(sqlite3, 'connect', checked_connect)
        out = backup_site_databases(tmp_path, {'research': db})
        assert source_opens == [db.as_uri() + '?mode=ro']
        assert (db.read_bytes(), wal.read_bytes()) == before
        assert rows(out / 'research.sqlite3') == [('research',), ('in WAL',)]


@pytest.mark.parametrize('nested', ['research', 'research/individual', 'account-backups'])
def test_no_nested_checkout_is_used(tmp_path, nested):
    db = make_db(tmp_path, 'research')
    directory = tmp_path / nested
    directory.mkdir(exist_ok=True)
    (directory / '.git').touch()
    if nested.endswith('/individual'):
        (directory / 'individual.sqlite3').write_bytes(db.read_bytes())
    before = set(tmp_path.rglob('*'))
    with pytest.raises(ValueError):
        backup_site_databases(tmp_path, {'research': db})
    assert set(tmp_path.rglob('*')) == before


def test_private_creation_mode(tmp_path, monkeypatch):
    db = make_db(tmp_path, 'research')
    modes = {}
    real_mkdir = os.mkdir

    def record_mkdir(path, mode=0o777, **kwargs):
        modes[Path(path)] = mode
        return real_mkdir(path, mode, **kwargs)

    monkeypatch.setattr(os, 'mkdir', record_mkdir)
    out = backup_site_databases(tmp_path, {'research': db})
    # On Windows (the desktop's Python 3.13+), 0700 requests a private ACL.
    assert modes[out.parent] == modes[out] == 0o700
    if os.name != 'nt':
        assert stat.S_IMODE(out.stat().st_mode) == 0o700
        assert not (out / 'research.sqlite3').stat().st_mode & 0o077
