"""Form CRUD untuk parameter (admin) dan penilaian (penilai)."""

from dataclasses import dataclass, replace
from .intake import (PSEUDONYM, REVIEW, REVIEW_LABELS, approved_students,
                     require_review_store, review_statuses)

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload
from .accounts import _actor, account_write, manage_user

from .security import applicant_review_enabled, roles
from .store import (
    KINDS, Assessment, Criterion, Scale, Student, User, category_key,
    convert, criterion_spec, db, number, positive_weight, raw_text, valid_code,
    scale_model, scale_relation, rules_for,
)

bp = Blueprint('manage', __name__, url_prefix='/manage')


@dataclass(frozen=True)
class Resource:
    model: type
    label: str
    role: str
    columns: tuple
    help: str


RESOURCES = {
    'users': Resource(User, 'Akun pengguna', 'admin', ('Nama pengguna', 'Peran'),
                      'Gunakan akun terpisah untuk setiap petugas. Kata sandi tidak ditampilkan.'),
    'criteria': Resource(Criterion, 'Kriteria dan bobot', 'admin', ('Kode', 'Nama', 'Bobot', 'Jenis'),
                         'Bobot selalu positif. Jenis biaya (cost) diterapkan saat WP, bukan saat konversi.'),
    'scales': Resource(Scale, 'Skala konversi', 'admin', ('Kriteria', 'Aturan nilai mentah', 'Skor'),
                       'Setiap nilai harus cocok dengan tepat satu aturan. Perubahan skor berlaku untuk perhitungan berikutnya.'),
    'students': Resource(Student, 'Alternatif', 'penilai', ('Kode anonim',),
                         'Gunakan ID pseudonim (1–4 huruf kapital diikuti 3–12 digit, misalnya A001), bukan nama, NIM, atau kontak. Periksa persetujuan sebelum menambah.'),
    'assessments': Resource(Assessment, 'Penilaian', 'penilai', ('Alternatif', 'Kriteria', 'Nilai mentah', 'Skor saat ini'),
                            'Isi satu nilai mentah per pasangan alternatif dan kriteria. Skor mengikuti skala aktif.'),
}


def _resource(key):
    resource = RESOURCES[key]
    if key == 'students' and applicant_review_enabled():
        return replace(resource, role='admin', columns=(*resource.columns, 'Status administrasi'),
                       help='Simpan kode pseudonim saja. Periksa persetujuan dan kelengkapan berkas di luar aplikasi.')
    return resource


@bp.get('/')
@roles('admin', 'penilai')
def index():
    return render_template('manage_index.html', resources={key: _resource(key) for key in RESOURCES},
                           review=applicant_review_enabled())


@bp.get('/status-administrasi')
@roles('pimpinan')
def applicant_status():
    if not applicant_review_enabled():
        abort(404)
    statuses = review_statuses()
    students = db.session.execute(db.select(Student.id, Student.code).order_by(Student.code))
    return render_template('applicant_status.html', rows=[(code, REVIEW_LABELS[statuses.get(uid, 'pending')])
                                                           for uid, code in students if PSEUDONYM.fullmatch(code)])


def display_rule(rule):
    if rule['type'] == 'category':
        return rule['value']
    lo, hi = rule['min'], rule['max']
    left = '' if lo is None else f"{lo} {'≤' if rule['min_inclusive'] else '<'} "
    right = '' if hi is None else f" {'≤' if rule['max_inclusive'] else '<'} {hi}"
    return left + 'nilai' + right + (' (bilangan bulat)' if rule['integer'] else '')


def _row(key, obj):
    if key == 'users':
        return obj.username, obj.role
    if key == 'students':
        return (obj.code,)
    if key == 'criteria':
        return obj.code, obj.name, obj.weight, obj.kind
    if key == 'scales':
        return obj.criterion.code, display_rule(obj.rule), obj.score
    try:
        score = convert(criterion_spec(obj.criterion), obj.raw_value)
    except ValueError:
        score = 'Tidak valid — periksa skala'
    return obj.student.code, obj.criterion.code, obj.raw_value, score


