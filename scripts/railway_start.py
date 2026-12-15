"""Idempotent Railway bootstrap using synthetic data only."""
import hashlib
import json
import os
import random
import platform
from statistics import median
from werkzeug.security import check_password_hash
from importlib.metadata import version

from ml.engine import rank, train
from ml.option_b import CATEGORY_SCORES, FEATURES
from app.accounts import account_write, add_account
from app.intake import REVIEW, ranking_matrix
from app.store import (Assessment, Criterion, Student, User, _Seed, db, freeze_run,
                       run_model, signature, spec)

MARKER = 'railway-synthetic-demo-v1'
RESET_MARKER = 'railway-operator-password-reset-v1'
BANNER = 'DEMO AKADEMIK — DATA SINTETIS, BUKAN KEPUTUSAN PENERIMAAN RESMI.'


def technical_rows():
    rng = random.Random(17)
    categories = [tuple(CATEGORY_SCORES[code]) for code in FEATURES]
    rows = {f'QA{i:03d}': tuple(rng.choice(values) for values in categories) for i in range(64)}
    rows['QA000'] = (*rows['QA000'][:-1], categories[-1][0])
    rows['QA001'] = (*rows['QA000'][:-1], categories[-1][-1])
    return rows


def initialize(app, data):
    with app.app_context():
        from app.relational import initialize as init_schema
        init_schema(option_b=True)
        REVIEW.create(db.engine, checkfirst=True)
        if db.session.get(_Seed, MARKER) is None:
            seed_accounts()
            seed_demo()
            seed_wp_and_model()
            db.session.add(_Seed(key=MARKER))
            if os.environ.get('RAILWAY_RESET_PASSWORDS') == '1':
                db.session.add(_Seed(key=RESET_MARKER))
            db.session.commit()
        elif not db.session.scalar(db.select(User.id).limit(1)):
            raise RuntimeError('Railway demo marker exists but accounts are missing; refusing reset.')
        else:
            if os.environ.get('RAILWAY_RESET_PASSWORDS') == '1' and db.session.get(_Seed, RESET_MARKER) is None:
                reset_operator_passwords()
            # Rebuild trusted inference in memory after every process restart.
            seed_wp_and_model(train_only=True)
        app.jinja_env.globals['railway_demo_banner'] = BANNER


def seed_accounts():
    passwords = {
        'admin': os.environ.get('ADMIN_PASSWORD'),
        'penilai': os.environ.get('PENILAI_PASSWORD'),
        'pimpinan': os.environ.get('PIMPINAN_PASSWORD'),
    }
    if any(not value or len(value) < 12 for value in passwords.values()):
        raise RuntimeError('All deployment passwords must be distinct and at least 12 characters.')
    if len(set(passwords.values())) != 3:
        raise RuntimeError('Deployment passwords must be distinct.')
    with account_write():
        for role, password in passwords.items():
            if db.session.scalar(db.select(User.id).where(User.username == role)) is None:
                add_account(role, role, password, password)


def reset_operator_passwords():
    passwords = {
        'admin': os.environ.get('ADMIN_PASSWORD'),
        'penilai': os.environ.get('PENILAI_PASSWORD'),
        'pimpinan': os.environ.get('PIMPINAN_PASSWORD'),
    }
    if any(not value or len(value) < 12 for value in passwords.values()):
        raise RuntimeError('All deployment passwords must be distinct and at least 12 characters.')
    if len(set(passwords.values())) != 3:
        raise RuntimeError('Deployment passwords must be distinct.')
    from app.security import account_hash, retire_sessions
    users = {user.username: user for user in db.session.scalars(db.select(User).where(User.username.in_(passwords)))}
    if set(users) != set(passwords):
        raise RuntimeError('Required operator accounts missing; refusing password reset.')
    for username, password in passwords.items():
        user = users[username]
        user.password_hash = account_hash(password, password)
        retire_sessions(user)
        if not check_password_hash(user.password_hash, password):
            raise RuntimeError('Password reset verification failed.')
    db.session.add(_Seed(key=RESET_MARKER))
    db.session.commit()


def seed_demo():
    rows = technical_rows()
    criteria = {c.code: c.id for c in Criterion.query}
    for code, values in rows.items():
        student = Student(code=code)
        db.session.add(student)
        db.session.flush()
        for criterion, value in zip(FEATURES, values):
            db.session.add(Assessment(student_id=student.id, criterion_id=criteria[criterion], raw_value=value))
        db.session.execute(REVIEW.insert().values(student_id=student.id, student_code=code, status='approved'))


def seed_wp_and_model(train_only=False):
    specs = spec()
    fixture = technical_rows()
    codes = list(fixture)
    matrix = [[CATEGORY_SCORES[c][value] for c, value in zip(FEATURES, fixture[code])] for code in codes]
    actual_codes, actual_matrix = ranking_matrix(specs)
    if actual_codes != codes or actual_matrix != matrix:
        raise RuntimeError('Synthetic fixture mismatch between database and training matrix.')
    results = rank(codes, matrix, specs)
    threshold = median(row['s'] for row in results)
    payload = {'specs': specs, 'rows': [dict(row, label=int(row['s'] >= threshold)) for row in results],
               'threshold': threshold, 'model_run': 'railway-synthetic-demo-v1',
               'basis': 'median_seluruh_alternatif', 'matrix': dict(zip(codes, matrix))}
    if not train_only:
        db.session.add(freeze_run(signature(specs), payload))

    bundle, metrics = train(codes, matrix, specs, seed=17)
    run_id = hashlib.sha256(b'railway-synthetic-demo-v1').hexdigest()[:32]
    bundle.update(run_id=run_id, cohort='kelompok', parameter_signature=signature(specs))
    app = __import__('flask').current_app
    app.extensions['portable_group'] = (run_id, bundle)
    app.config['PORTABLE_METRICS'] = json.dumps(metrics, ensure_ascii=False).encode()
    app.config['RAILWAY_DEMO_MODEL'] = bundle
