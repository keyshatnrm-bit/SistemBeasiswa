"""Opt-in role and review checks. Only synthetic records on disposable SQLite."""
import pytest

from app import create_app
from app.intake import REVIEW
from app.relational import initialize
from app.store import Assessment, Student, add_records, db, run_model, seed_parameters
from test_manage import as_role, post_form, raw_row


@pytest.mark.parametrize('relational', [False, True])
def test_applicant_review_roles_and_ranking(tmp_path, relational):
    app = create_app({'TESTING': True, 'APPLICANT_REVIEW': True, 'SCHEMA_RELATIONAL': relational,
                      'SQLALCHEMY_DATABASE_URI': f'sqlite:///{(tmp_path / "draft.db").as_posix()}',
                      'MODEL_DIR': str(tmp_path)})
    with app.app_context():
        if relational:
            initialize()
        else:
            db.create_all()
            seed_parameters()
        add_records([('A001', raw_row()), ('A002', raw_row()), ('A003', raw_row())])
        db.session.commit()
        ids = {s.code: s.id for s in Student.query}
        assess = {row.student.code: (row.id, row.criterion_id) for row in Assessment.query}
    admin, scorer, leader = (as_role(app, role) for role in ('admin', 'penilai', 'pimpinan'))
    assert admin.get('/manage/students').status_code == 503
    assert post_form(scorer, '/wp').status_code == 503
    train = app.test_cli_runner().invoke(args=['train'])
    assert train.exit_code != 0 and 'verifikasi belum disiapkan' in train.output
    with app.app_context():
        REVIEW.create(db.engine, checkfirst=True)
        assert not db.session.execute(db.select(REVIEW)).all()

    decision = f'/manage/students/{ids["A002"]}/review'
    master_edit = f'/manage/students/{ids["A002"]}/edit'
    assert 'Belum terverifikasi' in admin.get(master_edit).text
    assert admin.post(decision, data={'status': 'approved'}).status_code == 400
    assert scorer.get('/manage/students').status_code == 403
    assert leader.get('/manage/students/new').status_code == 403
    with scorer.session_transaction() as session:
        token = session['_csrf']
    assert scorer.post(decision, data={'status': 'approved', 'csrf_token': token}).status_code == 403
    assert scorer.post('/manage/students/new', data={'code': 'A999', 'csrf_token': token}).status_code == 403
    assert scorer.post('/import', data={'csrf_token': token}).status_code == 403
    assert admin.get('/manage/assessments').status_code == 403
    assert post_form(leader, '/wp').status_code == 403
    assert post_form(scorer, '/wp').status_code == 422  # No grandfathering.
    assert post_form(admin, '/manage/students/new', code='A004').status_code == 400
    assert post_form(admin, '/manage/students/new', code='A004', consent='yes').status_code == 302
    assert post_form(admin, '/manage/students/new', code='Not a pseudonym', consent='yes').status_code == 400

    with admin.session_transaction() as session:
        token = session['_csrf']
    def review(code, status, **extra):
        return admin.post(f'/manage/students/{ids[code]}/review',
                          data=dict(status=status, code=code, csrf_token=token, **extra))

    assert review('A002', 'invented').status_code == 400
    assert review('A002', 'approved').status_code == 400
    assert review('A002', 'approved', checked_external='yes').status_code == 302
    assert review('A003', 'rejected', checked_external='yes').status_code == 302
    status = leader.get('/manage/status-administrasi').text
    assert all(x in status for x in ('Lolos administrasi', 'Belum terverifikasi', 'Tidak lolos administrasi'))
    assert scorer.get('/manage/status-administrasi').status_code == 403
    for page in ('/manage/assessments', '/manage/assessments/new'):
        body = scorer.get(page).text
        assert 'A002' in body and all(code not in body for code in ('A001', 'A003', 'A004'))
    with scorer.session_transaction() as session:
        scorer_token = session['_csrf']
    for code in ('A001', 'A003'):
        for action in ('edit', 'delete'):
            page = f'/manage/assessments/{assess[code][0]}/{action}'
            assert scorer.get(page).status_code == 404
            assert scorer.post(page, data={'csrf_token': scorer_token}).status_code == 404
        assert post_form(scorer, '/manage/assessments/new', student_id=ids[code],
                         criterion_id=assess[code][1], raw_value='4').status_code == 404
    assert scorer.get(f'/manage/assessments/{assess["A002"][0]}/edit').status_code == 200
    assert post_form(admin, master_edit, code='A006').status_code == 400
    assert post_form(admin, f'/manage/students/{ids["A002"]}/delete').status_code == 400

    export = scorer.get('/import/skor.csv').text
    assert 'A002' in export and all(code not in export for code in ('A001', 'A003', 'A004'))
    created = post_form(scorer, '/wp', basis='median_seluruh_alternatif')
    assert created.status_code == 302
    with app.app_context():
        saved = run_model().query.one()
        assert saved.payload['basis'] == 'median_seluruh_alternatif_terverifikasi'
        assert [row['code'] for row in saved.payload['rows']] == ['A002']
        report = f'/wp/{saved.id}/laporan.csv'
    assert scorer.get(report).status_code == 403
    assert 'A002' in leader.get(report).text
    assert review('A002', 'pending').status_code == 302
    assert post_form(scorer, '/wp').status_code == 422
    assert 'A002' in leader.get(report).text  # Historic WP stays frozen.

    app.config['APPLICANT_REVIEW'] = False
    assert admin.get('/manage/students').status_code == 403
    assert scorer.get('/manage/students').status_code == 200
    assert leader.get('/manage/status-administrasi').status_code == 404
    assert review('A003', 'pending').status_code == 404
    with app.app_context():
        assert db.session.execute(db.select(REVIEW.c.status)).scalar_one() == 'rejected'


def test_review_opt_in_never_overrides_frozen_research(tmp_path):
    app = create_app({'TESTING': True, 'APPLICANT_REVIEW': True, 'RESEARCH_DESKTOP': True,
                      'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:', 'MODEL_DIR': str(tmp_path)})
    with app.app_context():
        db.create_all()
    admin, scorer = (as_role(app, role) for role in ('admin', 'penilai'))
    assert admin.get('/manage/students').status_code == 403
    assert scorer.get('/manage/students').status_code == 200
    assert post_form(scorer, '/wp').status_code == 403
    with admin.session_transaction() as session:
        token = session['_csrf']
    assert admin.post('/manage/students/1/review', data={'csrf_token': token}).status_code == 404
