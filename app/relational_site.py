"""Factory untuk snapshot v2 terverifikasi atau DB v2 baru yang terpisah."""
import hashlib
import json
import os
from pathlib import Path
from . import create_app as base_factory


def _private_location(path, project, *, database=False):
    from scripts.portabilitas_riset import local
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('Gunakan salinan lokal di luar repository.')
    path = local(path).resolve()
    if path.is_relative_to(project) or (database and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError('Gunakan salinan SQLite tersendiri di luar repository.')
    return path


def create_app(*, working_db=None, local_accounts=False, individual_enabled=False, individual_dir=None):
    root=(Path(__file__).resolve().parents[1]/'instance').resolve()
    if working_db is None and (local_accounts or individual_enabled or individual_dir is not None):
        raise ValueError('Mode desktop hanya boleh memakai salinan kerja lokal.')
    if working_db is not None:
        working_db = _private_location(working_db, root.parent, database=True)
        if individual_dir is not None:
            individual_dir = _private_location(individual_dir, root.parent)
        if individual_enabled and individual_dir is None:
            raise ValueError('Tentukan tempat hasil individual yang terpisah.')
    mode='research-v2' if working_db is not None else os.environ.get('RELATIONAL_SNAPSHOT','research-v2')
    directory=(root/mode).resolve()
    if directory.parent != root: raise RuntimeError('Lokasi bukan subfolder langsung di instance/.')
    training=directory == (root/'latihan-v2').resolve()
    final=directory == (root/'research-v2').resolve()
    if training:
        directory.mkdir(parents=True, exist_ok=True)
        uri=os.environ.get('RELATIONAL_DATABASE_URL') or 'sqlite:///'+(directory/'web.sqlite3').as_posix()
    else:
        if not (directory/'migration.json').is_file() or not (directory/'web.sqlite3').is_file():
            raise RuntimeError('Snapshot relasional belum terverifikasi. Lihat README untuk migrasi ke folder baru.')
        uri='sqlite:///'+(directory/'web.sqlite3').as_posix()
    summary = directory/'summary.json' if not training else None
    extra = os.environ.get('VALIDATION_SNAPSHOT') or ('validasi-berikut' if final else None)
    if final and extra != 'validasi-berikut':
        raise RuntimeError('research-v2 hanya memakai validasi-berikut. Lepas VALIDATION_SNAPSHOT yang lama.')
    baseline_bytes = overlay_bytes = active_run = None
    if summary is not None and extra:
        overlay = (root/extra).resolve()
        if overlay.parent != root or overlay == directory:
            raise RuntimeError('Folder evaluasi lanjutan tidak sesuai.')
        try:
            overlay_summary = overlay/'summary.json'
            provenance_bytes = (overlay/'provenance.json').read_bytes()
            if not overlay_summary.is_file():
                raise ValueError('Ringkasan overlay tidak tersedia.')
            if final:
                from .research_summary import final_summary_for
                baseline_bytes = summary.read_bytes()
                overlay_bytes = overlay_summary.read_bytes()
                active_run = (directory/'models/active').read_text(encoding='ascii').strip()
                if final_summary_for(baseline_bytes, overlay_bytes, active_run, provenance_bytes) is None:
                    raise ValueError('Ringkasan akhir atau model kelompok tidak cocok.')
            else:
                meta = json.loads(provenance_bytes)
                if meta['baseline_summary_sha256'] != hashlib.sha256(summary.read_bytes()).hexdigest():
                    raise ValueError('Baseline tidak cocok.')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RuntimeError('Evaluasi lanjutan tidak lengkap atau berbeda baseline.') from exc
        summary = overlay_summary
    config = {'SCHEMA_RELATIONAL':True, 'SQLALCHEMY_DATABASE_URI':uri,
              'MODEL_DIR':str(directory/'models'), 'RESEARCH_SUMMARY':summary}
    if working_db is None:
        return base_factory(config)

    # Desktop research: one verified in-memory model; never unpickle from a
    # mutable path at request time. Account and prediction writes go to the copy.
    from io import BytesIO
    import joblib
    from sqlalchemy.engine import URL
    from scripts.portabilitas_riset import PINS, SIGNATURE, group
    from .research_summary import matching_json_bytes
    from .store import db, signature
    if baseline_bytes is None or overlay_bytes is None or active_run is None:
        raise ValueError('Salinan kerja wajib memakai snapshot final terverifikasi.')
    if matching_json_bytes(baseline_bytes, PINS['summary']) is None:
        raise ValueError('Baseline berbeda dari snapshot penelitian yang disetujui.')
    run, files = group(directory, PINS)
    if run != active_run:
        raise ValueError('Penunjuk model berubah saat pemeriksaan. Mulai ulang.')
    model_folder = Path('models', run)
    model = joblib.load(BytesIO(files[model_folder/'model.joblib']))
    if (model.get('cohort'), model.get('run_id'), model.get('parameter_signature')) != ('kelompok', run, SIGNATURE):
        raise ValueError('Model bukan model kelompok yang disetujui.')
    config.update(SQLALCHEMY_DATABASE_URI=URL.create('sqlite', database=str(working_db)),
                  SQLALCHEMY_ENGINE_OPTIONS={'hide_parameters':True}, LOCAL_ACCOUNT_MODE=local_accounts is True,
                  INDIVIDUAL_ENABLED=individual_enabled is True, INDIVIDUAL_DIR=individual_dir,
                  RESEARCH_DESKTOP=True, RESEARCH_SUMMARY=overlay_bytes,
                  PORTABLE_METRICS=files[model_folder/'metrics.json'])
    site = base_factory(config)
    with site.app_context():
        try:
            if signature() != SIGNATURE:
                raise ValueError('Konfigurasi kriteria salinan kerja berbeda dari model penelitian.')
        finally:
            db.session.remove(); db.engine.dispose()
    site.extensions['portable_group'] = (run, model)
    return site
