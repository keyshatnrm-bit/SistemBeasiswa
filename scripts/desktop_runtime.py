"""Manage a private Windows runtime, never the checkout or a global Python."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from uuid import uuid4

ROOT = Path(__file__).absolute().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
from scripts.desktop import local, state_for

LOCK = ROOT / 'requirements-win-py313.lock'
VERSION = '3.13.15'
MODES = {'research', 'tests', 'demo', 'setup', 'setup-accounts', 'doctor'}


class BootstrapError(Exception):
    """Displayable diagnostics only: no environment, URLs, or raw subprocess logs."""


def quiet(args, *, timeout=600, **kwargs):
    return subprocess.run(args, check=True, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          stdout=subprocess.PIPE, timeout=timeout, **kwargs)


def locked_python(exe, lock, expected_version=VERSION):
    check = """import sys, sysconfig, re, importlib.metadata as m
from pathlib import Path
folder = Path(sys.argv[1])
if not (sys.prefix != sys.base_prefix and Path(sys.prefix) == folder and
        sys.implementation.name == 'cpython' and sys.version_info[:3] == (3, 13, 15) and
        sys.version_info.releaselevel == 'final' and sysconfig.get_platform() == 'win-amd64'):
 raise ValueError('runtime identity')
for line in Path(sys.argv[2]).read_text('ascii').splitlines():
 if line and not line.startswith('#'):
  name, version = line.split()[0].split('=='); dist = m.distribution(name)
  if dist.version != version or not Path(dist.locate_file('')).resolve().is_relative_to(folder):
   raise ValueError('package mismatch')
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sklearn.neural_network import MLPClassifier
from sklearn.tree import DecisionTreeClassifier
from openpyxl import load_workbook
from cryptography.hazmat.bindings import _rust
import scipy.linalg, pandas, joblib, pymysql, dotenv, defusedxml, pytest
"""
    quiet([exe, '-I', '-B', '-c', check, exe.parents[1], lock], cwd=exe.parents[1])
    return exe


def existing_runtime(state, lock, expected_version=VERSION):
    marker = local(state / 'runtime-v1.json')
    if not marker.is_file():
        return None
    try:
        name = json.loads(marker.read_text('ascii'))
        if not isinstance(name, str) or not re.fullmatch('venv-[a-f0-9]{32}', name):
            return None
        base = local(state / name)
        if local(base / 'desktop-owner').read_text('utf-8') != str(state):
            return None
        cfg = dict(line.split(' = ', 1) for line in local(base / 'pyvenv.cfg').read_text('utf-8').splitlines() if ' = ' in line)
        if (cfg.get('include-system-site-packages', '').lower() != 'false'
                or Path(cfg.get('home', '')) != Path(sys.executable).parent):
            return None
        local(base / 'Lib/site-packages')
        return locked_python(local(base / 'Scripts/python.exe'), lock, expected_version)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def wheel_failure(stderr, lock):
    # pip can include proxy credentials, URLs and paths. Only emit a static
    # category plus the exact requirement from our lock, never from stderr.
    detail = (stderr or b'').lower()
    for needle, message in ((b'certificate_verify_failed', 'sertifikat TLS'),
                            (b'proxyerror', 'proxy'), (b'retrying', 'akses jaringan PyPI')):
        if needle in detail:
            return message
    if b'do not match the hashes' in detail:
        reason = 'SHA-256 wheel berbeda dari hash lock'
    elif b'no matching distribution' in detail:
        reason = 'versi atau wheel kompatibel tidak ditemukan di PyPI'
    else:
        return ''
    for line in lock.read_text('ascii').splitlines():
        pin = re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9._-]*==[0-9][A-Za-z0-9.!+_-]*) --hash=sha256:[a-fA-F0-9]{64}', line)
        if pin and re.search(rb'(?<![\w.-])' + re.escape(pin[1].lower().encode('ascii')) + rb'(?![\w.!+-])', detail):
            return f'{reason}: {pin[1]}'
    return reason


def prepare_wheels(lock, cache, download):
    """Publish complete locked wheels individually; keep them across failed installs."""
    cache = local(cache)
    cache.mkdir(mode=0o700, exist_ok=True)
    lines = [line for line in lock.read_text('ascii').splitlines() if line and not line.startswith('#')]
    if not lines:
        raise BootstrapError('Lock wheel kosong.')
    for index, line in enumerate(lines, 1):
        match = re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][A-Za-z0-9.!+_-]*) --hash=sha256:([0-9a-f]{64})', line)
        if not match:
            raise BootstrapError('Format lock wheel tidak dikenal.')
        name, version, digest = match.groups()
        pin = f'{name}=={version}'
        pattern = re.sub(r'[-_.]+', '_', name) + '-' + version + '-*.whl'

        def verified(path):
            with local(path).open('rb') as stream:
                return hashlib.file_digest(stream, 'sha256').hexdigest() == digest

        if any(verified(path) for path in cache.glob(pattern)):
            print(f'[{index}/{len(lines)}] {pin}: cache terverifikasi.', flush=True)
            continue
        print(f'[{index}/{len(lines)}] Mengunduh {pin} dari PyPI...', flush=True)
        try:
            with tempfile.TemporaryDirectory(dir=cache, prefix='unduh-') as tmp:
                stage = Path(tmp)
                download(line, stage)
                matches = list(stage.glob(pattern))
                if len(matches) != 1 or not verified(matches[0]):
                    raise BootstrapError(f'{pin}: berkas wheel atau SHA-256 tidak sesuai lock; instalasi dihentikan.')
                matches[0].replace(local(cache / matches[0].name))
        except subprocess.SubprocessError as exc:
            reason = ('batas waktu unduhan' if isinstance(exc, subprocess.TimeoutExpired) else
                      wheel_failure(getattr(exc, 'stderr', None), lock) or 'unduhan gagal')
            raise BootstrapError(f'{pin}: {reason}. Jalankan ulang untuk melanjutkan; wheel yang sudah terverifikasi tetap tersimpan.') from None
    return cache


def new_runtime(state, lock):
    base = local(state / ('venv-' + uuid4().hex))
    base.mkdir(mode=0o700)  # created exclusively; never repair/delete a preexisting venv
    exe = base / 'Scripts/python.exe'
    # Use the stdlib bundled pip wheel inside the NEW venv. Neither ensurepip's
    # subprocess nor a host pip should compile bytecode into the base interpreter.
    install = """import ensurepip, runpy, sys
