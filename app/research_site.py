"""Local-only factory for the completed survey snapshot, separate from development DB."""
import os
from pathlib import Path
from . import create_app as base_factory


def create_app():
    root = Path(__file__).resolve().parents[1] / 'instance'
    name = os.environ.get('RESEARCH_SNAPSHOT', 'research')
    directory = (root / name).resolve()
    if not directory.is_relative_to(root) or not (directory / 'summary.json').is_file() or not (directory / 'web.sqlite3').is_file():
        raise RuntimeError('Snapshot penelitian lengkap tidak ditemukan. Periksa nama di instance/ atau jalankan python -m ml.research.')
    return base_factory({'SQLALCHEMY_DATABASE_URI': 'sqlite:///' + (directory / 'web.sqlite3').as_posix(),
                         'MODEL_DIR': str(directory / 'models'), 'RESEARCH_SUMMARY': directory / 'summary.json'})
