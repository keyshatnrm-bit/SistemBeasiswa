import math

import pytest

from app import create_app
from app.store import convert, signature, spec
from ml.engine import predict, rank, signed_powers


def test_uas_draft_parameters_and_cost():
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:'})
    cli = app.test_cli_runner()
    initialized = cli.invoke(args=['init-db', '--uas-draft'])
    assert initialized.exit_code == 0, initialized.output
    with app.app_context():
        columns = spec()
    assert [c['weight'] for c in columns] == [20, 30, 20, 15, 15]
    assert signed_powers(columns) == pytest.approx([.2, -.3, .2, .15, .15])
    assert math.fsum(map(abs, signed_powers(columns))) == pytest.approx(1)
    assert [convert(columns[1], v) for v in [0, 1000000, 1000001, 2000001, 3000001, 5000001]] == [1, 1, 2, 3, 4, 5]
    rows = rank(['Z', 'A', 'B', 'C'], [[5, 1, 1, 1, 1], [5, 1, 1, 1, 1],
                                     [5, 5, 1, 1, 1], [1, 5, 1, 1, 1]], columns)
    expected = [5**.2, 5**.2, 5**.2 * 5**(-.3), 5**(-.3)]
    assert [r['s'] for r in rows] == pytest.approx(expected)
    assert [r['v'] for r in rows] == pytest.approx([s / sum(expected) for s in expected])
    assert [r['code'] for r in rows] == ['Z', 'A', 'B', 'C']
    assert [r['rank'] for r in rows] == [1, 1, 3, 4]
    assert cli.invoke(args=['init-db']).exit_code == 0
    with app.app_context():
        assert spec() == columns


def test_uas_factory_bootstraps_isolated_review_store(tmp_path):
    from sqlalchemy import inspect
    from app import create_uas_app
    from app.intake import REVIEW
    from app.store import db

    app = create_uas_app(tmp_path)
    cli = app.test_cli_runner()
    assert cli.invoke(args=['init-db']).exit_code != 0
    result = cli.invoke(args=['init-db', '--uas-draft'])
    assert result.exit_code == 0, result.output
    assert cli.invoke(args=['init-db']).exit_code == 0
    assert cli.invoke(args=['init-db', '--uas-draft']).exit_code != 0
    with app.app_context():
        assert inspect(db.engine).has_table(REVIEW.name)
        assert [c['weight'] for c in spec()] == [20, 30, 20, 15, 15]
    assert (tmp_path / 'uas-draft.sqlite3').is_file()


def test_existing_seed_and_model_are_not_reused_for_draft():
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:'})
    cli = app.test_cli_runner()
    assert cli.invoke(args=['init-db']).exit_code == 0
    assert cli.invoke(args=['init-db', '--uas-draft']).exit_code != 0
    with app.app_context():
        legacy = spec()
    assert [s['weight'] for s in legacy] == [4, 3, 3, 5, 4]
    draft = [dict(s, weight=w) for s, w in zip(legacy, [20, 30, 20, 15, 15])]
    assert signature(legacy) != signature(draft)
    bundle = {'specs': legacy, 'features': [s['code'] for s in legacy]}
    with pytest.raises(ValueError, match='usang'):
        predict(bundle, [1] * 5, draft)


@pytest.mark.parametrize('weight', [0, -1, float('nan'), float('inf'), True])
def test_wp_refuses_invalid_weights(weight):
    with pytest.raises(ValueError):
        signed_powers([{'code': 'C1', 'name': 'IPK', 'kind': 'benefit', 'weight': weight, 'scales': []}])


@pytest.mark.parametrize('bad', ['', 0, -1, float('nan'), float('inf'), None, '3', 2.5, 6, True])
def test_wp_refuses_invalid_score(bad):
    columns = [{'code': 'C1', 'name': 'IPK', 'kind': 'benefit', 'weight': 1, 'scales': []}]
    with pytest.raises(ValueError):
        rank(['A'], [[bad]], columns)


@pytest.mark.parametrize('codes, rows', [([], []), (['A'], []), (['A'], [[]])])
def test_wp_refuses_incomplete_input(codes, rows):
    with pytest.raises(ValueError):
        rank(codes, rows, [{'code': 'C1', 'name': 'IPK', 'kind': 'benefit', 'weight': 1, 'scales': []}])


def test_minimum_cohort_checked_after_holdout(tmp_path, monkeypatch):
    from app import commands

    def must_not_train(*args, **kwargs):
        pytest.fail('Cohort di bawah 60 tidak boleh mencapai engine')

    codes = [f'TEST{i}' for i in range(60)]
    monkeypatch.setattr(commands, 'ranking_matrix', lambda specs: (codes, [[1] * 5] * 60))
    monkeypatch.setattr(commands, 'spec', lambda: [])
    monkeypatch.setattr(commands, 'train', must_not_train)
    reserved = tmp_path / 'holdout.txt'
    reserved.write_text(codes[0], encoding='utf-8')
    result = create_app().test_cli_runner().invoke(args=['train', '--reserve-ids', str(reserved)])
    assert result.exit_code != 0 and 'minimal 60' in result.output


def test_offline_research_below_minimum_does_not_publish(tmp_path):
    import csv
    from ml.research import CONSENT, QUESTIONS, build

    source = tmp_path / 'fixture.csv'
    with source.open('w', newline='', encoding='utf-8') as file:
        writer = csv.writer(file)
        writer.writerow(['Timestamp', CONSENT, *QUESTIONS])
        writer.writerow(['control', 'Ya, saya setuju', '3.4', '1000000', '2', 'Tidak ada', 'Anggota aktif'])
    output = tmp_path / 'output'
    report = build(source, output)
    assert report['n_valid'] == 1 and report['status'] == 'preliminary'
    assert not (output / 'models').exists()
