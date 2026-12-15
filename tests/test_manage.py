"""Pemeriksaan teknis; seluruh masukan uji bersifat sintetis dan sementara."""

import secrets

import pytest


@pytest.fixture
def app(tmp_path):
    from app import create_app
    from app.store import db, seed_parameters

    instance = create_app({
        'TESTING': True, 'SECRET_KEY': secrets.token_hex(), 'MODEL_DIR': str(tmp_path),
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
    })
    with instance.app_context():
        db.create_all()
        seed_parameters()
        db.session.commit()
    return instance


def test_seed_and_boundaries(app):
    from app.store import Student, User, convert, db, seed_parameters, signature, spec

    with app.app_context():
        first = signature()
        seed_parameters()
        db.session.commit()
        assert signature() == first
        assert not Student.query.count() and not User.query.count()
        c1, c2, c3, c4, c5 = spec()
        assert [(c['code'], c['weight'], c['kind']) for c in spec()] == [
            ('C1', 4, 'benefit'), ('C2', 3, 'cost'), ('C3', 3, 'benefit'),
            ('C4', 5, 'benefit'), ('C5', 4, 'benefit'),
        ]
        assert [convert(c1, v) for v in ('0', '2.999', 3, 3.25, 3.5, 3.75, 4)] == [1, 1, 2, 3, 4, 5, 5]
        assert [convert(c2, v) for v in (0, 1000000, 1000001, 2000000, 3000000, 5000000, 5000001)] == [1, 1, 2, 2, 3, 4, 5]
        assert [convert(c3, v) for v in (1, 2, 3, 4, 5, 8)] == [1, 2, 3, 4, 5, 5]
        assert convert(c4, 'Tingkat Jurusan/Fakultas') == convert(c4, 'Tingkat Universitas') == 2
        assert convert(c5, '  Anggota aktif  ') == 3
        for criterion, bad in ((c1, -1), (c1, 4.01), (c2, 'NaN'), (c2, 'Infinity'),
                               (c3, 1.5), (c3, 0), (c4, ''), (c5, 'lain'), (c3, True)):
            with pytest.raises(ValueError):
                convert(criterion, bad)


def raw_row(**overrides):
    return dict({'C1': '3.25', 'C2': '0', 'C3': '2', 'C4': 'Tidak ada',
                 'C5': 'Anggota aktif'}, **overrides)


def test_batch_atomicity_order_and_reconversion(app):
    from app.store import (Assessment, Criterion, Student, WPRun, add_records, db,
                           matrix, seed_parameters, signature)

    with app.app_context():
        for second in [('UJI-B', raw_row(C3='1.2')), ('UJI-A', raw_row()),
                       ('UJI-B', {'C1': 3}), ('UJI-B', raw_row(C6='x'))]:
            with pytest.raises(ValueError):
                add_records([('UJI-A', raw_row()), second])
            db.session.commit()  # Bahkan bila pemanggil tidak melakukan rollback.
            assert not Student.query.count() and not Assessment.query.count()
        add_records([('UJI-B', raw_row()), ('UJI-A', raw_row(C1='4'))])
        db.session.rollback()
        assert matrix() == ([], [])
        add_records([('UJI-B', raw_row()), ('UJI-A', raw_row(C1='4'))])
        assert matrix() == (['UJI-A', 'UJI-B'], [[5, 1, 2, 1, 3], [3, 1, 2, 1, 3]])
        with pytest.raises(ValueError):
            add_records([('UJI-B', raw_row())])
        previous = signature()
        run = WPRun(signature=previous, payload={'uji': matrix()[1]})
        db.session.add(run)
        c1 = Criterion.query.filter_by(code='C1').one()
        c1.weight = 9
        db.session.commit()
        new = signature()
        assert new != previous
        next(r for r in c1.scales if r.score == 3).score = 4
        db.session.commit()
        assert signature() != new
        seed_parameters()
        assert c1.weight == 9 and matrix()[1][1][0] == 4
        assert run.signature == previous and run.payload['uji'][1][0] == 3 and run.created_at
        db.session.add(Criterion(code='Z', name='Uji', weight=1, kind='cost'))
        with pytest.raises(ValueError, match='belum lengkap'):
            matrix()


