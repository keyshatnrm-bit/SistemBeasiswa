"""Salinan QA hanya memuat inventaris source yang ditinjau, bukan seluruh checkout."""
import hashlib

import pytest


def inventory(root, items):
    manifest = root / 'inventory.sha256'
    manifest.write_text(''.join(f'{digest}  {path}\n' for digest, path in items), encoding='utf-8')
    return manifest


def test_only_listed_files_in_fresh_copy(tmp_path):
    from scripts.clean_source import copy_reviewed
    root = tmp_path / 'source'; root.mkdir()
    (root / 'package.json').write_bytes(b'{}\r\n')
    (root / 'private').mkdir(); (root / 'private' / 'ignored').touch()
    digest = hashlib.sha256(b'{}\n').hexdigest()
    output = tmp_path / 'new checkout with spaces'
    assert copy_reviewed(root, output, inventory(root, [(digest, 'package.json')])) == 1
    assert sorted(p.name for p in output.iterdir()) == ['package.json']
    assert (output / 'package.json').read_bytes() == b'{}\r\n'
    with pytest.raises(FileExistsError):
        copy_reviewed(root, output, inventory(root, [(digest, 'package.json')]))


@pytest.mark.parametrize('path', ['../outside', 'instance/research-v2/web.sqlite3', '.env',
                                  'app/../private/note.py', 'app/source.py:ads', 'C:/abc.py',
                                  'scripts/notes.csv', 'tests/__pycache__/notes.py', 'app/NUL.py'])
def test_never_copy_unsafe_path(tmp_path, path):
    from scripts.clean_source import copy_reviewed
    root = tmp_path / 'source'; root.mkdir()
    output = tmp_path / 'destination'
    with pytest.raises(ValueError):
        copy_reviewed(root, output, inventory(root, [('0'*64, path)]))
    assert not output.exists()


def test_hash_change_fails_without_creating_output(tmp_path):
    from scripts.clean_source import copy_reviewed
    root = tmp_path / 'source'; root.mkdir(); (root / 'package.json').write_text('{}')
    with pytest.raises(ValueError, match='checksum'):
        copy_reviewed(root, tmp_path / 'clean', inventory(root, [('a'*64, 'package.json')]))
    assert not (tmp_path / 'clean').exists()
