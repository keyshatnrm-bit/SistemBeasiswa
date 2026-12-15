"""Desktop status never requires a real grant, an existing profile or a research DB."""
import pytest


@pytest.fixture
def profile(tmp_path, monkeypatch):
    from scripts import desktop
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'profile'))
    return desktop.state_for(desktop.ROOT, create=False)


def test_doctor_does_not_create_state_or_request_activation(profile, capsys, monkeypatch, tmp_path):
    from scripts import desktop
    project = tmp_path / 'checkout'; project.mkdir()
    monkeypatch.setattr(desktop, 'ROOT', project)
    assert desktop.main('doctor') == 0
    text = capsys.readouterr().out
    assert 'artefak tidak ditemukan' in text and 'WORK belum diinisialisasi' in text
    assert str(profile) not in text and not profile.parent.exists()


def test_startup_status_before_open_and_stable_secret(profile, monkeypatch, capsys):
    from scripts import desktop as d
    from app.store import Student, db
    import webbrowser
    import secrets
    monkeypatch.delenv('BEASISWA_NO_BROWSER', raising=False)
    monkeypatch.delenv('BEASISWA_NONINTERACTIVE', raising=False)
    monkeypatch.setenv('SECRET_KEY', 'not-an-install-secret')
    # A real change to WORK must be reflected, not the seeded demo constants.
    d.state_for(d.ROOT)
    site = d.loopback_site('demo', profile)
    secret = site.secret_key
    assert secret and secret != 'not-an-install-secret'
    with site.app_context():
        db.session.add(Student(code='PRIVATE-ROW')); db.session.commit()
        db.session.remove(); db.engine.dispose()
    assert secrets.compare_digest(secret, d.loopback_site('demo', profile).secret_key)
    actual_serve = d.serve
    def once(site, entry, *, opener, **kwargs):
        return actual_serve(site, entry, opener=opener, once=True)
    monkeypatch.setattr(d, 'serve', once)
    opened = []
    def observe(url):
        text = capsys.readouterr().out
        assert all(word in text for word in ('latihan-v2', 'alternatif=65', 'kriteria=5',
                   'penilaian=320', 'model=siap', 'evaluasi=4', 'individual=AKTIF'))
        assert 'PRIVATE-ROW' not in text and str(profile) not in text and url.split('#')[-1] not in text
        opened.append(True)
    monkeypatch.setattr(webbrowser, 'open', observe)
    assert d.main('demo') == 0 and opened
    assert d.main('doctor') == 0
    report = capsys.readouterr().out
    assert 'alternatif=65' in report and 'PRIVATE-ROW' not in report and str(profile) not in report


def test_malformed_package_does_not_echo_filenames(profile, tmp_path, monkeypatch, capsys):
    from scripts import desktop
    project = tmp_path / 'checkout'; project.mkdir()
    monkeypatch.setattr(desktop, 'ROOT', project)
    package = project / 'research-private'; package.mkdir()
    (package/'PRIVATE-CANARY').touch()
    assert desktop.cli(['doctor']) == 2
    report = capsys.readouterr()
    assert 'PRIVATE-CANARY' not in report.err and str(profile) not in report.err
    assert 'riset' in report.err and not (profile/'research').exists()


def test_secret_is_mode_scoped_and_corruption_is_not_overwritten(profile):
    from scripts.desktop import DesktopError, install_secret
    profile.mkdir(mode=0o700, parents=True)
    assert install_secret(profile, 'research') != install_secret(profile, 'demo')
    key = profile / 'session-secret-v1'; key.write_bytes(b'bad')
    with pytest.raises(DesktopError, match='Secret sesi'):
        install_secret(profile, 'demo')
    assert key.read_bytes() == b'bad'
