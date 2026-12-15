"""Halaman publik dan alur WP; laporan selalu berasal dari satu arsip."""
import csv
from contextlib import nullcontext
from io import StringIO
from math import isfinite

from flask import Blueprint, Response, abort, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from ml.engine import rank, signed_powers
from .accounts import _actor, account_write
from .intake import approved_students, ranking_matrix, require_review_store
from .manage import display_rule
from .modelio import active_bundle, current_run
from .security import applicant_review_enabled, bind_login, roles
from .store import (Assessment, Criterion, Prediction, Student, User, convert, freeze_run, run_model,
                    db, signature, spec)

bp = Blueprint('web', __name__)


def _model(criteria):
    """Use only a suitable group bundle and its own frozen threshold/run ID."""
    try:
        bundle = active_bundle()
        if bundle is None:
            return None, 'Usang — perlu pelatihan ulang' if current_run() else 'Belum dilatih'
        if (bundle['cohort'] != 'kelompok' or bundle['specs'] != criteria
                or bundle['parameter_signature'] != signature(criteria)
                or not bundle['run_id'] or not isfinite(bundle['threshold']) or bundle['threshold'] <= 0):
            return None, 'Usang — perlu pelatihan ulang'
    except (OSError, ValueError, KeyError, TypeError, EOFError):
        return None, 'Tidak tersedia — periksa artefak model'
    return bundle, 'Siap'


@bp.get('/')
def index():
    return render_template('home.html')


@bp.route('/login', methods=['GET', 'POST'])
def login():
    from flask import current_app
    from .accounts import has_admin
    from .security import DESKTOP_INITIAL, MAX_PASSWORD, account_allowed_here, local_account_mode
    offer_setup = ('accounts' in current_app.blueprints and local_account_mode() and not has_admin())
    if request.method == 'POST':
        budget = current_app.extensions['local_login_budget'] if current_app.config.get('LOCAL_ACCOUNT_MODE') is True else None
        ticket = None
        if budget is not None:
            ticket, retry = budget.reserve()
            if retry:
                return render_template('login.html', offer_setup=offer_setup,
                    error=f'Terlalu banyak percobaan masuk. Coba lagi dalam {retry} detik.'), 429, {'Retry-After': str(retry)}
        username = request.form.get('username', '').strip()
        user = db.session.scalar(db.select(User).filter_by(username=username))
        pwd = request.form.get('password', '')
        desktop_credential = pwd in DESKTOP_INITIAL
        if (not user or len(pwd) > MAX_PASSWORD or (desktop_credential and not local_account_mode())
                or not account_allowed_here(user)
                or not check_password_hash(user.password_hash, pwd)):
            return render_template('login.html', offer_setup=offer_setup, error='Nama pengguna atau kata sandi salah.'), 401
        if budget is not None:
            budget.succeeded(ticket)
        bind_login(user, desktop_credential=desktop_credential)
        return redirect(url_for('web.dashboard'))
    return render_template('login.html', offer_setup=offer_setup)


@bp.post('/logout')
def logout():
    session.clear()
    return redirect(url_for('web.index'))


@bp.get('/dashboard')
@roles('admin', 'penilai', 'pimpinan')
def dashboard():
    WPRun = run_model()
    tables = [('Alternatif', Student), ('Kriteria', Criterion), ('Nilai tercatat', Assessment),
              ('Perhitungan WP', WPRun)]
    approved = None
    if applicant_review_enabled() and g.user.role == 'penilai':
        require_review_store()
        approved = approved_students()
    counts = []
    for name, table in tables:
        count = db.select(db.func.count()).select_from(table)
        if approved is not None and table in (Student, Assessment):
            count = count.where((Student.id if table is Student else Assessment.student_id).in_(approved))
        counts.append((name, db.session.scalar(count)))
    last = None if g.user.role == 'admin' else db.session.scalar(db.select(WPRun).order_by(WPRun.id.desc()).limit(1))
    criteria = spec()
    bundle, status = _model(criteria)
    # Revalidate stored raw values against current scales, not just a row count.
    good = {}; required = {c['code']: c for c in criteria}
    assessments = db.select(Assessment.student_id, Criterion.code, Assessment.raw_value).join(Criterion)
    if approved is not None:
        assessments = assessments.where(Assessment.student_id.in_(approved))
    for sid, code, value in db.session.execute(assessments):
        try:
            convert(required[code], value)
        except (ValueError, KeyError):
            continue
        good[sid] = good.get(sid, 0) + 1
    valid_count = sum(n == len(required) for n in good.values())
    return render_template('dashboard.html', counts=counts, valid_count=valid_count, model=status, last=last, current=signature(criteria),
                           version=bundle['run_id'] if bundle else None)


