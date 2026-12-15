"""Desktop boundaries; only generated data and disposable local directories."""
import os
import sqlite3
from importlib.util import find_spec
from pathlib import Path

import pytest


def desktop():
    assert find_spec('scripts.desktop'), 'Desktop helper not installed'
    from scripts import desktop
    return desktop


def test_installation_scope(tmp_path, monkeypatch):
    d = desktop()
    project = tmp_path / 'a project'; project.mkdir()
    (project / 'scripts').mkdir()
    (project / 'scripts/desktop.py').touch()
    other = tmp_path / 'other project'; other.mkdir()
    (other / 'scripts').mkdir()
    (other / 'scripts/desktop.py').touch()
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'local app data'))
    state = d.state_for(project)
    assert state == d.state_for(project) == d.state_for(other)
    assert state.is_dir() and not state.is_relative_to(project)
    assert not (project / '.beasiswa-install-id').exists() and not (other / '.beasiswa-install-id').exists()
    monkeypatch.setenv('LOCALAPPDATA', str(project / 'do not create'))
    with pytest.raises(ValueError):
        d.state_for(project)
    assert not (project / 'do not create').exists()


def test_existing_work_survives_move_without_reading_checkout_identity(tmp_path, monkeypatch):
    d = desktop()
    profile = tmp_path/'profile'; home = profile/'BeasiswaDesktop'
    legacy = home/('1'*32); (legacy/'latihan-v2').mkdir(parents=True)
    (legacy/'latihan-v2/desktop-ready').write_text('latihan-v2')
    (legacy/'latihan-v2/web.sqlite3').touch()
    monkeypatch.setenv('LOCALAPPDATA', str(profile))
    checkout = tmp_path/'checkout'; checkout.mkdir()
    (checkout/'.beasiswa-install-id').write_text('obsolete')
    assert d.state_for(checkout, create=False) == legacy
    new = tmp_path/'new'; new.mkdir()
    assert d.state_for(new, create=False) == legacy


def test_research_copy_once_preserves_accounts_and_results(tmp_path, monkeypatch):
    import hashlib
    d = desktop()
    assert hasattr(d, 'research_db')
    source = tmp_path / 'source.sqlite3'
    with sqlite3.connect(source) as conn:
        conn.executescript("create table user(id); insert into user values(1); create table result(id); insert into result values(7)")
    conn.close()
    initial = source.read_bytes()
    monkeypatch.setattr(d, 'SOURCE_DB_SHA256', hashlib.sha256(initial).hexdigest())
    private = tmp_path / 'private'; private.mkdir()
    target = d.research_db(source, private)
    with sqlite3.connect(target) as conn:
        assert target.read_bytes() == initial
        assert conn.execute('select count(*) from user').fetchone() == (1,)
        assert conn.execute('select id from result').fetchone() == (7,)
        conn.execute('insert into user values(2)')
    conn.close()
    assert d.research_db(source, private) == target and source.read_bytes() == initial
    with sqlite3.connect(target) as conn:
        assert conn.execute('select id from user order by id').fetchall() == [(1,), (2,)]
    conn.close()
    source.write_bytes(initial + b'changed')
    fresh = tmp_path / 'fresh'; fresh.mkdir()
    with pytest.raises(ValueError):
        d.research_db(source, fresh)
    assert not (fresh / 'research').exists()


def test_research_rejects_linked_sidecar(tmp_path):
    d = desktop(); assert hasattr(d, 'database_path')
    other = tmp_path / 'original'; other.write_bytes(b'keep me')
    target = tmp_path / 'web.sqlite3'; target.touch()
    os.link(other, tmp_path / 'web.sqlite3-wal')
    with pytest.raises(ValueError):
        d.database_path(tmp_path)
    assert other.read_bytes() == b'keep me'


def test_demo_persists_accounts_and_synthetic_archive(tmp_path):
    d = desktop(); assert hasattr(d, 'loopback_site')
    from app.store import db, User, matrix, run_model
    def inspect(site, fresh):
        assert site.config['LOCAL_ACCOUNT_MODE'] and site.config['INDIVIDUAL_ENABLED']
        assert Path(site.config['INDIVIDUAL_DIR']).is_relative_to(tmp_path / 'latihan-v2')
        with site.app_context():
            codes, _ = matrix(); assert len(codes) == 64 and all(x.startswith('DEMO') for x in codes)
            assert run_model().query.count() == 1
            assert User.query.count() == (0 if fresh else 1)
            if fresh:
                user = User()
                user.username, user.role, user.password_hash = 'local-fixture', 'admin', 'not-a-password'
                db.session.add(user); db.session.commit()
            db.session.remove(); db.engine.dispose()
    inspect(d.loopback_site('demo', tmp_path), True)
    inspect(d.loopback_site('demo', tmp_path), False)
    assert not (tmp_path / 'research').exists()





def test_browser_only_after_own_entry_page_responds():
    from flask import Flask
    d = desktop(); assert hasattr(d, 'serve')
    app = Flask(__name__)
    urls = []
    with pytest.raises(RuntimeError):
        d.serve(app, '/setup', opener=urls.append, once=True)
    assert urls == []
    good = Flask(__name__)
    good.add_url_rule('/setup', view_func=lambda: 'ready')
    d.serve(good, '/setup', opener=urls.append, once=True)
    assert len(urls) == 1 and urls[0].startswith('http://127.0.0.1:') and urls[0].endswith('/setup')


def test_setup_accepts_absent_research_but_rejects_partial(tmp_path, monkeypatch):
    d = desktop(); assert hasattr(d, 'check_research')
    project = tmp_path / 'checkout'; project.mkdir()
    monkeypatch.setattr(d, 'ROOT', project)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'profile'))
    assert d.check_research() is False
    (project / 'research-private').mkdir()
    with pytest.raises(d.DesktopError):
        d.check_research()