with ensurepip._get_pip_whl_path_ctx() as wheel:
 sys.path.insert(0, str(wheel)); runpy.run_module('pip', run_name='__main__', alter_sys=True)
"""
    phase = 'venv'
    try:
        quiet([sys.executable, '-I', '-B', '-m', 'venv', '--without-pip', base], cwd=state)
        phase = 'instalasi wheel PyPI (TLS/jaringan, hash, ruang disk)'
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('PIP_')}
        env['PIP_CONFIG_FILE'] = os.devnull
        pip = [exe, '-I', '-B', '-c', install, '--isolated', '--disable-pip-version-check', '--no-cache-dir']
        common = ['--no-input', '--only-binary=:all:', '--require-hashes']

        def download(line, dest):
            request = dest / 'requirement.txt'
            request.write_text(line + '\n', encoding='ascii')
            # Socket timeout is per idle read; wall-clock timeout is per wheel, not for all 35.
            quiet([*pip, 'download', *common, '--no-deps', '--timeout', '45', '--retries', '2',
                   '--index-url', 'https://pypi.org/simple', '--dest', dest, '-r', request],
                  cwd=state, env=env, timeout=1200)

        cache = prepare_wheels(lock, state / ('wheels-' + hashlib.sha256(lock.read_bytes()).hexdigest()), download)
        phase = 'instalasi wheel lokal terverifikasi'
        print('Semua wheel siap. Memasang dari cache lokal (tanpa unduhan)...', flush=True)
        quiet([*pip, 'install', *common, '--no-compile', '--no-index', '--find-links', cache,
               '-r', lock], cwd=state, env=env)
        phase = 'verifikasi pin dan impor native'
        locked_python(exe, lock)
        (base / 'desktop-owner').write_text(str(state), encoding='utf-8')
        marker = local(state / 'runtime-v1.json')
        if marker.exists():
            shutil.copyfile(marker, state / ('old-runtime-' + uuid4().hex + '.json'))
        stage = local(state / ('pointer-' + uuid4().hex))
        with stage.open('x', encoding='ascii') as stream:
            json.dump(base.name, stream)
        stage.replace(marker)
    except (subprocess.SubprocessError, OSError) as exc:
        # Return the stage and a safe error classification, not pip output or proxy URLs.
        code = getattr(exc, 'returncode', None) or type(exc).__name__
        reason = wheel_failure(getattr(exc, 'stderr', None), lock) if phase.startswith('instalasi wheel') else ''
        suffix = f'; {reason}' if reason else ''
        raise BootstrapError(f'Gagal: {phase} ({code}{suffix}). Data lama tidak diubah.') from None
    finally:
        if not (base / 'desktop-owner').exists():
            shutil.rmtree(base, ignore_errors=True)
    return exe


def test_tree(project, dest):
    patterns = ('*.bat', 'requirements-win-py313.lock', 'requirements.txt', 'package.json',
                'scripts/*.cjs', 'tests/*.test.cjs', 'app/*.py', 'app/templates/**/*.html',
                'app/static/**/*.css', 'app/static/**/*.js', 'ml/*.py', 'scripts/*.py',
                'scripts/laporan/*.py', 'tests/test_*.py', 'database/*.py',
                'database/integrasi_v1.sql', 'database/tests/test_*.py')
    for pattern in patterns:
        for source in project.glob(pattern):
            if source.suffix == '.bat' and source.name not in (
                    'SETUP.bat', 'RUN_WEBSITE.bat', 'RUN_DEMO.bat', 'RUN_TESTS.bat', 'IZIN_INDIVIDUAL.bat', 'DOCTOR.bat', 'SETUP_ACCOUNTS.bat'):
                continue
            local(source)
            target = dest / source.relative_to(project)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copyfile(source, target)


def run_tests(python, state):
    # Tests may create instance/ or new files. The runner sees no live datasets.
    with tempfile.TemporaryDirectory(dir=state, prefix='test copy ') as tmp:
        copy = Path(tmp) / 'project'; copy.mkdir(mode=0o700); test_tree(ROOT, copy)
        temp = Path(tmp) / 'scratch'; temp.mkdir(mode=0o700)
        env = dict(os.environ, TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
                   PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONPATH='', PYTEST_ADDOPTS='')
        env.pop('UJI_MYSQLD', None)  # separate opt-in integration suite
        return subprocess.run([python, '-B', '-m', 'pytest', '-q', '--tb=line', '-p', 'no:cacheprovider',
                               'tests', 'database/tests'], cwd=copy, env=env).returncode


def main(mode, *, npm=False):
    if mode not in MODES or os.name != 'nt':
        raise BootstrapError('Gunakan launcher Windows.')
    if (sys.version_info[:3] != (3, 13, 15) or sys.version_info.releaselevel != 'final' or
            sys.implementation.name != 'cpython' or sysconfig.get_platform() != 'win-amd64' or sys.prefix != sys.base_prefix):
        raise BootstrapError('Perlu interpreter dasar CPython 3.13.15 Windows x64.')
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    for key in ('PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV', 'DATABASE_URL', 'SECRET_KEY', 'COOKIE_SECURE',
                'FLASK_DEBUG', 'FLASK_ENV', 'RELATIONAL_DATABASE_URL', 'RELATIONAL_SNAPSHOT', 'VALIDATION_SNAPSHOT'):
        os.environ.pop(key, None)
    state = state_for(ROOT, create=mode != 'doctor')
    python = existing_runtime(state, LOCK)
    if python is None:
        if mode == 'doctor':
            raise BootstrapError('Venv belum siap atau paket tidak cocok. Siapkan internet dan jalankan npm run dev; doctor tidak memasang runtime.')
        print('Menyiapkan venv privat dan wheel sesuai lock...', flush=True)
        python = new_runtime(state, LOCK)
    elif mode == 'doctor':
        print(f'CPython {VERSION} x64; venv, pin dan impor native cocok.', flush=True)
    if mode == 'tests':
        return run_tests(python, state)
    return subprocess.run([python, '-I', '-B', ROOT / 'scripts/desktop.py', mode], cwd=state).returncode


if __name__ == '__main__':
    try:
        args = sys.argv[2:]
        if len(sys.argv) < 2 or args not in ([], ['--npm']):
            raise BootstrapError('Argumen tidak dikenal.')
        raise SystemExit(main(sys.argv[1], npm=bool(args)))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except BootstrapError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
    except (OSError, ValueError) as exc:
        print(f'Periksa akses dan lokasi penyimpanan privat ({type(exc).__name__}). Data lama tidak dihapus.', file=sys.stderr)
        raise SystemExit(2)
