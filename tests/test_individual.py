"""Kontrak hitungan individual. Seluruh baris dalam tes ini sintetis."""
import pytest


@pytest.mark.parametrize('digits,k,weights,seed,ratio', [
    ('0088', 88, [1, 1, 9, 9, 4], 88, '70:30'),
    ('0061', 61, [1, 1, 7, 2, 2], 61, '80:20'),
    ('0069', 69, [1, 1, 7, 10, 5], 69, '80:20'),
    ('0251', 51, [1, 3, 6, 2, 2], 251, '80:20'),
    ('9123', 23, [10, 2, 3, 4, 4], 123, '80:20'),
    ('0000', 0, [1, 1, 1, 1, 1], 0, '70:30'),
])
def test_profil_empat_digit(digits, k, weights, seed, ratio):
    from ml.individual import profile
    assert profile(digits) == dict(digits=digits, k=k, weights=weights, seed=seed, split=ratio)


@pytest.mark.parametrize('value', [88, None, '', '088', '00088', ' 0088', '0088\n', '+088', '００８８', '٠٠٨٨'])
def test_hanya_empat_digit_ascii(value):
    from ml.individual import profile
    with pytest.raises(ValueError):
        profile(value)


def controls(n):
    from copy import deepcopy
    from random import Random
    rng = Random(591)
    specs = [dict(code=f'C{i}', name=f'Kolom {i}', kind='cost' if i == 2 else 'benefit',
                  weight=7, scales=[dict(type='category', value=f'Kontrol {j}', score=j)
                                    for j in range(1, 6)]) for i in range(1, 6)]
    records = [(f'Sumber{i:03}', [f'Kontrol {rng.randint(1, 5)}' for _ in specs]) for i in range(n)]
    return deepcopy(specs), records


def test_tiga_baris_pilihan_objektif_dan_substitusi():
    import math
    from copy import deepcopy
    from ml.individual import experiment
    specs, records = controls(4)
    records += [('A-rusak', [None] * 5)]
    before = deepcopy((specs, records))
    sheet, agg = experiment('0088', specs, reversed(records))
    assert (specs, records) == before
    assert sheet['powers'] == pytest.approx([i / 24 for i in (1, -1, 9, 9, 4)])
    rows = sheet['rows']
    assert len(rows) == 3
    scores = []
    for row, (_, raw) in zip(rows, records[:3]):
        assert row['raw'] == raw
        assert row['converted'] == [int(x[-1]) for x in raw]
        factors = [v ** p for v, p in zip(row['converted'], sheet['powers'])]
        assert row['factors'] == pytest.approx(factors)
        scores.append(math.prod(factors))
    assert sheet['sum_s'] == pytest.approx(sum(scores))
    for row, s in zip(rows, scores):
        assert row['s'] == pytest.approx(s)
        assert row['v'] == pytest.approx(s / sum(scores))
        assert row['rank'] == 1 + sum(t > s for t in scores)
    assert agg['n_valid'] == 4 and agg['n_excluded'] == 1
    assert not agg['models'] and agg['status'] == 'kurang_data'
    assert 'Sumber' not in str((sheet, agg))


@pytest.mark.parametrize('digits,seed,q', [
    ('0088', 88, .3), ('9123', 123, .2), ('0061', 61, .2), ('0069', 69, .2), ('0251', 251, .2),
])
def test_dua_model_split_dan_label_individual(digits, seed, q):
    import math
    import numpy as np
    from sklearn.metrics import confusion_matrix, f1_score
    from sklearn.model_selection import train_test_split
    from sklearn.tree import DecisionTreeClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.neural_network import MLPClassifier
    from ml.individual import experiment
    specs, records = controls(64)
    sheet, agg = experiment(digits, specs, reversed(records))
    tr, te = train_test_split(range(64), random_state=seed, test_size=q)
    x = np.array([[int(v[-1]) for v in raw] for _, raw in records])
    scores = np.array([math.prod(v ** p for v, p in zip(row, sheet['powers'])) for row in x])
    threshold = np.median(scores[tr]); y = (scores >= threshold).astype(int)
    assert agg['threshold'] == pytest.approx(threshold)
    assert (agg['n_train'], agg['n_test']) == (len(tr), len(te))
    assert set(agg['models']) == {'DecisionTreeClassifier', 'MLPClassifier'}
    for name, estimator in [('DecisionTreeClassifier', DecisionTreeClassifier(max_depth=5, min_samples_leaf=2, random_state=seed)),
                            ('MLPClassifier', make_pipeline(StandardScaler(), MLPClassifier(hidden_layer_sizes=(12,), solver='lbfgs', alpha=.1, max_iter=1000, random_state=seed)))]:
        predicted = estimator.fit(x[tr], y[tr]).predict(x[te])
        metrics = agg['models'][name]
        assert metrics['confusion_matrix'] == confusion_matrix(y[te], predicted, labels=[0, 1]).tolist()
        assert metrics['weighted_f1'] == pytest.approx(f1_score(y[te], predicted, average='weighted'))
        assert metrics['macro']['f1'] == pytest.approx(f1_score(y[te], predicted, average='macro'))
        assert all('support' in metrics['per_class'][c] for c in ('0', '1'))


def test_kriteria_dan_minimum_lembar():
    from ml.individual import experiment
    specs, records = controls(3)
    with pytest.raises(ValueError, match='C1'):
        experiment('0088', specs[1:], records)
    with pytest.raises(ValueError, match='tiga'):
        experiment('0088', specs, records[:2])
    sheet, agg = experiment('0088', specs, records[:1] + [('b', records[0][1]), ('c', records[0][1])])
    assert [r['rank'] for r in sheet['rows']] == [1, 1, 1]
    assert not agg['models']


def test_dua_kelas_tidak_tersedia():
    from ml.individual import experiment
    specs, records = controls(60)
    sheet, agg = experiment('0088', specs, [(k, records[0][1]) for k, _ in records])
    assert len(sheet['rows']) == 3 and not agg['models']
    assert agg['status'] == 'kelas_tidak_cukup'
