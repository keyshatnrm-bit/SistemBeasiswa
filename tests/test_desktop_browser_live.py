"""Bounded browser check using only a synthetic site and an empty Chrome profile."""
import os
from pathlib import Path
import subprocess
import tempfile

import pytest


def test_chrome_opens_loopback_login(monkeypatch):
    if os.name != 'nt':
        pytest.skip('Windows desktop smoke test')
    chrome = Path(os.environ['ProgramFiles']) / 'Google/Chrome/Application/chrome.exe'
    if not chrome.is_file():
        pytest.skip('No installed Chrome; do not download a browser')
    # Chromium may exit 0 without rendering under deeply nested pytest/WORK paths.
    # Allocate a new private profile, never an existing browser or application profile.
    with tempfile.TemporaryDirectory(prefix='desktop-qa-', dir=os.environ['LOCALAPPDATA']) as fresh:
        _check(chrome, Path(fresh), monkeypatch)


def _check(chrome, tmp_path, monkeypatch):
    from scripts.desktop import ROOT, loopback_site, serve, state_for
    from scripts.desktop_accounts import ensure_operational
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path/'local'))
    state = state_for(ROOT)
    site = loopback_site('demo', state)
    ensure_operational(site)

    observed = []
    def open_local(uri):
        if not uri.startswith('http://127.0.0.1:') or not uri.endswith('/login'):
            return False
        args = [str(chrome), '--headless=new', '--disable-gpu', '--no-first-run', '--disable-sync',
                '--disable-background-networking', '--disable-component-update', '--disable-extensions',
                '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
                '--no-proxy-server', '--user-data-dir=' + str(tmp_path / 'browser'),
                '--virtual-time-budget=5000', '--dump-dom', uri]
        env = dict(os.environ, TEMP=str(tmp_path), TMP=str(tmp_path), TMPDIR=str(tmp_path))
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=40, env=env)
        observed.append((result.returncode, len(result.stdout), all(field in result.stdout for field in
                        (b'name="username"', b'name="password"', b'name="csrf_token"')),
                        [tag for tag in ('ERR_FILE_NOT_FOUND', 'ERR_NAME_NOT_RESOLVED', 'Desktop lokal',
                         'desktop ditolak', 'ERR_ACCESS_DENIED') if tag.encode() in result.stdout]))
        return True

    from app.store import db
    try:
        serve(site, '/login', opener=open_local, once=True)
    finally:
        with site.app_context():
            db.session.remove()
            db.engine.dispose()
    assert observed and observed[0][0] == 0 and observed[0][2], observed
    assert not list(state.glob('buka-*'))
