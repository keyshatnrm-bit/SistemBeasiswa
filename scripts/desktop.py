"""Local Windows desktop launcher. No runtime state belongs in the checkout."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import stat
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]



def local(path):
    """Reject redirected/shared paths, including junctions and linked DB sidecars."""
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts or path.anchor.startswith(('\\\\', '//')):
        raise ValueError('Gunakan path absolut pada drive lokal.')
    if os.name == 'nt':
        from ctypes import windll
        if windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise ValueError('Gunakan drive lokal.')
    for part in (*reversed(path.parents), path):
        try:
            st = part.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (stat.S_ISREG(st.st_mode) and st.st_nlink != 1)):
            raise ValueError('Link pada lokasi desktop tidak diizinkan.')
    return path


def state_for(project, *, create=True):
    """Private local WORK, reusing the legacy path only when that WORK exists."""
    project = local(project).resolve(strict=True)
    home = local(local(os.environ.get('LOCALAPPDATA', '')) / 'BeasiswaDesktop')
    dest = local(home / 'local-v1')
    # Keep one existing WORK from earlier releases; never read a checkout ID.
    # Do not merge accounts/archives when a profile has multiple old workspaces.
    def has_work(folder):
        return any(local(folder / key).exists() for key in ('research', 'latihan-v2'))
    if home.is_dir() and not has_work(dest):
        older = [local(p) for p in home.iterdir() if re.fullmatch('[a-f0-9]{32}', p.name)
                 and local(p).is_dir() and has_work(p)]
        if len(older) == 1:
            dest = older[0]
        elif len(older) > 1:
            raise DesktopError('Ada beberapa salinan kerja lama dalam profil ini. Tidak ada data yang digabung atau ditimpa; tinjau bersama pengelola.')
    if dest.is_relative_to(project) or project.is_relative_to(dest) or any(
            (p / '.git').exists() for p in (dest, *dest.parents)):
        raise ValueError('Penyimpanan privat harus di luar repositori.')
    if create:
        dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    return dest

# Reviewed, closed research-v2 database (not a digest supplied by the snapshot).
SOURCE_DB_SHA256 = '75beda136d686a30bdf5705c0a2d0bb6c14655580d0d3f3e9b289235d067f41e'


def database_path(directory):
    db = local(directory / 'web.sqlite3')
    for suffix in ('-wal', '-shm', '-journal'):
        local(db.with_name(db.name + suffix))
    return db


@contextmanager
def initializing(dest):
    # Stage on the same private volume. Windows rename refuses an existing dest.
    # Failed/concurrent initialization cannot replace an existing installation.
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='init-') as work:
        stage = Path(work) / dest.name
        stage.mkdir(mode=0o700)
        yield stage
        (stage / 'desktop-ready').write_text(dest.name, encoding='ascii')
        stage.rename(dest)


def ready(dest):
    if not dest.exists():
        return False
    if (local(dest / 'desktop-ready').read_text('ascii') != dest.name
            or not database_path(dest).is_file()):
        raise ValueError('Instalasi tidak lengkap; data lama tidak ditimpa.')
    return True


def source_db_bytes(source):
    # No SQLite connection to the source, even in WAL mode. Use pinned bytes only.
    source = local(source)
    if any(Path(str(source) + ext).exists() for ext in ('-wal', '-shm', '-journal')):
        raise ValueError('Gunakan snapshot tertutup yang ditinjau.')
    with source.open('rb') as stream:
        data = stream.read(2**20 + 1)
    if hashlib.sha256(data).hexdigest() != SOURCE_DB_SHA256:
        raise ValueError('SQLite sumber berbeda dari snapshot yang ditinjau.')
    return data


def research_db(source, state):
    data = source_db_bytes(source)
    dest = local(state / 'research')
    if not ready(dest):
        with initializing(dest) as stage:
            target = database_path(stage)
            with target.open('xb') as stream:
                stream.write(data)
    return database_path(dest)


class DesktopError(ValueError):
    """Safe launcher messages only, never include input values or OS errors."""


@contextmanager
def phase(message):
    try:
        yield
    except DesktopError:
        raise
    except Exception:
        raise DesktopError(message) from None


def install_secret(state, mode):
    """Publish once, no replacement, including during concurrent first starts."""
    from scripts.private_files import private_acl, read_small
    target = local(state / 'session-secret-v1')
    with phase('Secret sesi privat bermasalah. Periksa ACL dan pulihkan dari backup; jangan timpa WORK.'):
        private_acl(state)
        if not target.exists():
            # Windows rename (unlike replace) cannot clobber another creator.
            with tempfile.TemporaryDirectory(dir=state, prefix='secret-') as temp:
                pending = Path(temp) / 'new'
                pending.touch(exist_ok=False)
                private_acl(pending)
                pending.write_bytes(secrets.token_bytes(32))
                try:
                    pending.rename(target)
                except FileExistsError:
                    pass
        private_acl(target)
        key = read_small(target, 32)
        if len(key) != 32:
            raise ValueError
        # Browser cookies for the same host do not isolate loopback ports.
        return hmac.digest(key, mode.encode('ascii'), 'sha256')





def demo_at(dest):
    from app import create_app
    individual = local(dest / 'individual')
    individual.mkdir(mode=0o700, exist_ok=True)
    return create_app(dict(SCHEMA_RELATIONAL=True, LOCAL_ACCOUNT_MODE=True,
        INDIVIDUAL_ENABLED=True, INDIVIDUAL_DIR=str(individual),
        SQLALCHEMY_DATABASE_URI='sqlite:///' + database_path(dest).as_posix(),
        SQLALCHEMY_ENGINE_OPTIONS={'hide_parameters': True}, MODEL_DIR=str(local(dest / 'models'))))


def loopback_site(mode, state):
    """Used only with serve(), which has no configurable bind address."""
    if mode == 'research':
        from scripts.research_bootstrap import research_site
        files = research_inputs()
        with phase('Riset gagal: periksa versi model, validasi dan integritas salinan kerja.'):
            site = validate_provision(research_site, state, files)
        site.secret_key = install_secret(state, 'research')
        site.config['SESSION_COOKIE_NAME'] = 'research_session'
        return site
    if mode != 'demo':
        raise ValueError('Mode tidak dikenal.')
    dest = local(state / 'latihan-v2')
    if not ready(dest):
        from app.relational import initialize
        from app.store import db
        from scripts.portabilitas import seed_demo
        with initializing(dest) as stage, demo_at(stage).app_context():
            try:
                initialize()
                seed_demo()  # fixture only; never called for research or on restart
            finally:
                db.session.remove(); db.engine.dispose()
    site = demo_at(dest)
    site.secret_key = install_secret(state, 'demo')
    site.config['SESSION_COOKIE_NAME'] = 'demo_session'
    return site


def entry_page(site):
    from app.store import db, User
    with site.app_context():
        return '/setup' if db.session.scalar(db.select(User.id).where(User.role == 'admin').limit(1)) is None else '/login'


def serve(site, entry, *, opener, once=False):
    from http.client import HTTPConnection
    from threading import Thread
    from werkzeug.serving import make_server, WSGIRequestHandler

    class Quiet(WSGIRequestHandler):
        def log(self, *args, **kwargs):
            pass  # request targets can contain private identifiers

    # Never probe a port first or trust a service that happens to be listening.
    host = '127.0.0.1'
    # Bind exclusively to IPv4 loopback; Flask still enforces login and CSRF.
    server = make_server(host, 0, site, request_handler=Quiet)
    site.config['TRUSTED_HOSTS'] = [host]
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with closing(HTTPConnection(host, server.server_port, timeout=15)) as client:
            client.request('GET', entry)
            if client.getresponse().status != 200:
                raise RuntimeError('Halaman awal lokal belum siap.')
        url = f'http://{host}:{server.server_port}{entry}'
        if opener:
            try:
                opened = opener(url)
            except DesktopError:
                raise
            except Exception:
                raise DesktopError('Browser tidak terbuka. Periksa browser default atau gunakan BEASISWA_NO_BROWSER=1.') from None
            if opened is False:
                raise DesktopError('Browser tidak terbuka. Periksa browser default atau gunakan BEASISWA_NO_BROWSER=1.')
        if not once:
            print(f'Situs lokal: {url} (Ctrl+C untuk berhenti).', flush=True)
            while worker.is_alive():
                worker.join(0.5)
    finally:
        server.shutdown(); worker.join(); server.server_close()


FINAL_SUMMARY_SHA256 = '8116a08317900210b8d9a088a5c8638b32e6a3c08e43903655277bdb26569259'


# Only relay reviewed, literal verifier messages. Never echo unknown exception text.
_PROVISION_ERRORS = frozenset({
    'Salinan SQLite tidak utuh.', 'Skema/isi referensi research-v2 tidak cocok. WORK tidak ditimpa.',
    'Seed riset masih mengandung akun, prediksi, atau metadata lokal.',
    'Proyeksi model atau identitas snapshot tidak cocok.',
    'Versi model, empat evaluasi, atau validasi akhir berbeda.', 'Model tidak kompatibel.',
    'Parameter WORK berbeda dari model penelitian.',
})


def validate_provision(check, *args, **kwargs):
    try:
        return check(*args, **kwargs)
    except ValueError as exc:
        if type(exc) is ValueError and str(exc) in _PROVISION_ERRORS:
            raise DesktopError(str(exc) + ' Hubungi pengelola; jangan timpa WORK.') from None
        raise


def research_inputs():
    from scripts.research_payload import load
    try:
        return load(ROOT)
    except FileNotFoundError:
        raise DesktopError('Artefak riset belum lengkap. Letakkan folder research-private dari pengelola di samping package.json. Mode demo tidak dipilih.') from None
    except (OSError, ValueError, KeyError):
        raise DesktopError('Artefak riset tidak cocok. Gunakan snapshot asli yang lengkap atau paket research-private yang benar; WORK tidak ditimpa.') from None


def check_research():
    if not any(local(path).exists() for path in (ROOT/'research-private', ROOT/'instance/research-v2', ROOT/'instance/validasi-berikut')):
        return False
    research_inputs()
    return True


def work_counts(c):
    pairs = [('alternatif', 'student'), ('kriteria', 'criterion'), ('penilaian', 'assessment'),
             ('arsip_wp', 'perhitungan_wp')]
    counts = {label: c.execute('SELECT count(*) FROM ' + table).fetchone()[0] for label, table in pairs}
    counts['tabel'] = c.execute("SELECT count(*) FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*'").fetchone()[0]
    return ' '.join(f'{label}={n}' for label, n in counts.items())


def startup_report(site, mode):
    from app.store import db, spec
    from app.views import _model
    from app.modelio import location
    from app.research_summary import validation_for
    from app.individual import individual_available
    label = 'research-v2' if mode == 'research' else 'latihan-v2'
    with site.test_request_context('/', base_url='http://127.0.0.1', environ_base={'REMOTE_ADDR': '127.0.0.1'}):
        try:
            with phase('Status WORK gagal dibaca. Periksa skema SQLite privat bersama pengelola.'):
                counts = work_counts(db.session.connection().connection.driver_connection)
            with phase('Model/evaluasi tidak dapat diperiksa. Pulihkan artefak privat sesuai mode dan versi.'):
                bundle, _ = _model(spec())
                evaluations = 0
                validation = None
                if bundle:
                    run = bundle['run_id']
                    blob = site.config.get('PORTABLE_METRICS')
                    if blob is None:
                        from scripts.private_files import read_small
                        blob = read_small(location() / run / 'metrics.json')
                    evaluations = sum(len(split['models']) for split in json.loads(blob)['splits'])
                    validation = validation_for(site.config.get('RESEARCH_SUMMARY'), run)
                if mode == 'research' and (not bundle or not validation or not evaluations):
                    raise DesktopError('Model atau validasi riset belum siap. Periksa artefak riset.')
            individual = 'AKTIF' if individual_available() else 'NONAKTIF'
            print(f'{label}: {counts} model={"siap" if bundle else "tidak-siap"} evaluasi={evaluations} '
                  f'validasi={validation["n"] if validation else "tidak-tersedia"} individual={individual}', flush=True)
        finally:
            db.session.remove(); db.engine.dispose()


def doctor_work(state, key):
    dest = local(state / key)
    with phase('WORK tidak lengkap atau rusak. Periksa penanda dan salinan privat; jangan timpa data.'):
        if not ready(dest):
            print(key + ': WORK belum diinisialisasi.')
            return
        path = database_path(dest)
        if any(Path(str(path) + s).exists() for s in ('-wal', '-journal', '-shm')):
            raise DesktopError('WORK memiliki jurnal aktif. Tutup launcher dengan normal, lalu ulangi doctor.')
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as c:
            c.execute('pragma trusted_schema=off')
            if key == 'research':
                from scripts.research_bootstrap import check_reference
                validate_provision(check_reference, c, seed=False)
            print(key + ': ' + work_counts(c))


def diagnose(mode, state):
    present = check_research()
    print('Riset:', 'snapshot siap; Individual tersedia bagi Admin dan Penilai.' if present else
          'artefak tidak ditemukan. Untuk penelitian, sediakan folder research-private; demo terpisah.')
    if mode == 'doctor':
        doctor_work(state, 'latihan-v2')
        doctor_work(state, 'research')
    return 0


def main(mode):
    import webbrowser
    if mode not in ('setup', 'doctor', 'setup-accounts', 'demo', 'research'):
        raise DesktopError('Perintah desktop tidak dikenal. Jalankan npm run doctor.')
    state = state_for(ROOT, create=mode not in ('doctor', 'setup'))
    if mode in ('setup', 'doctor'):
        return diagnose(mode, state)
    if mode == 'setup-accounts':
        from scripts.desktop_accounts import setup_accounts
        with phase('Pemulihan akun gagal. Periksa backup privat dan konflik akun.'):
            setup_accounts(state)
        return 0
    with phase('WORK tidak dapat dibuka. Periksa penanda, skema SQLite dan akses penyimpanan; jangan menimpa data.'):
        site = loopback_site(mode, state)
    from scripts.desktop_accounts import ensure_operational
    with phase('Akun lokal belum siap. Periksa backup/konflik peran lalu jalankan npm run setup-accounts untuk pemulihan.'):
        ensure_operational(site)
        if entry_page(site) != '/login':
            raise ValueError
    startup_report(site, mode)
    once = os.environ.get('BEASISWA_NONINTERACTIVE') == '1'
    with phase('Launcher lokal gagal. Periksa akses loopback dan browser default, lalu mulai ulang.'):
        if once:
            serve(site, '/login', opener=None, once=True)
            print('Halaman lokal siap: /login')
        else:
            browser = None if os.environ.get('BEASISWA_NO_BROWSER') == '1' else webbrowser.open
            serve(site, '/login', opener=browser)
    return 0


def cli(args):
    import logging

    # SQL/HTTP exceptions and request targets can contain private values.
    logging.disable(logging.CRITICAL)
    try:
        if len(args) != 1:
            raise DesktopError('Argumen desktop tidak dikenal. Jalankan npm run doctor.')
        return main(args[0])
    except KeyboardInterrupt:
        return 130
    except DesktopError as exc:
        print('Ditolak:', exc, file=sys.stderr)
    except Exception:
        print('Ditolak: periksa lokasi profil privat, akses drive dan penanda instalasi. Jalankan npm run doctor.', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
    sys.modules['scripts.desktop'] = sys.modules[__name__]
    raise SystemExit(cli(sys.argv[1:]))