def _listing(key):
    if key == 'scales':
        Scale = scale_model()
        query = Scale.query.join(Criterion).options(joinedload(Scale.criterion)).order_by(Criterion.code, Scale.score, Scale.id)
    elif key == 'assessments':
        query = (Assessment.query.join(Student).join(Criterion)
                 .options(joinedload(Assessment.student), joinedload(Assessment.criterion).selectinload(scale_relation()))
                 .order_by(Student.code, Criterion.code))
        if applicant_review_enabled():
            query = query.where(Assessment.student_id.in_(approved_students()))
    else:
        model = RESOURCES[key].model
        query = model.query.order_by(User.username if key == 'users' else model.code)
    review = key == 'students' and applicant_review_enabled()
    statuses = review_statuses() if review else {}
    return render_template('manage_list.html', key=key, resource=_resource(key),
                           rows=[(o.id, (o.code, REVIEW_LABELS[statuses.get(o.id, 'pending')]) if review
                                   else _row(key, o)) for o in query])


def _field(name, maximum):
    text = request.form.get(name, '').strip()
    if not text or len(text) > maximum:
        raise ValueError(f'Kolom wajib kosong atau lebih dari {maximum} karakter.')
    return text


def _choice(name, choices):
    value = request.form.get(name)
    if value not in choices:
        raise ValueError('Pilihan tidak valid.')
    return value


def _parent(model, name):
    pk = request.form.get(name, type=int)
    obj = db.session.get(model, pk) if pk is not None and 0 < pk <= 2**63 - 1 else None
    if obj is None:
        raise ValueError('Alternatif atau kriteria tidak ditemukan.')
    return obj


def _scale_rule():
    form = request.form
    if _choice('type', ('category', 'range')) == 'category':
        return {'type': 'category', 'value': _field('value', 160)}
    lo, hi = (number(form[name]) if form.get(name, '').strip() else None for name in ('min', 'max'))
    left = lo is not None and form.get('min_inclusive') == 'yes'
    right = hi is not None and form.get('max_inclusive') == 'yes'
    integer = form.get('integer') == 'yes'
    if lo is hi is None:
        raise ValueError('Isi sekurangnya satu batas rentang.')
    if lo is not None and hi is not None and (lo > hi or (lo == hi and not (left and right))):
        raise ValueError('Rentang kosong atau batas terbalik.')
    if integer:
        if any(v is not None and v != v.to_integral_value() for v in (lo, hi)):
            raise ValueError('Batas untuk bilangan bulat harus berupa bilangan bulat.')
        if lo is not None and hi is not None and not (left or right) and hi - lo <= 1:
            raise ValueError('Rentang tidak memuat bilangan bulat.')
    return {'type': 'range', 'min': None if lo is None else str(lo), 'max': None if hi is None else str(hi),
            'min_inclusive': left, 'max_inclusive': right, 'integer': integer}


def _before(a, b):
    if a['max'] is None or b['min'] is None:
        return False
    hi, lo = number(a['max']), number(b['min'])
    return hi < lo or (hi == lo and not (a['max_inclusive'] and b['min_inclusive']))


def _check_scales(criterion, replace_id, new_rule=None, score=None):
    rules = [dict(s.rule, score=s.score) for s in rules_for(criterion) if s.id != replace_id]
    if new_rule is not None:
        for other in rules:
            if other['type'] != new_rule['type'] or other.get('integer') != new_rule.get('integer'):
                raise ValueError('Gunakan satu tipe dan domain nilai yang konsisten per kriteria.')
            if other['type'] == 'category':
                overlap = category_key(other['value']) == category_key(new_rule['value'])
            else:
                overlap = not (_before(other, new_rule) or _before(new_rule, other))
            if overlap:
                raise ValueError('Aturan bertumpang tindih dengan skala yang sudah ada.')
        rules.append(dict(new_rule, score=score))
    proposed = {'code': criterion.code, 'scales': rules}
    for raw in db.session.scalars(db.select(Assessment.raw_value).where(Assessment.criterion_id == criterion.id).distinct()):
        try:
            convert(proposed, raw)
        except ValueError:
            raise ValueError('Perubahan ditolak: nilai mentah tersimpan tidak lagi tercakup. Skala lama dipertahankan.') from None


