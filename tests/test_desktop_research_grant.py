"""Portable startup must not accept a different reference or fall back to demo."""
import pytest


def test_source_only_checkout_never_seeds_demo(tmp_path, monkeypatch):
    from scripts import desktop as d
    project = tmp_path / 'source'; project.mkdir()
    monkeypatch.setattr(d, 'ROOT', project)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path/'profile'))
    assert not d.check_research()
    with pytest.raises(d.DesktopError, match='research-private'):
        d.loopback_site('research', d.state_for(project))
    assert not (d.state_for(project)/'latihan-v2').exists()


def test_forged_or_unpinned_seed_never_creates_work(tmp_path):
    from scripts import research_bootstrap as b
    with pytest.raises(ValueError):
        b.validate({'work-seed.sqlite3':b'not sqlite', 'active':b'0'*32,
                    'metrics.json':b'{}','validation.json':b'{}','group.joblib':b'not a pickle'})
    assert not (tmp_path/'research').exists()
