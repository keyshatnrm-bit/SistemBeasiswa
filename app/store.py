"""Penyimpanan parameter, nilai mentah, dan hasil. Fungsi tidak melakukan commit."""

import hashlib
import json
import math
import re
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import selectinload


db = SQLAlchemy()
ROLES = ('admin', 'penilai', 'pimpinan')
KINDS = ('benefit', 'cost')


@event.listens_for(Engine, 'connect')
def _sqlite_foreign_keys(connection, _record):
    if isinstance(connection, sqlite3.Connection):
        # SQLite mengabaikan FK kecuali diaktifkan untuk setiap koneksi.
        cursor = connection.cursor()
        try:
            cursor.execute('PRAGMA foreign_keys=ON')
        finally:
            cursor.close()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(16), nullable=False)
    __table_args__ = (db.CheckConstraint("role IN ('admin','penilai','pimpinan')"),)


class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(64), nullable=False, unique=True)


class Criterion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(64), nullable=False, unique=True)
    name = db.Column(db.String(120), nullable=False)
    weight = db.Column(db.Double(asdecimal=False), nullable=False)
    kind = db.Column(db.String(8), nullable=False)
    scales = db.relationship('Scale', cascade='all, delete-orphan', back_populates='criterion', passive_deletes=True)
    __table_args__ = (db.CheckConstraint('weight > 0'), db.CheckConstraint("kind IN ('benefit','cost')"))


class Scale(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    criterion_id = db.Column(db.Integer, db.ForeignKey('criterion.id', ondelete='CASCADE'), nullable=False, index=True)
    score = db.Column(db.Integer, nullable=False)
    rule = db.Column(db.JSON, nullable=False)
    criterion = db.relationship('Criterion', back_populates='scales')
    __table_args__ = (db.CheckConstraint('score IN (1,2,3,4,5)'),)


class Assessment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('student.id', ondelete='CASCADE'), nullable=False)
    criterion_id = db.Column(db.Integer, db.ForeignKey('criterion.id', ondelete='RESTRICT'), nullable=False, index=True)
    raw_value = db.Column(db.String(160), nullable=False)
    student = db.relationship('Student')
    criterion = db.relationship('Criterion')
    __table_args__ = (db.UniqueConstraint('student_id', 'criterion_id'),)


def _now():
    return datetime.now(UTC)


class WPRun(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    signature = db.Column(db.String(64), nullable=False)
    payload = db.Column(db.JSON, nullable=False)


    @property
    def has_results(self):
        return isinstance(self.payload, dict) and isinstance(self.payload.get('rows'), list)


class Prediction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_now)
    signature = db.Column(db.String(64), nullable=False)
    label = db.Column(db.String(80), nullable=False)


class _Seed(db.Model):
    __tablename__ = 'parameter_seed'
    key = db.Column(db.String(64), primary_key=True)


def _range(lo, hi, left=True, right=False, integer=False):
    return {'type': 'range', 'min': lo, 'max': hi, 'min_inclusive': left,
            'max_inclusive': right, 'integer': integer}


def _categories(items):
    return [(score, {'type': 'category', 'value': value}) for value, score in items]


def relational():
    from flask import current_app
    return current_app.config.get('SCHEMA_RELATIONAL', False)


def scale_model():
    if relational():
        from .relational import ScaleRule
        return ScaleRule
    return Scale


def scale_relation():
    return Criterion.rules_v2 if relational() else Criterion.scales


def rules_for(criterion):
    return getattr(criterion, scale_relation().key)


def run_model():
    if relational():
        from .relational import Run
        return Run
    return WPRun


def freeze_run(sig, payload):
    if relational():
        return run_model().freeze(sig, payload)
    return WPRun(signature=sig, payload=payload)


UAS_WEIGHTS = {'C1': 20, 'C2': 30, 'C3': 20, 'C4': 15, 'C5': 15}
OPTION_B_SEED = 'parameter-option-b-draft-v1'


