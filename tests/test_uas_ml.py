"""Web/CLI integration with generated controls only; not research evidence."""
import csv
import json
import re
from io import BytesIO, StringIO
from math import prod
from random import Random
from statistics import median

import pytest
from sklearn.model_selection import train_test_split
from werkzeug.security import generate_password_hash

from app import create_app
from app.modelio import active_bundle
from app.store import Criterion, Prediction, User, WPRun, convert, db, spec
from ml.engine import predict, signed_powers


def csrf(client, path):
    return re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).text)[1]


def test_import_wp_train_evaluate_predict(tmp_path, monkeypatch):
    models = tmp_path / 'models'
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:', 'MODEL_DIR': str(models)})
    cli = app.test_cli_runner()
    assert cli.invoke(args=['init-db', '--uas-draft']).exit_code == 0
    password = 'synthetic-control-password'
    with app.app_context():
        hashed = generate_password_hash(password)
        db.session.add_all([User(username=role, role=role, password_hash=hashed) for role in ('penilai', 'pimpinan')])
        db.session.commit()
    assessor, leader, public = (app.test_client() for _ in range(3))
    for client, role in ((assessor, 'penilai'), (leader, 'pimpinan')):
        assert client.post('/login', data={'username': role, 'password': password,
                                          'csrf_token': csrf(client, '/login')}).status_code == 302

    rng = Random(32)
    choices = ([2.8, 3.1, 3.4, 3.6, 4], [0, 2_000_000, 4_000_000, 6_000_000], [1, 2, 3, 4, 5],
               ['Tidak ada', 'Tingkat Nasional', 'Tingkat Internasional'],
               ['Tidak mengikuti organisasi', 'Anggota pasif', 'Anggota aktif'])
    buf = StringIO(newline='')
    writer = csv.writer(buf)
    writer.writerow(['id_alternatif', 'consent', 'C1', 'C2', 'C3', 'C4', 'C5'])
    codes = [f'QA{i:03}' for i in range(64)]
    writer.writerows([code, 'ya', *(rng.choice(values) for values in choices)] for code in codes)
    response = assessor.post('/import', data={'file': (BytesIO(buf.getvalue().encode()), 'controls.csv'),
                                              'csrf_token': csrf(assessor, '/import')})
    assert response.status_code == 302
    response = assessor.post('/wp', data={'basis': 'median_seluruh_alternatif', 'csrf_token': csrf(assessor, '/wp')})
    assert response.status_code == 302
    with app.app_context():
        archive = WPRun.query.one().payload
    assert archive['model_run'] is None
    scores = {row['code']: row['s'] for row in archive['rows']}
    assert set(scores) == set(codes)
    assert sum(row['v'] for row in archive['rows']) == pytest.approx(1)
    assert archive['threshold'] == median(scores.values())

    result = cli.invoke(args=['train', '--seed', '88'])
    assert result.exit_code == 0, result.output
    with app.app_context():
        bundle = active_bundle()
        model_id = bundle['run_id']
    report = json.loads((models / model_id / 'metrics.json').read_text(encoding='utf-8'))
    assert [s['test_size'] for s in report['splits']] == [.3, .2]
    assert bundle['test_size'] == .3
    assert bundle['threshold'] == report['splits'][0]['threshold']
    for split in report['splits']:
        train, test = train_test_split(codes, test_size=split['test_size'], random_state=88)
        threshold = median(scores[code] for code in train)
        assert split['threshold'] == threshold
        assert (split['n_train'], split['n_test']) == (len(train), len(test))
        positives = sum(scores[code] >= threshold for code in test)
        assert set(split['models']) == {'DecisionTreeClassifier', 'MLPClassifier'}
        for metrics in split['models'].values():
            cm = metrics['confusion_matrix']
            assert list(map(sum, cm)) == [len(test) - positives, positives]
            assert metrics['accuracy'] == pytest.approx((cm[0][0] + cm[1][1]) / len(test))
            assert set(metrics['per_class']) == {'0', '1'}
            for label, row in metrics['per_class'].items():
                assert set(row) == {'precision', 'recall', 'f1', 'support'}
                assert row['support'] == sum(cm[int(label)])
    personal = cli.invoke(args=['train', '--individual', '--nim', '0251'])
    assert personal.exit_code == 0, personal.output
    personal_id = re.search(r'\b[0-9a-f]{32}\b', personal.output)[0]
    personal_report = json.loads((models / personal_id / 'metrics.json').read_text(encoding='utf-8'))
    assert personal_report['scope'] == 'individual' and personal_report['seed'] == 251
    assert [s['test_size'] for s in personal_report['splits']] == [.2]
    manual_wp = cli.invoke(args=['wp-individual', '--nim', '0251', *codes[:3]])
    assert manual_wp.exit_code == 0, manual_wp.output
    weights = [1, 3, 6, 2, 2]
    powers = signed_powers([dict(c, weight=w) for c, w in zip(archive['specs'], weights)])
    expected_wp = {code: prod(v ** p for v, p in zip(archive['matrix'][code], powers)) for code in codes[:3]}
    for line in manual_wp.output.splitlines():
        code, s, *_ = line.split()
        assert float(s.removeprefix('S=')) == pytest.approx(expected_wp.pop(code))
    assert not expected_wp
    with app.app_context():
        assert active_bundle()['run_id'] == model_id
    mismatch = cli.invoke(args=['train', '--individual', '--nim', '0251', '--seed', '88'])
    assert mismatch.exit_code != 0 and 'Seed individual' in mismatch.output

    page = leader.get('/evaluasi')
    assert page.status_code == 200
    for text in ('Split 70:30', 'Split 80:20', 'DecisionTreeClassifier', 'MLPClassifier', 'Support uji'):
        assert text in page.text

    values = {'C1': '3.65', 'C2': '4950000', 'C3': '4', 'C4': 'Tingkat Nasional', 'C5': 'Anggota aktif'}
    form = dict(values, model_run=model_id, csrf_token=csrf(public, '/prediksi'))
    response = public.post('/prediksi', data=form)
    assert response.status_code == 200 and 'HASIL MODEL' in response.text
    with app.app_context():
        columns = spec()
        expected = predict(bundle, [convert(column, values[column['code']]) for column in columns], columns)
        assert Prediction.query.one().label == str(expected)
        with monkeypatch.context() as patch:
            patch.setattr('app.modelio.version', lambda _: 'incompatible-test-version')
            assert active_bundle() is None
        Criterion.query.filter_by(code='C1').one().weight += 1
        db.session.commit()
        assert active_bundle() is None
    assert public.post('/prediksi', data=form).status_code == 409
    with app.app_context():
        assert Prediction.query.count() == 1
