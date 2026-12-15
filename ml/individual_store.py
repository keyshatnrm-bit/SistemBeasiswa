"""Arsip lokal per instalasi. Tidak ada nama file dari URL atau form.

Operator menyiapkan direktori khusus di luar repositori, dengan ACL privat
(hanya akun proses). Bukan penyimpanan untuk unggahan atau paket dari luar.
"""
from contextlib import closing, contextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4


class StorageError(Exception):
    pass


_SCHEMA = '''CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, created TEXT NOT NULL,
    sheet TEXT NOT NULL, aggregate TEXT NOT NULL)'''
_REPO = Path(__file__).resolve().parents[1]


def _reject_link(path):
    try:
        meta = path.lstat()
    except FileNotFoundError:
        return
    if (stat.S_ISLNK(meta.st_mode) or getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not stat.S_ISDIR(meta.st_mode) and (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1))):
        raise StorageError


class Archive:
    def __init__(self, directory):
        if not isinstance(directory, (Path, str)) or not directory:
            raise StorageError
        root = Path(directory)
        if not root.is_absolute() or '..' in root.parts or root.is_relative_to(_REPO) or _REPO.is_relative_to(root):
            raise StorageError
        for part in (*root.parents, root):
            _reject_link(part)
        self.root = root
        self.path = root / 'individual.sqlite3'

    @contextmanager
    def _open(self, write=False):
        if write:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for suffix in ('', '-journal', '-wal', '-shm'):
            _reject_link(self.path.with_name(self.path.name + suffix))
        if not write and not self.path.exists():
            yield None
            return
        uri = self.path.as_uri() + ('?mode=rwc' if write else '?mode=ro')
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as cn, cn:
            cn.execute('PRAGMA trusted_schema=OFF')
            if write:
                cn.execute('PRAGMA secure_delete=ON')
            cn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            marker, = cn.execute('PRAGMA application_id').fetchone()
            if marker == 0 and not cn.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
                if not write:
                    # Inisialisasi pertama belum terbit.
                    yield None
                    return
                cn.execute(_SCHEMA)
                cn.execute('CREATE INDEX by_owner ON runs(owner, created DESC)')
                cn.execute('PRAGMA application_id=0x49575031')  # IWP1
            elif marker != 0x49575031:
                raise StorageError  # bukan arsip kita; tidak mengadopsi atau mengubahnya
            yield cn

    def save(self, owner, sheet, aggregate):
        ident = uuid4()
        with self._open(write=True) as cn:
            if cn is None:
                raise StorageError
            cn.execute('INSERT INTO runs VALUES (?,?,?,?,?)', (
                str(ident), owner, datetime.now(UTC).isoformat(timespec='seconds'),
                json.dumps(sheet, allow_nan=False), json.dumps(aggregate, allow_nan=False)))
        return ident

    def history(self, owner):
        with self._open() as cn:
            if cn is None:
                return []
            return cn.execute('SELECT id, created FROM runs WHERE owner=? ORDER BY created DESC, rowid DESC',
                              (owner,)).fetchall()

    def fetch(self, owner, ident, part):
        # Tiap pembacaan menerapkan kedua predikat; ekspor agregat bahkan tidak membaca lembar.
        query = {'sheet': 'SELECT sheet FROM runs WHERE owner=? AND id=?',
                 'aggregate': 'SELECT aggregate FROM runs WHERE owner=? AND id=?',
                 'both': 'SELECT sheet, aggregate FROM runs WHERE owner=? AND id=?'}[part]
        with self._open() as cn:
            row = cn.execute(query, (owner, str(ident))).fetchone() if cn is not None else None
        return tuple(json.loads(field) for field in row) if row is not None else None

    def purge_owner(self, owner):
        """Erase one deleted account's private runs and compact away stale pages."""
        with self._open(write=True) as cn:
            if cn is None:
                return
            cn.execute('DELETE FROM runs WHERE owner=?', (owner,))
        # secure_delete overwrites deleted payloads; VACUUM compacts earlier free pages.
        uri = self.path.as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as cn:
            cn.execute('PRAGMA trusted_schema=OFF')
            cn.execute('PRAGMA secure_delete=ON')
            cn.execute('VACUUM')
