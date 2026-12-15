"""Option B lifecycle against disposable stores and generated technical controls only."""

import csv
import io
import random
from pathlib import Path

import pytest

from app import create_option_b_app, create_uas_app
from app.intake import ranking_matrix
from app.modelio import active_bundle, current_run, location, publish
from app.store import Assessment, Prediction, Student, db, run_model, signature, spec
from ml.engine import train
from ml.option_b import CATEGORY_SCORES
from test_intake_workflow import csv_data
from test_manage import as_role, post_form


FEATURES = [f'C{i}' for i in range(1, 7)]
HEADER = ['id_alternatif', *FEATURES]


@pytest.fixture
def technical_rows():
    rng = random.Random(17)
    categories = [tuple(CATEGORY_SCORES[code]) for code in FEATURES]
    rows = {f'QA{i:03d}': tuple(rng.choice(values) for values in categories) for i in range(64)}
    # Isolate C6's effect on WP with otherwise identical inputs.
    rows['QA000'] = (*rows['QA000'][:-1], categories[-1][0])
    rows['QA001'] = (*rows['QA000'][:-1], categories[-1][-1])
    return rows


def test_option_b_six_feature_lifecycle(tmp_path, technical_rows):
    draft = create_option_b_app(tmp_path)
    draft.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
    cli = draft.test_cli_runner()
    assert cli.invoke(args=['init-db']).exit_code != 0
    initialized = cli.invoke(args=['init-db', '--option-b'])
    assert initialized.exit_code == 0, initialized.output
    assert cli.invoke(args=['init-db', '--option-b']).exit_code != 0

    uas = create_uas_app(tmp_path)
    uas.config['TESTING'] = True
    uas_cli = uas.test_cli_runner()
    assert uas_cli.invoke(args=['init-db', '--option-b']).exit_code != 0
    initialized = uas_cli.invoke(args=['init-db', '--uas-draft'])
    assert initialized.exit_code == 0, initialized.output
    with uas.app_context():
        five = spec()
        uas_db, uas_models = Path(db.engine.url.database), location()
        assert [c['code'] for c in five] == FEATURES[:-1]
    with draft.app_context():
        six = spec()
        draft_db, draft_models = Path(db.engine.url.database), location()
        assert [c['code'] for c in six] == FEATURES
        assert signature(five) != signature(six)
        assert Student.query.count() == Assessment.query.count() == 0
    assert uas_db != draft_db and uas_models != draft_models
    assert uas_db.parent == draft_db.parent == uas_models.parent == draft_models.parent == tmp_path.resolve()

    admin, scorer, leader = (as_role(draft, role) for role in ('admin', 'penilai', 'pimpinan'))
    assert scorer.get('/manage/students/new').status_code == 403
    assert admin.get('/import').status_code == leader.get('/import').status_code == 403
    assert post_form(leader, '/wp').status_code == 403
    assert scorer.get('/evaluasi').status_code == 403

    pending, missing = 'QA998', 'QA999'
    for code in [*technical_rows, pending]:
        assert post_form(admin, '/manage/students/new', code=code, consent='yes').status_code == 302
    with draft.app_context():
        ids = {s.code: s.id for s in Student.query}
    assert len(ids) == len(technical_rows) + 1
    with admin.session_transaction() as session:
        admin_token = session['_csrf']

    def approve(client, token, code):
        return client.post(f'/manage/students/{ids[code]}/review', data={
            'csrf_token': token, 'status': 'approved', 'code': code, 'checked_external': 'yes'})

    form = scorer.get('/import')
    assert form.status_code == 200 and ','.join(HEADER) in form.text
    with scorer.session_transaction() as session:
        scorer_token = session['_csrf']
    assert approve(scorer, scorer_token, 'QA000').status_code == 403

    def upload(rows, headers=HEADER, token=scorer_token):
        return scorer.post('/import', data={
            'file': (io.BytesIO(csv_data([headers, *rows])), 'technical.csv'), 'csrf_token': token})

    first = ['QA000', *technical_rows['QA000']]
    assert upload([first], token='').status_code == 400
    assert upload([first]).status_code == 422  # Existing, still pending.
    assert post_form(scorer, '/wp').status_code == 422
    for code in technical_rows:
        assert approve(admin, admin_token, code).status_code == 302
    assert 'Lolos administrasi' in leader.get('/manage/status-administrasi').text

    batch = [[code, *values] for code, values in technical_rows.items()]
    assert upload([[first[0], 'ya', *first[1:]]], ['id_alternatif', 'consent', *FEATURES]).status_code == 422
    for invalid in (pending, missing):
        assert upload([first, [invalid, *first[1:]]]).status_code == 422
    with draft.app_context():
        assert Assessment.query.count() == 0  # Invalid last row rolls back first.
    assert upload(batch).status_code == 302
    changed_c6 = technical_rows['QA001'][-1]
    assert upload([[*first[:-1], changed_c6]]).status_code == 422  # Valid values, existing scores.
    assert post_form(scorer, '/wp', basis='median_seluruh_alternatif').status_code == 302

    with draft.app_context():
        assert Student.query.count() == len(ids)
        assert Assessment.query.count() == len(batch) * len(FEATURES)
        codes, scores = ranking_matrix(six)
        assert codes == list(technical_rows)
        assert scores == [[CATEGORY_SCORES[c][v] for c, v in zip(FEATURES, row)] for row in technical_rows.values()]
        assert scores[0][:-1] == scores[1][:-1] and scores[0][-1] != scores[1][-1]
        saved = run_model().query.one()
        assert saved.signature == signature(six)
        assert saved.payload['specs'] == six
        assert saved.payload['matrix'] == dict(zip(codes, scores))
        ranked = {row['code']: row for row in saved.payload['rows']}
        assert set(ranked) == set(codes)
        assert ranked['QA000']['s'] != ranked['QA001']['s']
        assert sum(row['v'] for row in ranked.values()) == pytest.approx(1)
        report_url = f'/wp/{saved.id}/laporan.csv'
    export = scorer.get('/import/skor.csv')
    assert export.status_code == 200
    assert list(csv.reader(io.StringIO(export.data.decode('utf-8-sig')))) == [
        HEADER, *[[code, *map(str, row)] for code, row in zip(codes, scores)]]
    assert scorer.get(report_url).status_code == 403
    wp_report = leader.get(report_url)
    assert wp_report.status_code == 200
    assert {row['alternatif'] for row in csv.DictReader(io.StringIO(wp_report.text))} == set(codes)

    denied = cli.invoke(args=['train'])
    assert denied.exit_code == 1 and 'belum disahkan' in denied.output.lower(), denied.output
    with draft.app_context():
        assert current_run() is None

    # Train only generated technical scores, never a survey/workbook or production store.
    with uas.app_context():
        assert uas.testing and Student.query.count() == 0
        bundle5, report5 = train(codes, [row[:-1] for row in scores], five, splits=(0.3,))
        old_run = publish(bundle5, report5, 'kelompok')
        assert current_run() == old_run and active_bundle() is not None
    public = draft.test_client()
    inputs = dict(zip(FEATURES, technical_rows['QA000']))
    with draft.app_context():
        assert draft.testing and current_run() is None  # Factory did not reuse UAS's active model.
        stale_run = publish(bundle5, report5, 'kelompok')  # Simulate prior five-feature model in draft.
        assert current_run() == stale_run and active_bundle() is None
    assert 'Usang' in leader.get('/evaluasi').text
    stale = post_form(public, '/prediksi', **inputs)
    assert stale.status_code == 409 and 'Usang' in stale.text
    with draft.app_context():
        assert Prediction.query.count() == 0
        bundle6, report6 = train(codes, scores, six)
        assert bundle6['features'] == report6['features'] == FEATURES
        active_run = publish(bundle6, report6, 'kelompok')
        assert current_run() == active_run and active_bundle()['features'] == FEATURES

    evaluation = leader.get('/evaluasi')
    assert evaluation.status_code == 200
    assert ', '.join(FEATURES) in evaluation.text and 'Matriks kebingungan' in evaluation.text
    assert '70:30' in evaluation.text and '80:20' in evaluation.text
    missing_c6 = {code: inputs[code] for code in FEATURES[:-1]}
    assert post_form(public, '/prediksi', **inputs, model_run=stale_run).status_code == 409
    assert post_form(public, '/prediksi', **missing_c6).status_code == 422
    assert post_form(public, '/prediksi', **inputs).status_code == 200
    with draft.app_context():
        prediction = Prediction.query.one()
        assert prediction.signature == signature(six) and prediction.label in ('0', '1')
    with uas.app_context():
        assert current_run() == old_run and active_bundle()['features'] == FEATURES[:-1]
        assert Student.query.count() == Assessment.query.count() == Prediction.query.count() == 0
        assert run_model().query.count() == 0
