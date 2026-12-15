"""End-to-end functional contract. Generated controls only: no survey files, no production DB/model."""
import csv
import io
import random
import re
import secrets


import pytest


@pytest.mark.parametrize('relational', [False, True], ids=['legacy','relasional'])
def test_technical_cohort_from_intake_to_prediction_and_staleness(tmp_path, relational):
    from app import create_app
    from app.intake import stage_upload
    from app.modelio import active_bundle, current_run
    from app.store import Criterion, Prediction, run_model, add_records, db, spec

    app = create_app({"TESTING": True, "SCHEMA_RELATIONAL": relational, "SECRET_KEY": secrets.token_hex(32),
                      "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "MODEL_DIR": str(tmp_path / "models")})
    cli = app.test_cli_runner()
    assert cli.invoke(args=["init-db"]).exit_code == 0
    buf = io.StringIO(); writer = csv.writer(buf)
    fields = ["C1", "C2", "C3", "C4", "C5"]
    writer.writerow(["id_alternatif", "consent", *fields])
    rng = random.Random(17); first = None
    for idx in range(90):
        values = [rng.choice([2.5, 3.1, 3.3, 3.6, 3.9]), rng.choice([100, 1200000, 2500000, 4500000, 6000000]),
                  rng.randint(1, 7), rng.choice(["Tidak ada", "Tingkat Nasional", "Tingkat Internasional"]),
                  rng.choice(["Anggota aktif", "Anggota pasif", "Tidak mengikuti organisasi"])]
        writer.writerow([f"QA{idx:03d}", "ya", *values])
        if first is None: first = dict(zip(fields, map(str, values)))
    with app.app_context():
        staged = stage_upload("controls.csv", buf.getvalue().encode(), spec())
        add_records([(code, raw) for _, code, raw in staged]); db.session.commit()
    holdout = tmp_path / "ids.txt"; holdout.write_text('\n'.join(f"QA{i:03d}" for i in range(10)), encoding='utf-8')
    group = cli.invoke(args=['train', '--seed', '88'])
    assert group.exit_code == 0, group.output
    with app.app_context():
        active = current_run(); assert active and active_bundle() is not None
    run = cli.invoke(args=["train", "--seed", "88", "--reserve-ids", str(holdout)])
    assert run.exit_code == 0, run.output
    with app.app_context():
        assert current_run() == active, 'Run validasi terpisah tidak boleh mengganti model publik.'
    validation_id = re.search(r'[0-9a-f]{32}', run.output)
    assert validation_id is not None
    manual = tmp_path / "expert-controls.csv"
    manual.write_text('id_alternatif,label_narasumber\n' + ''.join(f'QA{i:03d},{i % 2}\n' for i in range(10)), encoding='utf-8')
    comparison = cli.invoke(args=["validasi", str(manual), '--run-id', validation_id.group()])
    assert comparison.exit_code == 0, comparison.output
    import json
    import joblib
    comparison_result = json.loads(comparison.output)
    assert comparison_result['overlap_with_experiment'] == 0
    for key in ('narasumber_vs_wp', 'narasumber_vs_ml'):
        assert comparison_result[key]['n'] == sum(map(sum, comparison_result[key]['confusion_matrix'])) == 10
    mixed = tmp_path / 'mixed.csv'
    mixed.write_text(manual.read_text().replace('QA000', 'QA089'), encoding='utf-8')
    rejected = cli.invoke(args=['validasi', str(mixed), '--run-id', validation_id.group()])
    assert rejected.exit_code != 0 and 'irisan' in rejected.output
    personal = cli.invoke(args=['train', '--individual', '--reserve-ids', str(holdout)])
    assert personal.exit_code == 0, personal.output
    individual_id = re.search(r'[0-9a-f]{32}', personal.output)
    assert individual_id is not None
    folder = tmp_path / 'models' / individual_id.group()
    personal_bundle = joblib.load(folder / 'model.joblib')  # trusted local test output only
    assert [s['weight'] for s in personal_bundle['specs']] == [1, 1, 9, 9, 4]
    assert (personal_bundle['cohort'], personal_bundle['seed'], personal_bundle['test_size']) == ('individual', 88, 0.3)
    with app.app_context():
        assert current_run() == active and [s['weight'] for s in spec()] == [4, 3, 3, 5, 4]
    individual = cli.invoke(args=["wp-individual", "QA000", "QA001", "QA002"])
    assert individual.exit_code == 0, individual.output
    client = app.test_client()
    def token():
        html = client.get('/prediksi').get_data(as_text=True)
        matched = re.search(r'name="csrf_token" value="([^"]+)"', html)
        assert matched is not None
        return matched.group(1)
    assert first is not None
    result = client.post('/prediksi', data=dict(first, csrf_token=token()))
    assert result.status_code == 200
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Prediction)) == 1
        assert db.session.scalar(db.select(db.func.count()).select_from(run_model())) == 0
        item = db.session.scalar(db.select(Criterion).filter_by(code='C1')); item.weight += 1; db.session.commit()
        assert active_bundle() is None
    assert client.post('/prediksi', data=dict(first, csrf_token=token())).status_code == 409
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Prediction)) == 1
