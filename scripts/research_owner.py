"""Export the verified five-file payload to a NEW local private directory, never to Git."""
import argparse
from pathlib import Path
import tempfile

from scripts.desktop import ROOT, local
from scripts.private_files import private_acl
from scripts import research_payload


def export(project, destination):
    project = local(project)
    dest = local(destination)
    if dest.is_relative_to(project) or any((p / '.git').exists() for p in (dest, *dest.parents)):
        raise ValueError('Gunakan lokasi privat di luar semua checkout.')
    if dest.exists():
        raise FileExistsError('Tujuan sudah ada; tidak ditimpa.')
    private_acl(dest.parent)
    files = research_payload.load(project)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / 'payload'
        stage.mkdir(mode=0o700)
        private_acl(stage)
        paths = [stage / name for name in research_payload.FILES]
        for path in paths:
            path.touch(mode=0o600, exist_ok=False)
        private_acl(*paths)
        for path in paths:
            local(path).write_bytes(files[path.name])
        stage.rename(dest)  # private_acl is Windows-only; rename cannot replace a winner.


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('export', help='Ekspor lima berkas terverifikasi, tanpa aktivasi.')
    command.add_argument('--out', type=Path, required=True, help='Direktori privat baru di luar checkout.')
    args = parser.parse_args(argv)
    export(ROOT, args.out)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError):
        raise SystemExit('Ekspor gagal. Periksa snapshot, versi, ACL dan tujuan privat baru.') from None