def seed_parameters(*, uas=False, option_b=False):
    """Instal satu profil awal; profil UAS hanya untuk basis latihan baru."""
    if uas and option_b:
        raise ValueError('Pilih satu profil parameter.')
    key = OPTION_B_SEED if option_b else ('parameter-uas-draft-v1' if uas else 'parameter-kelompok-v1')
    if db.session.get(_Seed, key) is not None:
        return
    if (uas or option_b) and (db.session.scalar(db.select(_Seed.key).limit(1)) is not None or
                db.session.scalar(db.select(Criterion.id).limit(1)) is not None or
                db.session.scalar(db.select(Student.id).limit(1)) is not None or
                db.session.scalar(db.select(run_model().id).limit(1)) is not None):
        raise ValueError('Profil UAS memerlukan database latihan baru yang kosong.')
    if not (uas or option_b) and any(db.session.get(_Seed, name) is not None
                                   for name in ('parameter-uas-draft-v1', OPTION_B_SEED)):
        return
    if option_b:
        from ml.option_b import CATEGORY_SCORES, FEATURES, NAMES, WEIGHTS
        defaults = tuple((code, NAMES[code], WEIGHTS[code], 'benefit',
                          [(score, {'type': 'category', 'value': value}) for value, score in CATEGORY_SCORES[code].items()])
                         for code in FEATURES)
    else:
        defaults = (
         ('C1', 'IPK', 4, 'benefit', [(i + 1, _range(lo, hi, right=i == 4))
         for i, (lo, hi) in enumerate(zip([0, 3, 3.25, 3.5, 3.75], [3, 3.25, 3.5, 3.75, 4]))]),
        ('C2', 'Penghasilan orang tua per bulan', 3, 'cost', [(i + 1, _range(lo, hi, left=i == 0, right=hi is not None))
         for i, (lo, hi) in enumerate(zip([0, 1000000, 2000000, 3000000, 5000000], [1000000, 2000000, 3000000, 5000000, None]))]),
        ('C3', 'Jumlah tanggungan keluarga', 3, 'benefit', [(i, _range(i, i if i < 5 else None,
         right=i < 5, integer=True)) for i in range(1, 6)]),
        ('C4', 'Prestasi', 5, 'benefit', _categories([
            ('Tidak ada', 1), ('Tingkat Jurusan/Fakultas', 2), ('Tingkat Universitas', 2),
            ('Tingkat Regional/Provinsi', 3), ('Tingkat Nasional', 4), ('Tingkat Internasional', 5)])),
        ('C5', 'Keaktifan organisasi', 4, 'benefit', _categories([
            ('Tidak mengikuti organisasi', 1), ('Anggota pasif', 2), ('Anggota aktif', 3),
            ('Pengurus / Koordinator Divisi', 4), ('Pengurus Inti (Ketua / Wakil / Sekretaris / Bendahara)', 5)])),
    )
    for code, name, weight, kind, rules in defaults:
        if Criterion.query.filter_by(code=code).first() is None:
            db.session.add(Criterion(code=code, name=name, weight=(WEIGHTS[code] if option_b else (UAS_WEIGHTS[code] if uas else weight)), kind=kind,
                                     **{scale_relation().key: [scale_model()(score=s, rule=r) for s, r in rules]}))
    db.session.add(_Seed(key=key))
    db.session.flush()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def criterion_spec(criterion):
    scales = [dict(scale.rule, score=scale.score) for scale in rules_for(criterion)]
    return {'code': criterion.code, 'name': criterion.name, 'weight': float(criterion.weight),
            'kind': criterion.kind, 'scales': sorted(scales, key=lambda rule: (rule['score'], _canonical(rule)))}


def spec():
    criteria = Criterion.query.options(selectinload(scale_relation())).order_by(Criterion.code).all()
    return [criterion_spec(c) for c in criteria]


def signature(columns=None):
    """Sidik konfigurasi, bukan sidik dataset/peserta atau versi model ML."""
    return hashlib.sha256(_canonical(spec() if columns is None else columns).encode('utf-8')).hexdigest()


