"""Exercise cmd.exe dispatch from a different working directory without installing in pytest."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHERS = {'SETUP.bat': 'setup', 'RUN_WEBSITE.bat': 'start',
             'RUN_DEMO.bat': 'demo', 'RUN_TESTS.bat': 'test', 'DOCTOR.bat': 'doctor',
             'IZIN_INDIVIDUAL.bat': 'doctor', 'SETUP_ACCOUNTS.bat': 'setup-accounts'}


@pytest.mark.skipif(os.name != 'nt', reason='requires cmd.exe')
@pytest.mark.parametrize('name,expected', LAUNCHERS.items())
def test_batch_dispatch(tmp_path, name, expected):
    project = tmp_path / 'local copy with spaces & punctuation!'
    (project / 'scripts').mkdir(parents=True)
    for bat in LAUNCHERS:
        assert (ROOT / bat).is_file(), 'Missing desktop launcher'
        shutil.copyfile(ROOT / bat, project / bat)
    # Probe the actual batch/CLI boundary, including propagation of nonzero exits.
    (project / 'scripts/npm-launcher.cjs').write_text(
        'const assert = require("node:assert/strict");\n'
        'assert.deepEqual(process.argv.slice(2), [process.env.EXPECTED_MODE]);\n'
        'console.log("BATCH_OK");process.exitCode=7;\n')
    env = dict(os.environ, BEASISWA_NONINTERACTIVE='1', EXPECTED_MODE=expected)
    call = subprocess.run(f'cmd.exe /d /s /c ""{project / name}""', cwd=tmp_path,
                          env=env, capture_output=True, timeout=30)
    assert b'BATCH_OK' in call.stdout and call.returncode == 7


def test_runtime_rejects_foreign_environment_before_execution(tmp_path):
    from importlib.util import find_spec
    assert find_spec('scripts.desktop_runtime'), 'No desktop runtime manager'
    from scripts import desktop_runtime as r
    state = tmp_path / 'state'; state.mkdir()
    foreign = tmp_path / 'foreign'; foreign.mkdir()
    marker = state / 'runtime-v1.json'
    marker.write_text('["../foreign"]')
    assert r.existing_runtime(state, ROOT / 'requirements-win-py313.lock') is None
    assert foreign.exists()


@pytest.mark.skipif(os.name != 'nt' or sys.version_info[:3] != (3, 13, 15), reason='requires the desktop Python on Windows')
def test_npm_runtime_rejects_metadata_without_modules(tmp_path):
    from scripts import desktop_runtime as r

    base = tmp_path / 'venv'; lock = ROOT / 'requirements-win-py313.lock'
    subprocess.run([sys.executable, '-I', '-B', '-m', 'venv', '--without-pip', base], check=True)
    site = base / 'Lib' / 'site-packages'
    # A damaged install may retain all wheel metadata but no importable code.
    for line in lock.read_text('ascii').splitlines():
        if line and not line.startswith('#'):
            name, version = line.split()[0].split('==')
            info = site / f"{name.replace('-', '_')}-{version}.dist-info"
            info.mkdir()
            (info / 'METADATA').write_text(f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n', encoding='ascii')
    with pytest.raises(subprocess.CalledProcessError):
        r.locked_python(base / 'Scripts/python.exe', lock, '3.13.15')


def test_test_tree_omits_data_and_environment(tmp_path):
    from importlib.util import find_spec
    assert find_spec('scripts.desktop_runtime')
    from scripts import desktop_runtime as r
    src = tmp_path / 'checkout'; copy = tmp_path / 'copy'
    src.mkdir(); copy.mkdir()
    for name in ('instance/research-v2/web.sqlite3', 'private/note.txt', '.venv/Scripts/python.exe',
                 'scripts/notes.csv', '.env', 'app/__pycache__/views.pyc', 'tests/test_safe.py'):
        path = src / name; path.parent.mkdir(parents=True, exist_ok=True); path.touch()
    r.test_tree(src, copy)
    assert [p.relative_to(copy).as_posix() for p in copy.rglob('*') if p.is_file()] == ['tests/test_safe.py']


def test_runner_scratch_is_not_inside_simulated_checkout(tmp_path, monkeypatch):
    from scripts import desktop_runtime as r
    def fake_run(args, *, cwd, env):
        from types import SimpleNamespace
        assert not Path(env['TEMP']).is_relative_to(cwd)
        assert Path(env['TEMP']).is_relative_to(tmp_path)
        assert '-B' in args and 'no:cacheprovider' in args
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(r.subprocess, 'run', fake_run)
    assert r.run_tests(sys.executable, tmp_path) == 0