def as_role(app, role):
    from app.store import User, db
    from werkzeug.security import generate_password_hash
    password = secrets.token_urlsafe(16)
    with app.app_context():
        user = User(username='uji_' + role, role=role, password_hash=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()
    client = app.test_client()
    assert post_form(client, '/login', username='uji_' + role, password=password).status_code == 302
    return client


def post_form(client, page, **fields):
    from html.parser import HTMLParser

    class Token(HTMLParser):
        value = None

        def handle_starttag(self, tag, attrs):
            data = dict(attrs)
            if tag == 'input' and data.get('name') == 'csrf_token':
                self.value = data['value']

    form = client.get(page)
    assert form.status_code == 200
    parser = Token()
    parser.feed(form.get_data(as_text=True))
    assert parser.value
    return client.post(page, data=dict(fields, csrf_token=parser.value))


def test_user_crud_and_roles(app):
    from app.store import User
    from werkzeug.security import check_password_hash
    admin, penilai, pimpinan = [as_role(app, role) for role in ('admin', 'penilai', 'pimpinan')]
    url = '/manage/users'
    initial = secrets.token_urlsafe(16)
    assert penilai.get(url).status_code == 403
    assert pimpinan.get('/manage/students').status_code == 403
    assert admin.get('/manage/assessments').status_code == 403
    assert admin.get(url).status_code == 200
    assert post_form(admin, url + '/new', username='uji_baru', password=initial, confirm_password=initial, role='penilai').status_code == 302
    with app.app_context():
        user = User.query.filter_by(username='uji_baru').one()
        assert check_password_hash(user.password_hash, initial)
        uid = user.id
    assert post_form(admin, f'{url}/{uid}/edit', username='uji_ubah', password='', role='pimpinan').status_code == 302
    assert post_form(admin, f'{url}/{uid}/delete').status_code == 302
    with app.app_context():
        assert not User.query.filter_by(username='uji_ubah').count()


def test_manual_consent_crud_and_scale_guard(app):
    from app.store import Assessment, Criterion, Scale, Student, db
    admin, penilai = as_role(app, 'admin'), as_role(app, 'penilai')
    su, ass, cr, sc = ('/manage/' + path for path in ('students', 'assessments', 'criteria', 'scales'))
    assert post_form(penilai, su + '/new', code='A001').status_code == 400
    with app.app_context():
        assert Student.query.count() == 0
    assert post_form(penilai, su + '/new', code='A001', consent='yes').status_code == 302
    with app.app_context():
        sid = Student.query.one().id
    assert post_form(admin, cr + '/new', code='Z', name='Uji', kind='benefit', weight='0').status_code == 400
    assert post_form(admin, cr + '/new', code='Z', name='Uji', kind='benefit', weight='1').status_code == 302
    with app.app_context():
        cid = Criterion.query.filter_by(code='Z').one().id
    rule = {'criterion_id': cid, 'type': 'category', 'value': 'Ada', 'score': 4}
    assert post_form(admin, sc + '/new', **rule).status_code == 302
    assert post_form(admin, sc + '/new', **dict(rule, value=' ada ')).status_code == 400
    with app.app_context():
        rid = Scale.query.filter_by(criterion_id=cid).one().id
    assert post_form(penilai, ass + '/new', student_id=sid, criterion_id=cid, raw_value='ada').status_code == 302
    assert 'ada' in penilai.get(ass).get_data(as_text=True)
    assert post_form(admin, f'{sc}/{rid}/delete').status_code == 400
    assert post_form(admin, f'{cr}/{cid}/delete').status_code == 400
    assert post_form(admin, f'{sc}/{rid}/edit', **dict(rule, score=2)).status_code == 302
    with app.app_context():
        aid = Assessment.query.one().id
    assert post_form(penilai, f'{ass}/{aid}/edit', student_id=sid, criterion_id=cid, raw_value='lain').status_code == 400
    assert post_form(penilai, f'{su}/{sid}/edit', code='A002').status_code == 302
    assert post_form(penilai, f'{su}/{sid}/delete').status_code == 302
    with app.app_context():
        assert not Assessment.query.count()
    assert post_form(admin, f'{cr}/{cid}/delete').status_code == 302
    with app.app_context():
        assert db.session.get(Scale, rid) is None


def test_constraints_and_retained_history(app):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from app.store import Assessment, Criterion, Scale, Student, db

    with app.app_context():
        assert db.session.scalar(text('PRAGMA foreign_keys')) == 1
        c = Criterion.query.filter_by(code='C1').one()
        student = Student(code='A123')
        db.session.add(Assessment(student=student, criterion=c, raw_value='3.0'))
        db.session.commit()
        # No implicit overwrite of an existing assessment.
        with pytest.raises(IntegrityError):
            db.session.add(Assessment(student=student, criterion=c, raw_value='3.5'))
            db.session.commit()
        db.session.rollback()
        assert Assessment.query.one().raw_value == '3.0'
        assert db.session.execute(text('PRAGMA foreign_key_check')).all() == []
        assert db.session.scalar(text('PRAGMA integrity_check')) == 'ok'


def test_manual_id_and_reserved_headers(app):
    admin, assessor = as_role(app, 'admin'), as_role(app, 'penilai')
    assert post_form(assessor, '/manage/students/new', code='12345', consent='yes').status_code == 400
    for code in ('Csrf_Token', 'Consent', 'id_alternatif', 'model_run', 'c1'):
        assert post_form(admin, '/manage/criteria/new', code=code, name='Uji', weight='1', kind='cost').status_code == 400
