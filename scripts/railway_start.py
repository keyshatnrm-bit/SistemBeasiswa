"""Idempotent Railway bootstrap: schema, synthetic demo fixture, accounts, and ML bundle."""
import os
import random
from pathlib import Path

from ml.engine import train
from ml.option_b import CATEGORY_SCORES, FEATURES
from app.accounts import account_write, add_account
from app.intake import REVIEW
from app.modelio import active_bundle, publish
from app.store import Criterion, Student, Assessment, User, db, _Seed, spec

BANNER = 'DEMO AKADEMIK — DATA SINTETIS, BUKAN KEPUTUSAN PENERIMAAN RESMI.'

def initialize(app, data):
    with app.app_context():
        from sqlalchemy import inspect
        from app.relational import initialize as init_schema
        init_schema(option_b=True)
        REVIEW.create(db.engine, checkfirst=True)
        seed_accounts()
        if Student.query.count() == 0:
            seed_demo()
        if active_bundle() is None:
            codes = [f'QA{i:03d}' for i in range(64)]
            rows = [[CATEGORY_SCORES[c][random.Random(17 + i).choice(tuple(CATEGORY_SCORES[c]))]
                     for c in FEATURES] for i in range(64)]
            bundle, report = train(codes, rows, spec(), seed=17)
            publish(bundle, report, 'kelompok')
        app.jinja_env.globals['railway_demo_banner'] = BANNER

def seed_accounts():
    required = {'admin': os.environ.get('ADMIN_PASSWORD'), 'penilai': os.environ.get('PENILAI_PASSWORD'), 'pimpinan': os.environ.get('PIMPINAN_PASSWORD')}
    if any(not value for value in required.values()):
        raise RuntimeError('ADMIN_PASSWORD, PENILAI_PASSWORD, PIMPINAN_PASSWORD wajib diisi.')
    with account_write():
        for role, password in required.items():
            if db.session.scalar(db.select(User.id).where(User.username == role)) is None:
                add_account(role, role, password, password)

def seed_demo():
    rng = random.Random(17)
    criteria = {c.code: c.id for c in Criterion.query}
    for i in range(64):
        student = Student(code=f'QA{i:03d}')
        db.session.add(student)
        db.session.flush()
        values = {c: rng.choice(tuple(CATEGORY_SCORES[c])) for c in FEATURES}
        for code, value in values.items():
            db.session.add(Assessment(student_id=student.id, criterion_id=criteria[code], raw_value=value))
        db.session.execute(REVIEW.insert().values(student_id=student.id, student_code=student.code, status='approved'))
    db.session.commit()