def valid_code(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value):
        raise ValueError('Gunakan kode 1–64 karakter: huruf Latin, angka, garis bawah atau tanda hubung.')
    return value


def raw_text(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError('Nilai mentah harus berupa angka atau kategori.')
    text = str(value).strip()
    if not text or len(text) > 160:
        raise ValueError('Nilai mentah wajib diisi (maksimum 160 karakter).')
    return text


def number(value):
    try:
        result = Decimal(raw_text(value))
    except InvalidOperation:
        raise ValueError('Gunakan angka tanpa pemisah ribuan dan titik untuk desimal.') from None
    if not result.is_finite():
        raise ValueError('Angka harus berhingga.')
    return result


def positive_weight(value):
    n = float(number(value))
    if not math.isfinite(n) or n <= 0:
        raise ValueError('Bobot harus positif dan berhingga.')
    return n


def category_key(value):
    return re.sub(r'\s*/\s*', '/', ' '.join(value.split()).casefold())


def _matches(rule, text):
    if rule['type'] == 'category':
        return category_key(text) == category_key(rule['value'])
    if rule['type'] != 'range':
        raise ValueError('Tipe skala tidak dikenal.')
    n = number(text)
    if rule['integer'] and n != n.to_integral_value():
        return False
    lo, hi = rule['min'], rule['max']
    if lo is not None and (n < number(lo) or (n == number(lo) and not rule['min_inclusive'])):
        return False
    if hi is not None and (n > number(hi) or (n == number(hi) and not rule['max_inclusive'])):
        return False
    return True


def convert(criterion_dict, raw_value):
    """Tepat satu aturan harus cocok. Skor cost tidak dibalik di sini."""
    text = raw_text(raw_value)
    matches = [r['score'] for r in criterion_dict['scales'] if _matches(r, text)]
    if len(matches) != 1 or type(matches[0]) is not int or not 1 <= matches[0] <= 5:
        raise ValueError(f"{criterion_dict['code']}: nilai harus cocok dengan tepat satu aturan skala (skor 1–5).")
    return matches[0]


def matrix(columns=None):
    if columns is None:
        columns = spec()
    students = Student.query.order_by(Student.code).all()
    if students and not columns:
        raise ValueError('Belum ada kriteria.')
    values = {(sid, code): raw for sid, code, raw in db.session.execute(
        db.select(Assessment.student_id, Criterion.code, Assessment.raw_value).join(Criterion)
    )}
    rows = []
    for student in students:
        row = []
        for c in columns:
            raw = values.get((student.id, c['code']))
            if raw is None:
                raise ValueError(f"Penilaian belum lengkap: {student.code}, {c['code']}.")
            try:
                row.append(convert(c, raw))
            except ValueError as exc:
                raise ValueError(f"Penilaian tidak valid: {student.code}, {c['code']}. {exc}") from exc
        rows.append(row)
    return [s.code for s in students], rows


def add_records(records):
    """Panggil hanya setelah memeriksa persetujuan. Satu batch, tanpa commit."""
    columns = {c['code']: c for c in spec()}
    ids = dict(db.session.execute(db.select(Criterion.code, Criterion.id)).all())
    used = set(db.session.scalars(db.select(Student.code)))
    prepared = []
    for code, raw in records:
        valid_code(code)
        if code in used:
            raise ValueError(f'Kode alternatif ganda: {code}.')
        if not columns or not isinstance(raw, dict) or raw.keys() != columns.keys():
            raise ValueError(f'{code}: isi semua dan hanya kriteria aktif.')
        used.add(code)
        student = Student(code=code)
        prepared.append(student)
        for key, c in columns.items():
            text = raw_text(raw[key])
            convert(c, text)
            prepared.append(Assessment(student=student, criterion_id=ids[key], raw_value=text))
    # Tidak ada baris parsial dalam sesi sekalipun validasi baris terakhir gagal.
    db.session.add_all(prepared)
