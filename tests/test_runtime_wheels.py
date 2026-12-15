"""Bootstrap retries must keep complete, hash-verified wheels outside a broken venv."""
import hashlib
import subprocess
import pytest
from scripts import desktop_runtime as runtime


def test_interrupted_install_keeps_verified_wheels_for_retry(tmp_path):
    cache = tmp_path / 'cache'
    lock = tmp_path / 'lock'
    data = {'first': b'first stable archive', 'second': b'second stable archive'}
    lock.write_text(''.join(f'{name}==1 --hash=sha256:{hashlib.sha256(raw).hexdigest()}\n' for name, raw in data.items()))
    calls = []
    def download(line, dest):
        name = line.split('==')[0]; calls.append(name)
        if calls.count('second') == 1 and name == 'second':
            (dest / 'partial.tmp').write_bytes(b'incomplete')
            raise subprocess.TimeoutExpired('download', 20)
        (dest / (name + '-1-py3-none-any.whl')).write_bytes(data[name])
    with pytest.raises(runtime.BootstrapError, match='second==1'):
        runtime.prepare_wheels(lock, cache, download)
    assert not list(cache.rglob('partial.tmp'))
    runtime.prepare_wheels(lock, cache, download)
    assert calls == ['first', 'second', 'second']
    runtime.prepare_wheels(lock, cache, lambda *_: pytest.fail('network used despite valid cache'))
    (cache / 'first-1-py3-none-any.whl').write_bytes(b'corrupt')
    runtime.prepare_wheels(lock, cache, download)
    assert calls[-1] == 'first'
    assert (cache / 'first-1-py3-none-any.whl').read_bytes() == data['first']


def test_unverified_download_never_enters_cache(tmp_path):
    lock = tmp_path / 'lock'; cache = tmp_path / 'cache'
    lock.write_text('fake==1 --hash=sha256:' + 'a'*64 + '\n')
    def download(_, dest):
        (dest / 'fake-1-py3-none-any.whl').write_bytes(b'not the locked wheel')
    with pytest.raises(runtime.BootstrapError, match='SHA-256'):
        runtime.prepare_wheels(lock, cache, download)
    assert not list(cache.rglob('*.whl'))
