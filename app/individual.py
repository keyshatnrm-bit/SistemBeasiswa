"""Blueprint individual. Konfigurasi dipasok oleh instalasi, bukan dari klien."""
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from flask import (Blueprint, Response, abort, current_app, g, jsonify, redirect,
                   render_template, request, url_for)
from sqlalchemy.exc import SQLAlchemyError

from ml.individual import experiment, profile
from ml.individual_store import Archive, StorageError
from .security import local_account_mode, roles
from .store import Assessment, Criterion, Student, db, spec

bp = Blueprint('individual', __name__, url_prefix='/individual')


def individual_available():
    """One request policy for navigation, reads, downloads and publication."""
    return current_app.config.get('INDIVIDUAL_ENABLED') is True and local_account_mode()


@bp.before_request
@roles('admin', 'penilai')
def authorize():
    if not individual_available():
        abort(403, description='Eksperimen Individual hanya tersedia melalui aplikasi localhost.')
    g.individual_archive = Archive(current_app.config.get('INDIVIDUAL_DIR'))
    g.individual_owner = _owner()


def _owner():
    from .accounts import account_write, _actor
    from .store import _Seed
    from scripts.portabilitas_riset import local

    # Alokasi generasi akun hanya pada salinan kerja. Jangan pernah menulis marker
    # ke snapshot sumber, bahkan jika factory dipanggil dengan konfigurasi keliru.
    url = db.engine.url
    if url.get_backend_name() == 'sqlite' and url.database not in (None, ':memory:'):
        path = Path(url.database)
        try:
            if (not path.is_absolute() or local(path).resolve().is_relative_to(Path(__file__).resolve().parents[1])
                    or path.stat().st_nlink != 1):
                raise StorageError
        except ValueError:
            raise StorageError from None
    prefix = f'individual-owner:{g.user.id}:'

    def lookup():
        markers = db.session.scalars(db.select(_Seed.key).where(_Seed.key.startswith(prefix)).limit(2)).all()
        if not markers:
            return None
        token = markers[0][len(prefix):]
        if len(markers) != 1 or not re.fullmatch('[a-f0-9]{32}', token):
            raise StorageError
        return token

    # Periksa ulang sesi di dalam kunci akun sebelum membaca atau membuat marker.
    # ID mungkin telah didaur ulang setelah pemeriksaan sesi pertama.
    try:
        with account_write():
            user = _actor()
            if user.role not in ('admin', 'penilai'):
                abort(403)
            token = lookup()
            if token is None:
                token = uuid4().hex
                marker = _Seed()
                marker.key = prefix + token
                db.session.add(marker)
        return token
    except ValueError:
        raise StorageError from None


@bp.errorhandler(StorageError)
@bp.errorhandler(sqlite3.Error)
@bp.errorhandler(OSError)
@bp.errorhandler(SQLAlchemyError)
def unavailable(_error):
    return render_template('error.html', status=503, message='Penyimpanan individual tidak tersedia. Hubungi pengelola.'), 503


def cohort():
    """Salin hanya C1–C5 dari basis terotorisasi; jangan baca hasil WP atau label lama."""
    connection = db.session.connection()
    driver = connection.connection.driver_connection
    if isinstance(driver, sqlite3.Connection) and not driver.in_transaction:
        # Mode transaksi legacy SQLite tidak otomatis membuka transaksi untuk SELECT.
        connection.exec_driver_sql('BEGIN')
    columns = spec()
    query = (db.select(Student.code, Criterion.code, Assessment.raw_value).select_from(Student)
             .outerjoin(Assessment, Assessment.student_id == Student.id)
             .outerjoin(Criterion, Criterion.id == Assessment.criterion_id))
    by_code = {}
    for student, criterion, raw in db.session.execute(query):
        by_code.setdefault(student, {})[criterion] = raw
    records = [(k, [r.get(c['code']) for c in columns]) for k, r in by_code.items()]
    return columns, records


@bp.route('', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        values = request.form.getlist('digits')
        try:
            settings = profile(values[0] if len(values) == 1 else None)
        except ValueError as exc:
            abort(400, description=str(exc))
        columns, records = cohort()
        db.session.rollback()  # lepaskan transaksi baca sebelum menjalankan ML
        try:
            sheet, aggregate = experiment(settings['digits'], columns, records)
        except ValueError:
            abort(422, description='Periksa konfigurasi C1–C5 dan ketersediaan sedikitnya tiga alternatif valid.')
        # Training runs outside the lock; serialize publication with account deletion.
        from .accounts import _actor, account_write
        from .store import _Seed
        try:
            with account_write():
                user = _actor()
                marker = f'individual-owner:{user.id}:{g.individual_owner}'
                if (user.role not in ('admin', 'penilai') or db.session.get(_Seed, marker) is None
                        or not individual_available()):
                    abort(403)
                ident = g.individual_archive.save(g.individual_owner, sheet, aggregate)
        except ValueError:
            raise StorageError from None
        return redirect(url_for('.result', ident=ident), code=303)
    history = g.individual_archive.history(g.individual_owner)
    return render_template('individual.html', history=history)


def purge_account_archive(user_id):
    """Delete all individual runs owned by this account before deleting it."""
    from .store import _Seed

    prefix = f'individual-owner:{user_id}:'
    markers = db.session.scalars(db.select(_Seed.key).where(_Seed.key.startswith(prefix))).all()
    if not markers:
        return
    if len(markers) != 1 or not re.fullmatch(re.escape(prefix) + r'[a-f0-9]{32}', markers[0]):
        raise StorageError
    owner = markers[0][len(prefix):]
    Archive(current_app.config.get('INDIVIDUAL_DIR')).purge_owner(owner)


def _owned(ident, part):
    obj = g.individual_archive.fetch(g.individual_owner, ident, part)
    if obj is None:
        abort(404, description='Hasil individual tidak ditemukan.')
    return obj


@bp.get('/<uuid:ident>')
def result(ident):
    sheet, agg = _owned(ident, 'both')
    return render_template('individual_result.html', sheet=sheet, agg=agg, ident=ident)


@bp.get('/<uuid:ident>/lembar')
def worksheet(ident):
    sheet, = _owned(ident, 'sheet')
    response = Response(render_template('individual_download.html', sheet=sheet), mimetype='text/html')
    response.headers['Content-Disposition'] = 'attachment; filename="lembar-individual.html"'
    response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
    return response


@bp.get('/<uuid:ident>/agregat')
def aggregate(ident):
    metrics, = _owned(ident, 'aggregate')
    response = jsonify(metrics)
    response.headers['Content-Disposition'] = 'attachment; filename="agregat-individual.json"'
    return response