def _save(key, obj, new):
    form = request.form
    if key == 'students':
        if new and form.get('consent') != 'yes':
            raise ValueError('Konfirmasi persetujuan responden diperlukan.')
        code = _field('code', 64)
        if not PSEUDONYM.fullmatch(code):
            raise ValueError('Gunakan ID pseudonim (1–4 huruf kapital diikuti 3–12 digit, misalnya A001).')
        if not new and applicant_review_enabled() and obj.code != code:
            if Assessment.query.filter_by(student_id=obj.id).first():
                raise ValueError('Kode alternatif yang sudah dinilai tidak dapat diubah.')
            if form.get('consent') != 'yes':
                raise ValueError('Periksa kembali persetujuan untuk kode alternatif baru.')
            db.session.execute(db.delete(REVIEW).where(REVIEW.c.student_id == obj.id))
        obj.code = code
    elif key == 'criteria':
        code = valid_code(_field('code', 64))
        if code.casefold() in ('consent', 'id_alternatif', 'csrf_token', 'model_run'):
            raise ValueError('Kode ini dicadangkan untuk formulir atau impor.')
        existing = db.session.scalar(db.select(Criterion).where(db.func.lower(Criterion.code) == code.lower()))
        if existing is not None and (new or existing.id != obj.id):
            raise ValueError('Kode kriteria sudah dipakai.')
        obj.code, obj.name = code, _field('name', 120)
        obj.weight, obj.kind = positive_weight(form.get('weight')), _choice('kind', KINDS)
    elif key == 'scales':
        criterion = _parent(Criterion, 'criterion_id')
        if not new and criterion.id != obj.criterion_id:
            raise ValueError('Kriteria aturan lama tidak dapat dipindahkan.')
        score = form.get('score', type=int)
        if score not in range(1, 6):
            raise ValueError('Skor harus bilangan bulat 1–5.')
        rule = _scale_rule()
        _check_scales(criterion, obj.id, rule, score)
        obj.criterion, obj.rule, obj.score = criterion, rule, score
    else:
        student, criterion = _parent(Student, 'student_id'), _parent(Criterion, 'criterion_id')
        if applicant_review_enabled() and not db.session.scalar(approved_students().where(Student.id == student.id)):
            abort(404, description='Alternatif tidak ditemukan dalam lingkup penilaian.')
        if not new and (obj.student_id, obj.criterion_id) != (student.id, criterion.id):
            raise ValueError('Pasangan alternatif dan kriteria tidak dapat dipindahkan.')
        text = raw_text(form.get('raw_value'))
        convert(criterion_spec(criterion), text)
        obj.student, obj.criterion, obj.raw_value = student, criterion, text
    db.session.add(obj)


def _remove(key, obj):
    if key == 'criteria' and Assessment.query.filter_by(criterion_id=obj.id).first():
        raise ValueError('Kriteria yang masih dipakai untuk penilaian tidak dapat dihapus.')
    if key == 'scales':
        _check_scales(obj.criterion, obj.id)
    if key == 'students' and applicant_review_enabled() and Assessment.query.filter_by(student_id=obj.id).first():
        raise ValueError('Alternatif dengan penilaian tersimpan tidak dapat dihapus.')
    db.session.delete(obj)


def _form(key, action, obj, error=None):
    template = 'manage_delete.html' if action == 'delete' else 'manage_form.html'
    criteria = (Criterion.query.options(selectinload(scale_relation())).order_by(Criterion.code).all()
                if key in ('scales', 'assessments') and action != 'delete' else [])
    students = []
    if key == 'assessments' and action != 'delete':
        query = Student.query.order_by(Student.code)
        if applicant_review_enabled():
            query = query.where(Student.id.in_(approved_students()))
        students = query.all()
    values = {}
    if obj is not None:
        for name in ('username', 'role', 'code', 'name', 'weight', 'kind', 'criterion_id', 'student_id', 'score', 'raw_value'):
            if hasattr(obj, name):
                values[name] = getattr(obj, name)
        if key == 'scales':
            values.update(obj.rule)
    if request.method == 'POST':
        if key == 'scales':
            values.update(min_inclusive=False, max_inclusive=False, integer=False)
        values.update({k: v for k, v in request.form.items() if k not in ('csrf_token', 'password')})
    review_status = (review_statuses().get(obj.id, 'pending') if key == 'students' and action == 'edit'
                     and obj is not None and applicant_review_enabled() else None)
    return render_template(template, key=key, resource=_resource(key), action=action, obj=obj,
                           v=values, criteria=criteria, error=error,
                           review_status=review_status, review_labels=REVIEW_LABELS,
                           student_choices=[(s.id, s.code) for s in students],
                           rules_for=rules_for, criterion_choices=[(c.id, f'{c.code} · {c.name}') for c in criteria],
                           details=_row(key, obj) if action == 'delete' else (), display_rule=display_rule), (400 if error else 200)


