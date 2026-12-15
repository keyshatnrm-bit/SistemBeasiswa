"""Impor salinan kerja berpseudonim. Sumber dan bukti persetujuan tetap di luar aplikasi."""
import csv
import io
import re
import warnings
from contextlib import closing
from zipfile import ZipFile

from flask import (Blueprint, Response, abort, current_app, flash, has_request_context, redirect,
                   render_template_string, request, url_for)
from openpyxl import Workbook, load_workbook
from sqlalchemy import MetaData, inspect
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .security import applicant_review_enabled, roles
from .store import (Assessment, Criterion, Student, add_records, convert, db, matrix,
                    raw_text, signature, spec)

bp = Blueprint('intake', __name__)
MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10_000
MAX_EXPANDED = 32 * 1024 * 1024
ID = 'id_alternatif'
CONSENT = 'consent'
PSEUDONYM = re.compile(r'[A-Z]{1,4}[0-9]{3,12}')


class IntakeError(ValueError):
    """Pesan aman untuk ditampilkan; jangan sertakan nama berkas atau isi sel."""


# Separate metadata keeps legacy init, v2 migration, and snapshot table checks intact.
# ponytail: current decision only; add a review history when process/evidence rules are approved.
REVIEW = db.Table('applicant_review', MetaData(),
                  db.Column('student_id', db.ForeignKey(Student.id, ondelete='CASCADE'), primary_key=True),
                  db.Column('student_code', db.String(16), nullable=False),
                  db.Column('status', db.String(8), nullable=False),
                  db.CheckConstraint("status IN ('approved','rejected')"))
REVIEW_LABELS = {'pending': 'Belum terverifikasi', 'approved': 'Lolos administrasi',
                 'rejected': 'Tidak lolos administrasi'}


def require_review_store():
    if db.engine.dialect.name != 'sqlite' or not inspect(db.session.connection()).has_table(REVIEW.name):
        message = 'Basis data latihan verifikasi belum disiapkan.'
        if has_request_context():
            abort(503, description=message)
        raise IntakeError(message)


def approved_students():
    return db.select(Student.id).join(REVIEW, (REVIEW.c.student_id == Student.id)
                                     & (REVIEW.c.student_code == Student.code)).where(REVIEW.c.status == 'approved')


def review_statuses():
    require_review_store()
    return dict(db.session.execute(db.select(REVIEW.c.student_id, REVIEW.c.status).join(
        Student, (REVIEW.c.student_id == Student.id) & (REVIEW.c.student_code == Student.code))).all())


def ranking_matrix(specs):
    if not applicant_review_enabled():
        return matrix(specs)
    require_review_store()
    # One statement reads the approval and all raw values in the same snapshot.
    required = {c['code']: c for c in specs}
    rows = db.session.execute(db.select(Student.code, Criterion.code, Assessment.raw_value)
        .outerjoin(Assessment, Assessment.student_id == Student.id)
        .outerjoin(Criterion, Criterion.id == Assessment.criterion_id)
        .where(Student.id.in_(approved_students())).order_by(Student.code))
    values = {}
    for code, criterion, raw in rows:
        scores = values.setdefault(code, {})
        if criterion in required:
            scores[criterion] = convert(required[criterion], raw)
    if values and (not required or any(scores.keys() != required.keys() for scores in values.values())):
        raise IntakeError('Lengkapi penilaian semua alternatif yang lolos administrasi.')
    return list(values), [[scores[c] for c in required] for scores in values.values()]


def _csv_rows(data):
    try:
        stream = io.StringIO(data.decode('utf-8-sig'), newline='')
        # Header kanonik tidak memuat pemisah. Jangan tebak format dari nilai peserta.
        delimiter = ';' if ';' in stream.readline() else ','
        stream.seek(0)
        yield from csv.reader(stream, delimiter=delimiter, strict=True)
    except (UnicodeError, csv.Error):
        raise IntakeError('CSV tidak valid. Gunakan UTF-8 dan pemisah koma atau titik koma.') from None


def _xlsx_rows(data):
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            parts = archive.infolist()
            if len(parts) > 512 or sum(p.file_size for p in parts) > MAX_EXPANDED:
                raise IntakeError('Isi XLSX terlalu besar. Bagi salinan kerja menjadi beberapa berkas.')
        # Parser dapat menulis nilai sel rusak ke peringatan. Jangan teruskan ke log.
        with warnings.catch_warnings():
            warnings.simplefilter('error', UserWarning)
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
            with closing(book):
                if len(book.sheetnames) != 1 or not book.worksheets or book.worksheets[0].sheet_state != 'visible':
                    raise IntakeError('XLSX harus memiliki tepat satu lembar kerja terlihat, tanpa lembar lain.')
                sheet = book.worksheets[0]
                sheet.reset_dimensions()  # Jangan abaikan data di luar dimensi yang dideklarasikan.
                for n, cells in enumerate(sheet.rows, 1):
                    if any(c.data_type in ('f', 'e') for c in cells):
                        raise IntakeError(f'Baris {n}: gunakan nilai biasa, bukan rumus atau galat Excel.')
                    yield [c.value for c in cells]
    except IntakeError:
        raise
    except Exception:
        # Pembaca ZIP/XML/OOXML memiliki berbagai jenis galat yang memuat isi masukan.
        raise IntakeError('XLSX rusak, terkunci, atau tidak didukung.') from None