@bp.get('/evaluasi')
@roles('admin', 'pimpinan')
def evaluation():
    import json
    from flask import current_app
    from .modelio import location
    bundle, status = _model(spec())
    report = None
    if bundle:
        try:
            data = current_app.config.get('PORTABLE_METRICS')
            if data is None:
                data = (location() / bundle['run_id'] / 'metrics.json').read_bytes()
            report = json.loads(data)
        except (OSError, ValueError):
            status = 'Ringkasan evaluasi tidak tersedia'
    from .research_summary import validation_for
    validation = validation_for(current_app.config.get('RESEARCH_SUMMARY'), bundle['run_id']) if bundle and report else None
    return render_template('evaluation.html', report=report, status=status, validation=validation)


@bp.route('/wp', methods=['GET', 'POST'])
@roles('penilai', 'pimpinan')
def wp():
    WPRun = run_model()
    if request.method == 'POST':
        if g.user.role != 'penilai':
            abort(403, description='Hanya penilai yang dapat menjalankan WP.')
        review = applicant_review_enabled()
        try:
            with account_write() if review else nullcontext():
                if review and _actor().role != 'penilai':
                    abort(403)
                criteria = spec()
                codes, scores = ranking_matrix(criteria)
                if not codes:
                    raise ValueError('Belum ada alternatif lolos administrasi.' if review else 'Belum ada alternatif untuk dihitung.')
                bundle, _ = _model(criteria)
                threshold = float(bundle['threshold']) if bundle else None
                basis = request.form.get('basis', 'median_model_latih')
                if basis not in ('median_model_latih', 'median_seluruh_alternatif'):
                    raise ValueError('Dasar label tidak dikenal.')
                if basis == 'median_seluruh_alternatif':
                    from statistics import median
                    threshold = median(r['s'] for r in rank(codes, scores, criteria))
                    bundle = None
                rows = rank(codes, scores, criteria, threshold=threshold)
                run = freeze_run(signature(criteria), {'rows': rows, 'specs': criteria,
                            'threshold': threshold, 'basis': f'{basis}_terverifikasi' if review else basis,
                            'matrix': dict(zip(codes, scores)),
                            'model_run': bundle['run_id'] if bundle else None})
                db.session.add(run)
                if not review:
                    db.session.commit()
        except ValueError as err:
            db.session.rollback()
            abort(422, description=str(err))
        return redirect(url_for('web.wp', run=run.id))
    # The archive list needs IDs only, not every historical score matrix.
    history = list(db.session.scalars(db.select(WPRun.id).order_by(WPRun.id.desc())))
    if 'run' in request.args:
        chosen = request.args.get('run', type=int)
        if chosen is None or not 0 < chosen <= 2**63 - 1:
            abort(404)
    else:
        chosen = history[0] if history else None
    selected = db.get_or_404(WPRun, chosen) if chosen is not None else None
    cols = selected.payload.get('specs') if selected and selected.has_results else None
    return render_template('wp.html', history=history, selected=selected, current=signature(),
                           powers=signed_powers(cols) if cols else [])


@bp.get('/wp/<int:ident>/laporan.csv')
@roles('pimpinan')
def export_wp(ident):
    if ident > 2**63 - 1:
        abort(404)
    run = db.get_or_404(run_model(), ident)
    if not run.has_results:
        abort(409, description='Arsip ini tidak memuat hasil WP yang dapat diekspor.')
    out = StringIO(newline='')
    writer = csv.writer(out)
    writer.writerow(['run', 'alternatif', 'S', 'V', 'peringkat', 'label_wp', 'ambang_S'])
    for row in run.payload['rows']:
        code = str(row['code'])
        if code.lstrip().startswith(('=', '+', '-', '@')):
            code = "'" + code
        writer.writerow([ident, code, row['s'], row['v'], row['rank'], row.get('label'), run.payload.get('threshold')])
    return Response(out.getvalue(), mimetype='text/csv', headers={
        'Content-Disposition': f'attachment; filename="peringkat-{ident}.csv"', 'X-Parameter-Signature': run.signature})


@bp.route('/prediksi', methods=['GET', 'POST'])
def prediction():
    criteria = spec()
    bundle, status = _model(criteria)
    form_version = request.form.get('model_run', session.get('prediction_version'))
    session['prediction_version'] = bundle['run_id'] if bundle else None
    result = error = None
    scores = None
    http_status = 200
    if request.method == 'POST':
        if bundle is None:
            error, http_status = 'Prediksi belum tersedia. ' + status + '.', 409
        elif form_version != bundle['run_id']:
            error, http_status = 'Versi model telah berubah. Periksa kembali nilai sebelum mengirim.', 409
        else:
            try:
                scores = [convert(c, request.form.get(c['code'], '')) for c in criteria]
                from ml.engine import predict
                result = int(predict(bundle, scores, criteria))
                db.session.add(Prediction(signature=signature(criteria), label=str(result)))
                db.session.commit()
            except ValueError as err:
                db.session.rollback()
                error, http_status = str(err), 422
    # Derive UI options from the same snapshot, without changing model metadata.
    return render_template('prediction.html', specs=criteria, available=bundle is not None, result=result,
                           error=error, status=status, version=bundle['run_id'] if bundle else None,
                           display_rule=display_rule, scores=scores), http_status
