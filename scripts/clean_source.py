"""Maintenance: materialize only the reviewed text-source manifest in a NEW directory."""
import hashlib
from pathlib import Path
import re
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = 'docs/00-panduan/source-clean.sha256'
ROOT_FILES = {'.env.example', '.gitignore', 'package.json', 'package-lock.json', 'README.md',
              'requirements.txt', 'requirements-win-py313.lock'}
TREES = {'app', 'database', 'ml', 'scripts', 'tests', 'config'}
EXTENSIONS = {'.py', '.cjs', '.js', '.css', '.html', '.json', '.sql', '.lock', '.txt'}


def member(value):
    parts = value.split('/')
    if any(not re.fullmatch(r'[A-Za-z0-9_.-]+', x) or x in {'.', '..', '__pycache__'}
           or x.rstrip('. ') != x or re.fullmatch(r'(?:con|prn|aux|nul|(?:com|lpt)[1-9])(?:\..*)?', x, re.I)
           for x in parts):
        raise ValueError('Nama tidak sah dalam inventaris source.')
    path = Path(*parts)
    if value in ROOT_FILES or (len(parts) == 1 and re.fullmatch(r'[A-Z_]+\.bat', value)):
        return path
    if parts[0] in TREES and path.suffix in EXTENSIONS and all(not x.startswith('.') for x in parts):
        return path
    raise ValueError('Inventaris QA menerima kode dan konfigurasi nonrahasia saja.')


def reviewed_file(path):
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Link atau reparse point tidak boleh masuk clean copy.')
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4 * 1024 * 1024:
        raise ValueError('Bukan berkas tunggal dalam inventaris source.')
    return path.read_bytes()


def copy_reviewed(root, dest, manifest):
    root = Path(root).absolute(); dest = Path(dest).absolute()
    if dest.exists():
        raise FileExistsError('Gunakan direktori tujuan baru.')
    parent = dest.parent.resolve(strict=True)
    if parent.is_relative_to(root.resolve()) or parent != dest.parent:
        raise ValueError('Tempatkan clean copy di luar repository, tanpa link.')
    entries = {}
    for row in reviewed_file(Path(manifest).absolute()).decode('utf-8').splitlines():
        m = re.fullmatch(r'([a-f0-9]{64})  (.+)', row)
        if not m:
            raise ValueError('Format checksum inventaris tidak sesuai.')
        path = member(m[2]); key = path.as_posix().casefold()
        data = reviewed_file(root / path)
        if key in entries or hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest() != m[1]:
            raise ValueError(f'Path ganda atau checksum source tidak cocok: {path}')
        entries[key] = (path, data)
    if not entries:
        raise ValueError('Inventaris source kosong.')
    dest.mkdir(mode=0o700)
    for path, data in entries.values():
        target = dest / path
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open('xb') as out:
            out.write(data)
    return len(entries)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Maintenance QA: python scripts/clean_source.py <direktori-baru>')
    print('Berkas source QA:', copy_reviewed(ROOT, Path(sys.argv[1]), ROOT / MANIFEST))