def _columns(specs):
    codes = [c['code'] for c in specs]
    headers = [ID, CONSENT, *codes]
    if not codes or len(set(h.casefold() for h in headers)) != len(headers):
        raise IntakeError('Periksa konfigurasi: kriteria kosong atau kode kolom bertabrakan.')
    return headers


def _value(criterion, value, row):
    code = criterion['code']  # kode konfigurasi server, bukan header bebas dari unggahan
    try:
        text = raw_text(value)
        if any(r['type'] == 'range' for r in criterion['scales']):
            if not re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?', text):
                raise ValueError
        convert(criterion, text)  # Tepat satu aturan aktif; tidak menggandakan tabel skala.
        return text
    except IntakeError:
        raise
    except ValueError:
        raise IntakeError(f'Baris {row}, {code}: nilai kosong, format salah, atau tidak cocok dengan satu skala aktif.') from None


def stage_upload(filename, data, specs, *, scores_only=False):
    """Validasi seluruh bytes tanpa I/O basis data; hasil (nomor baris, kode, nilai mentah)."""
    specs = list(specs)
    expected = _columns(specs)
    if scores_only:
        expected.remove(CONSENT)
    if not data or len(data) > MAX_BYTES:
        raise IntakeError('Berkas kosong atau lebih dari 5 MiB.')
    _, dot, extension = (filename or '').lower().rpartition('.')
    suffix = extension if dot else ''
    if suffix not in ('csv', 'xlsx'):
        raise IntakeError('Pilih berkas CSV atau XLSX.')
    seen = set()
    records = []
    with closing((_csv_rows if suffix == 'csv' else _xlsx_rows)(data)) as rows:
        header = [v.strip() if isinstance(v, str) else '' for v in next(rows, ())]
        if len(header) != len(expected) or set(header) != set(expected):
            raise IntakeError(f'Header harus memuat tepat kolom berikut: {", ".join(expected)}.')
        for n, cells in enumerate(rows, 2):
            if n > MAX_ROWS + 1:
                raise IntakeError('Batas 10.000 baris data per berkas terlampaui.')
            if not cells or all(v is None for v in cells):
                continue
            if len(cells) != len(header):
                raise IntakeError(f'Baris {n}: jumlah kolom tidak sesuai header.')
            row = dict(zip(header, cells))
            if not scores_only:
                consent = row[CONSENT]
                if not isinstance(consent, str) or consent.strip().lower() != 'ya':
                    raise IntakeError(f'Baris {n}: persetujuan eksplisit diperlukan. Tidak ada baris disimpan.')
            identifier = row[ID]
            code = identifier.strip() if isinstance(identifier, str) else ''
            if not PSEUDONYM.fullmatch(code):
                raise IntakeError(f'Baris {n}: gunakan ID pseudonim dengan 1–4 huruf kapital diikuti 3–12 digit, bukan identitas asli.')
            if code in seen:
                raise IntakeError(f'Baris {n}: ID pseudonim ganda dalam berkas.')
            raw = {c['code']: _value(c, row[c['code']], n) for c in specs}
            records.append((n, code, raw))
            seen.add(code)
    if not records:
        raise IntakeError('Berkas tidak berisi baris data.')
    return records


# Tampilan milik blueprint ini; navigasi dan token memakai template induk aplikasi.
_FORM = '''{% extends "base.html" %}{% block title %}Impor penilaian{% endblock %}{% block content %}
<h1>Impor penilaian</h1>
{% if not review or scores_only %}<p>Unggah salinan berpseudonim, bukan ekspor asli formulir. Hapus nama, kontak dan kolom pendukung.</p>
<p>Header aktif: <code>{{ headers|join(',') }}</code>. Urutan kolom boleh berbeda.</p>
{% if scores_only %}<p>Hanya untuk kandidat yang sudah lolos administrasi. Impor tidak membuat kandidat atau menimpa nilai.</p>
{% else %}<p>Gunakan ID dengan awalan 1–4 huruf kapital dan 3–12 digit. Isi <code>consent</code> dengan <strong>ya</strong>
   hanya setelah memeriksa persetujuan asli. Satu baris tidak valid membatalkan seluruh impor.</p>{% endif %}{% endif %}
{% if error %}<p role="alert" class="alert alert-danger">{{ error }}</p>{% endif %}
{% if review and not scores_only %}<p class="alert alert-info">Impor yang membuat alternatif dinonaktifkan. Admin mengelola alternatif; penilai mengisi penilaian melalui menu Kelola data.</p>
{% elif config.RESEARCH_DESKTOP %}<p class="alert alert-info">Impor dinonaktifkan pada salinan penelitian. Untuk perubahan, gunakan RUN_DEMO.bat.</p>{% else %}
<form method="post" enctype="multipart/form-data" class="panel">
  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
  <label for="file">Salinan CSV (UTF-8) atau XLSX (satu lembar; tanpa rumus)</label>
  <input class="form-control my-2" id="file" type="file" name="file" accept=".csv,.xlsx" required>
  <button class="btn btn-primary">Validasi dan simpan</button>
</form>{% endif %}
<h2 class="mt-3">Unduh skor saat ini</h2>
<p>Hanya ID dan skor kriteria, tanpa nilai mentah. Simpan di lokasi terbatas di luar Git.</p>
<a href="{{ url_for('intake.export_scores', fmt='csv') }}">Unduh CSV</a> ·
<a href="{{ url_for('intake.export_scores', fmt='xlsx') }}">Unduh XLSX</a>
{% endblock %}'''


