"""Only load locally generated joblib bundles from the configured, trusted directory."""
import json
import os
import platform
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
import joblib
from flask import current_app
from .store import signature


def location():
    return Path(current_app.config['MODEL_DIR'])


def publish(bundle, report, cohort, activate=True):
    if current_app.config.get('OPTION_B_DRAFT') and not current_app.testing:
        raise ValueError('Opsi B belum disahkan; model penelitian tidak boleh diterbitkan.')
    if activate and cohort != 'kelompok':
        raise ValueError('Hanya model kelompok dapat diaktifkan untuk publik.')
    if 'portable_group' in current_app.extensions:
        raise ValueError('Model riset portabel hanya untuk inferensi.')
    root = location(); root.mkdir(parents=True, exist_ok=True)
    run = uuid4().hex
    directory = root / run; directory.mkdir()
    bundle = dict(bundle, parameter_signature=signature(bundle['specs']), cohort=cohort, run_id=run)
    joblib.dump(bundle, directory / 'model.joblib')
    (directory / 'metrics.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    if activate:
        with NamedTemporaryFile(mode='w', encoding='ascii', dir=root, delete=False) as temp:
            temp.write(run); name = temp.name
        os.replace(name, root / 'active')
    return run


def current_run():
    if 'portable_group' in current_app.extensions:
        return current_app.extensions['portable_group'][0]
    pointer = location() / 'active'
    if not pointer.is_file():
        return None
    return checked_id(pointer.read_text(encoding='ascii').strip())


def checked_id(run):
    if len(run) != 32 or any(ch not in '0123456789abcdef' for ch in run):
        raise ValueError('Referensi model tidak valid. Latih ulang dari sumber lokal.')
    return run


def active_bundle():
    run = current_run()
    if run is None:
        return None
    return compatible_bundle(run, 'kelompok')


def compatible_bundle(run, scope):
    checked_id(run)
    frozen = current_app.extensions.get('portable_group')
    if frozen is not None:
        if run != frozen[0] or scope != 'kelompok':
            return None
        bundle = frozen[1]
    else:
        bundle = joblib.load(location() / run / 'model.joblib')
    runtime = {'python': platform.python_version(), 'sklearn': version('scikit-learn'), 'numpy': version('numpy')}
    return bundle if (bundle.get('cohort') == scope and bundle.get('run_id') == run
                      and bundle.get('parameter_signature') == signature()
                      and bundle.get('versions') == runtime) else None
