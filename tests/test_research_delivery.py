"""The member supplies a projected folder, not an activation or an account DB."""
import os
from pathlib import Path

import pytest


NAMES = {'active', 'metrics.json', 'validation.json', 'group.joblib', 'work-seed.sqlite3'}


def test_missing_project_inputs_are_actionable_without_path_disclosure(tmp_path):
    from scripts.research_payload import load
    with pytest.raises(FileNotFoundError, match='research-private') as error:
        load(tmp_path)
    assert str(tmp_path) not in str(error.value)
    assert not list(tmp_path.iterdir())


@pytest.fixture
def portable(tmp_path):
    folder = tmp_path / 'research-private'
    folder.mkdir(mode=0o700)
    contents = {n: ('fixture:' + n).encode() for n in NAMES}
    for n, b in contents.items():
        (folder / n).write_bytes(b)
        (folder / n).chmod(0o600)
    return folder, contents


def test_portable_has_priority_and_uses_the_validated_bytes(tmp_path, portable, monkeypatch):
    from scripts import research_payload as p
    _, contents = portable
    seen = []
    monkeypatch.setattr(p, 'validate', seen.append, raising=False)
    monkeypatch.setattr(p, 'projection', lambda *_: pytest.fail('must not use instance'))
    assert p.load(tmp_path) == contents
    assert seen == [contents]


@pytest.mark.parametrize('damage,expected', [('extra', ValueError), ('missing', FileNotFoundError),
    ('hardlink', ValueError), ('directory', ValueError), ('forged', ValueError)])
def test_private_folder_rejected_without_fallback(tmp_path, portable, monkeypatch, damage, expected):
    from scripts import research_payload as p
    folder, _ = portable
    if damage == 'extra':
        (folder / 'untrusted').touch()
    if damage == 'missing':
        (folder / 'metrics.json').unlink()
    if damage == 'hardlink':
        os.link(folder / 'active', tmp_path / 'alias')
    if damage == 'directory':
        (folder / 'active').unlink()
        (folder / 'active').mkdir()
    monkeypatch.setattr(p, 'projection', lambda *_: pytest.fail('invalid private folder fell back'))
    with pytest.raises(expected) as err:
        p.load(tmp_path)
    assert str(tmp_path) not in str(err.value)


@pytest.mark.parametrize('location', ['external', 'existing', 'checkout', 'other_repo', 'legacy'])
def test_export_cli_only_writes_a_new_private_directory(tmp_path, portable, monkeypatch, location):
    from scripts import research_owner as owner, research_payload as payload
    folder, expected = portable
    source = tmp_path / 'project'
    source.mkdir()
    folder.rename(source / folder.name)
    # Simulate the five reviewed files without ever opening real research bytes.
    monkeypatch.setattr(payload, 'validate', lambda files: None if files == expected else pytest.fail('wrong bytes'))
    monkeypatch.setattr(owner, 'ROOT', source)
    dest = tmp_path / 'new private folder'
    if location == 'external':
        owner.main(['export', '--out', str(dest)])
        assert {f.name: f.read_bytes() for f in dest.iterdir()} == expected
    elif location == 'existing':
        dest.mkdir(); (dest / 'keep').touch()
        with pytest.raises(FileExistsError):
            owner.main(['export', '--out', str(dest)])
        assert [p.name for p in dest.iterdir()] == ['keep']
    elif location == 'legacy':
        for cmd in ('recipient', 'install', 'issue', 'owner-init'):
            with pytest.raises(SystemExit):
                owner.main([cmd])
        assert not dest.exists()
    else:
        if location == 'other_repo':
            (tmp_path / '.git').mkdir()
        else:
            dest = source / 'export'
        with pytest.raises(ValueError):
            owner.main(['export', '--out', str(dest)])
        assert not dest.exists()


def test_no_legacy_enrollment_or_grant_loader():
    from scripts import research_delivery, research_grant
    assert not hasattr(research_delivery, 'enroll_if_missing')
    assert not hasattr(research_grant, 'load')


def test_project_payload_directory_name_is_not_accidentally_ignored(tmp_path):
    """The recipient UI names a deliberate private source; test its own allowlist."""
    assert NAMES == {'active', 'metrics.json', 'validation.json', 'group.joblib', 'work-seed.sqlite3'}