def _insert_assessments(records, expected_signature):
    from .accounts import _actor, account_write

    with account_write():
        if _actor().role != 'penilai':
            abort(403)
        require_review_store()
        if signature() != expected_signature:
            raise IntakeError('Parameter berubah. Muat ulang sebelum mengimpor.')
        approved = dict(db.session.execute(db.select(Student.code, Student.id)
                                           .where(Student.id.in_(approved_students()))).all())
        criteria = dict(db.session.execute(db.select(Criterion.code, Criterion.id)).all())
        for row, code, raw in records:
            student_id = approved.get(code)
            if student_id is None:
                raise IntakeError(f'Baris {row}: kandidat belum lolos administrasi atau tidak terdaftar.')
            if db.session.scalar(db.select(Assessment.id).where(Assessment.student_id == student_id).limit(1)):
                raise IntakeError(f'Baris {row}: penilaian sudah ada. Impor tidak menimpa data.')
            db.session.add_all(Assessment(student_id=student_id, criterion_id=criteria[key], raw_value=value)
                               for key, value in raw.items())


@bp.route('/import', methods=['GET', 'POST'])
@roles('penilai')
def import_file():
    review = applicant_review_enabled()
    scores_only = review and current_app.config.get('OPTION_B_DRAFT') is True
    if review and not scores_only and request.method == 'POST':
        abort(403, description='Hanya admin yang dapat menambah alternatif.')
    specs = spec()
    headers = [ID, *([] if scores_only else [CONSENT]), *(c['code'] for c in specs)]

    def form(error=None):
        return render_template_string(_FORM, headers=headers, review=review, scores_only=scores_only, error=error)

    if request.method == 'GET':
        return form()
    try:
        files = request.files.getlist('file')
        if set(request.files) != {'file'} or len(files) != 1 or not files[0].filename:
            raise IntakeError('Pilih satu berkas CSV atau XLSX.')
        file = files[0]
        records = stage_upload(file.filename, file.read(MAX_BYTES + 1), specs, scores_only=scores_only)
        if scores_only:
            _insert_assessments(records, signature(specs))
        else:
            existing = {v.casefold() for v in db.session.scalars(db.select(Student.code))}
            for n, code, _ in records:
                if code.casefold() in existing:
                    raise IntakeError(f'Baris {n}: ID sudah terdaftar. Impor tidak menimpa data.')
            add_records((code, raw) for _, code, raw in records)
            db.session.commit()
    except IntakeError as exc:
        db.session.rollback()
        return form(str(exc)), 422
    except (IntegrityError, ValueError):
        # Jangan tampilkan galat store/driver (dapat memuat kode atau parameter SQL).
        db.session.rollback()
        return form('Data ganda atau tidak lagi cocok dengan parameter aktif. Tidak ada baris disimpan.'), 422
    except SQLAlchemyError:
        db.session.rollback()
        abort(503, description='Impor gagal diselesaikan. Periksa basis data sebelum mencoba lagi.')
    flash(f'{len(records)} alternatif tersimpan.', 'success')
    return redirect(url_for('intake.import_file'))


@bp.get('/import/skor.<fmt>')
@roles('penilai')
def export_scores(fmt):
    if fmt not in ('csv', 'xlsx'):
        abort(404)
    try:
        specs = spec()
        columns = _columns(specs)[2:]
        codes, scores = ranking_matrix(specs)
    except ValueError:
        abort(422, description='Matriks belum lengkap atau skala tidak cocok. Periksa penilaian sebelum mengekspor.')
    rows = ([code, *values] for code, values in zip(codes, scores))
    header = [ID, *columns]
    if fmt == 'csv':
        text = io.StringIO(newline='')
        writer = csv.writer(text)
        writer.writerow(header)
        writer.writerows(rows)
        body = text.getvalue().encode('utf-8-sig')
        mime = 'text/csv'
    else:
        out = io.BytesIO()
        with closing(Workbook(write_only=True)) as book:
            sheet = book.create_sheet('Skor aktif')
            sheet.append(header)
            for row in rows:
                sheet.append(row)
            book.save(out)
        body = out.getvalue()
        mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    return Response(body, mimetype=mime, headers={
        'Content-Disposition': f'attachment; filename="skor-kriteria.{fmt}"',
        'X-Parameter-Signature': signature(specs),
    })