def _dispatch(key, action, item_id=None):
    if key == 'users':
        return manage_user(action, item_id)
    review = applicant_review_enabled() and key in ('students', 'assessments')
    if review:
        require_review_store()
    if action == 'list':
        return _listing(key)
    model = scale_model() if key == 'scales' else RESOURCES[key].model
    if item_id is not None and not 0 < item_id <= 2**63 - 1:
        abort(404)
    def target():
        if item_id is None:
            return None
        if review and key == 'assessments':
            return db.one_or_404(db.select(Assessment).where(Assessment.id == item_id,
                                    Assessment.student_id.in_(approved_students())))
        return db.get_or_404(model, item_id)

    obj = target()
    if request.method == 'GET':
        return _form(key, action, obj)

    def save():
        if action == 'delete':
            _remove(key, obj)
        else:
            _save(key, obj if obj is not None else model(), obj is None)

    try:
        if applicant_review_enabled() and key in ('students', 'assessments'):
            # Serialize with role changes, review decisions, and scoring/deletion.
            with account_write():
                actor = _actor()
                if actor.role != _resource(key).role:
                    abort(403)
                obj = target()
                save()
        else:
            save()
            db.session.commit()
    except (ValueError, IntegrityError) as exc:
        db.session.rollback()
        error = str(exc) if isinstance(exc, ValueError) else 'Data ganda atau masih dirujuk; perubahan tidak disimpan.'
        return _form(key, action, obj, error)
    flash('Data dihapus.' if action == 'delete' else 'Data disimpan.', 'success')
    return redirect(url_for(f'manage.{key}'))


@roles('admin', 'penilai')
def _students(key, action, item_id=None):
    if g.user.role != _resource(key).role:
        abort(403)
    return _dispatch(key, action, item_id)


@bp.post('/students/<int:item_id>/review')
@roles('admin')
def students_review(item_id):
    if not applicant_review_enabled() or not 0 < item_id <= 2**63 - 1:
        abort(404)
    status = request.form.get('status')
    if status not in REVIEW_LABELS:
        abort(400, description='Status administrasi tidak valid.')
    try:
        with account_write():
            _actor(admin=True)
            require_review_store()
            student = db.get_or_404(Student, item_id)
            if request.form.get('code') != student.code:
                abort(409, description='Kode alternatif berubah. Muat ulang halaman.')
            if status == 'pending':
                db.session.execute(db.delete(REVIEW).where(REVIEW.c.student_id == item_id))
            else:
                if request.form.get('checked_external') != 'yes' or not PSEUDONYM.fullmatch(student.code):
                    abort(400, description='Periksa berkas di luar aplikasi dan gunakan kode pseudonim.')
                values = {'student_code': student.code, 'status': status}
                db.session.execute(insert(REVIEW).values(student_id=item_id, **values)
                    .on_conflict_do_update(index_elements=[REVIEW.c.student_id], set_=values))
    except ValueError as err:
        abort(400, description=str(err))
    flash('Status administrasi disimpan.', 'success')
    return redirect(url_for('manage.students_edit', item_id=item_id))


def _register(key, resource):
    # Endpoint eksplisit per koleksi; otorisasi melindungi GET dan POST.
    for action, path in [('list', ''), ('new', '/new'), ('edit', '/<int:item_id>/edit'), ('delete', '/<int:item_id>/delete')]:
        endpoint = key if action == 'list' else f'{key}_{action}'
        bp.add_url_rule(f'/{key}{path}', endpoint, _students if key == 'students' else roles(resource.role)(_dispatch),
                        defaults={'key': key, 'action': action}, methods=['GET'] if action == 'list' else ['GET', 'POST'])


for _key, _definition in RESOURCES.items():
    _register(_key, _definition)


@bp.route('/users/<int:item_id>/reset', methods=['GET', 'POST'])
@roles('admin')
def users_reset(item_id):
    return manage_user('reset', item_id)
