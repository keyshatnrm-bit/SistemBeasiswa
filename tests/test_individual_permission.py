"""A local feature, never enabled for remote requests or by an environment flag."""
import pytest


@pytest.mark.parametrize('setting', [None, '0', 'arbitrary'])
def test_local_individual_independent_of_old_environment(monkeypatch, setting):
    from app import create_app
    from app.individual import individual_available
    if setting is None:
        monkeypatch.delenv('BEASISWA_INDIVIDUAL_INSTALL', raising=False)
    else:
        monkeypatch.setenv('BEASISWA_INDIVIDUAL_INSTALL', setting)
    site = create_app(dict(LOCAL_ACCOUNT_MODE=True, RESEARCH_DESKTOP=True, INDIVIDUAL_ENABLED=True))
    with site.test_request_context('/', environ_base={'REMOTE_ADDR': '127.0.0.1'}):
        assert individual_available()
    with site.test_request_context('/', environ_base={'REMOTE_ADDR': '192.0.2.1'}):
        assert not individual_available()
