"""In-memory WP scoring and scholarship research utilities (no storage or I/O)."""

import json
import math
from collections.abc import Mapping, Set
from decimal import Decimal
from numbers import Integral, Real


def _ordered(value, name):
    if isinstance(value, (str, bytes, Mapping, Set)):
        raise ValueError(f"{name} must be an ordered sequence")
    try:
        return list(value)
    except TypeError:
        raise ValueError(f"{name} must be an ordered sequence") from None


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        raise ValueError(f"{name} must be numeric")
    try:
        result = float(value)
    except OverflowError:
        raise ValueError(f"{name} is out of range") from None
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _positive(value, name):
    result = _number(value, name)
    if result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def _codes(values, name):
    values = _ordered(values, name)
    if not values or any(not isinstance(x, str) or not x.strip() for x in values):
        raise ValueError(f"{name} must contain nonempty string codes")
    if len(set(values)) != len(values):
        raise ValueError(f"duplicate {name}")
    return values


def _specs(specs):
    """Snapshot the full ordered parameter definition; do not retain caller aliases."""
    snapshot = []
    required = {"code", "name", "weight", "kind", "scales"}
    for spec in _ordered(specs, "specs"):
        if not isinstance(spec, Mapping) or not required.issubset(spec):
            raise ValueError("incomplete criterion specification")
        if not isinstance(spec["name"], str) or not spec["name"].strip():
            raise ValueError("criterion name is required")
        if spec["kind"] not in ("benefit", "cost") or spec["scales"] is None:
            raise ValueError("criterion requires benefit/cost and scale metadata")
        snapshot.append(dict(spec, weight=_positive(spec["weight"], "weight")))
    _codes([s["code"] for s in snapshot], "criterion codes")
    # Normalize tuples to lists; dict field order is not part of the signature.
    return json.loads(_canonical(snapshot))


def _canonical(value):
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":"))
    except (TypeError, ValueError):
        raise ValueError("specs must contain finite JSON metadata") from None


def _row(row, width):
    row = _ordered(row, "feature row")
    if len(row) != width:
        raise ValueError("one converted score required for every criterion in order")
    scores = [_number(v, "converted score") for v in row]
    if any(not 1 <= v <= 5 or not v.is_integer() for v in scores):
        raise ValueError("converted score must be an integer from 1 to 5")
    return scores


def _dataset(codes, X, specs):
    specs = _specs(specs)
    codes = _codes(codes, "alternative codes")
    rows = [_row(row, len(specs)) for row in _ordered(X, "X")]
    if len(rows) != len(codes):
        raise ValueError("codes and feature rows have different lengths")
    return codes, rows, specs


def signed_powers(specs):
    """Eksponen bertanda; skala relatif mencegah overflow jumlah bobot."""
    specs = _specs(specs)
    largest = max(s["weight"] for s in specs)
    weights = [s["weight"] / largest for s in specs]
    total = math.fsum(weights)
    return [w / total * (1 if s["kind"] == "benefit" else -1)
            for w, s in zip(weights, specs)]


def _scores(rows, specs):
    powers = signed_powers(specs)
    scores = []
    for row in rows:
        try:
            score = math.prod(v ** p for v, p in zip(row, powers))
        except OverflowError:
            raise ValueError("WP S is outside the supported numeric range") from None
        scores.append(_positive(score, "WP S"))
    return scores


def rank(codes, X, specs, threshold=None):
    """Rank by decreasing S with stable competition ranks; threshold is in S units."""
    codes, rows, specs = _dataset(codes, X, specs)
    scores = _scores(rows, specs)
    if threshold is not None:
        threshold = _number(threshold, "threshold")
    largest = max(scores)
    relative = [s / largest for s in scores]  # V without overflowing sum(S).
    denominator = math.fsum(relative)
    result = []
    last_score = None
    for i in sorted(range(len(codes)), key=scores.__getitem__, reverse=True):
        s = scores[i]
        if s != last_score:
            place = len(result) + 1
            last_score = s
        result.append({"code": codes[i], "s": s, "v": relative[i] / denominator,
                       "rank": place, "label": None if threshold is None else int(s >= threshold)})
    return result


def agreement(manual, predictions):
    """Evaluate aligned independent labels. Rows = manual, columns = predicted."""
    actual = _ordered(manual, "manual labels")
    predicted = _ordered(predictions, "predicted labels")
    if not actual or len(actual) != len(predicted):
        raise ValueError("manual and predicted labels must form nonempty aligned pairs")
    matrix = [[0, 0], [0, 0]]
    for a, p in zip(actual, predicted):
        if any(not isinstance(v, Integral) or v not in (0, 1) for v in (a, p)):
            raise ValueError("expected binary integer labels (0 or 1)")
        matrix[int(a)][int(p)] += 1
    n = len(actual)
    return {"n": n, "labels": [0, 1], "confusion_matrix": matrix,
            "percent": 100.0 * (matrix[0][0] + matrix[1][1]) / n}


def _classifier(name, seed):
    from sklearn.neural_network import MLPClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.tree import DecisionTreeClassifier
    if name == 'DecisionTreeClassifier':
        return DecisionTreeClassifier(random_state=seed, max_depth=5, min_samples_leaf=2)
    return make_pipeline(StandardScaler(), MLPClassifier(hidden_layer_sizes=(12,), solver='lbfgs',
                         alpha=0.1, max_iter=1000, random_state=seed))


def _metrics(actual, predicted):
    from sklearn.metrics import precision_recall_fscore_support
    result = agreement(actual, predicted)
    precision, recall, f1, support = precision_recall_fscore_support(
        actual, predicted, labels=[0, 1], zero_division=0)
    result['per_class'] = {str(k): {'precision': float(precision[k]), 'recall': float(recall[k]),
        'f1': float(f1[k]), 'support': int(support[k])} for k in (0, 1)}
    result['accuracy'] = result['percent'] / 100
    return result


def train(codes, X, specs, seed=88, splits=(0.3, 0.2), fixed_threshold=None):
    """Paired outer evaluation. Select using folds inside the first training set ONLY."""
    import hashlib
    import platform
    from statistics import median
    import numpy as np
    import sklearn
    from sklearn.metrics import f1_score
    from sklearn.model_selection import KFold, train_test_split
    codes, rows, config = _dataset(codes, X, specs)
    if not isinstance(seed, Integral) or isinstance(seed, bool) or not 0 <= seed <= 2**32-1:
        raise ValueError('Seed harus bilangan bulat nonnegatif 32-bit.')
    seed = int(seed)
    sizes = _ordered(splits, 'splits')
    if not sizes or len(set(sizes)) != len(sizes) or any(q not in (0.2, 0.3) for q in sizes):
        raise ValueError('Gunakan rasio uji 0.3 atau 0.2, masing-masing hanya sekali.')
    if fixed_threshold is not None:
        fixed_threshold = _positive(fixed_threshold, 'fixed_threshold')
    if len(rows) < 8:
        raise ValueError('Alternatif terlalu sedikit untuk validasi dalam data latih.')
    features = np.asarray(rows, dtype=float)
    scores = np.asarray(_scores(rows, config)); indices = np.arange(len(rows))
    def threshold(ix):
        return float(median(scores[ix])) if fixed_threshold is None else fixed_threshold
    def fingerprint(ix):
        return hashlib.sha256(_canonical([codes[i] for i in ix]).encode()).hexdigest()
    # Tree listed first: deterministic and simpler tie-breaker for equal CV scores.
    names = ('DecisionTreeClassifier', 'MLPClassifier')
    report = {'splits': [], 'seed': seed, 'features': [s['code'] for s in config],
              'rule': 'median_train_S' if fixed_threshold is None else 'fixed_S',
              'tie': 'S >= threshold', 'versions': {'sklearn': sklearn.__version__,
              'numpy': np.__version__, 'python': platform.python_version()}}
    selected_bundle = None
    for proportion in sizes:
        tr, te = train_test_split(indices, test_size=proportion, random_state=seed)
        t = threshold(tr); y = (scores >= t).astype(int)
        if len(set(y[tr])) != 2:
            raise ValueError('Data latih hanya berisi satu kelas. Periksa skor seri; jangan mengubah label uji.')
        if selected_bundle is None:
            folds = {n: [] for n in names}
            for fit_ix, val_ix in KFold(n_splits=3, shuffle=True, random_state=seed).split(tr):
                fit, val = tr[fit_ix], tr[val_ix]
                inner_y = (scores >= threshold(fit)).astype(int)
                if len(set(inner_y[fit])) < 2:
                    continue
                for n in names:
                    estimator = _classifier(n, seed).fit(features[fit], inner_y[fit])
                    folds[n].append(float(f1_score(inner_y[val], estimator.predict(features[val]),
                                                  labels=[0, 1], average='macro', zero_division=0)))
            if not all(folds.values()):
                raise ValueError('Kelas pada lipatan latih tidak cukup untuk pemilihan model.')
            cv = {n: float(np.mean(folds[n])) for n in names}; winner = max(names, key=cv.get)
            report['selection'] = {'method': 'inner_kfold_macro_f1', 'cv_mean': cv, 'folds_used': len(folds[winner]),
                                   'test_size_preselected': proportion, 'tie_break': names[0]}
            report['selected'] = {'model_name': winner, 'test_size': proportion}
        models = {}; selected_for_split = None
        for name in names:
            model = _classifier(name, seed).fit(features[tr], y[tr]); models[name] = _metrics(y[te], model.predict(features[te]))
            if selected_bundle is None and name == report['selected']['model_name']:
                selected_for_split = {'model': model, 'model_name': name, 'threshold': t, 'specs': config,
                    'features': list(report['features']), 'seed': seed, 'test_size': proportion,
                    'rule': report['rule'], 'versions': report['versions']}
        if selected_for_split is not None:
            selected_bundle = selected_for_split
        report['splits'].append({'test_size': proportion, 'threshold': t, 'n_train': len(tr), 'n_test': len(te),
            'train_id_digest': fingerprint(tr), 'test_id_digest': fingerprint(te),
            'train_support': [int((y[tr] == k).sum()) for k in (0, 1)], 'models': models})
    if selected_bundle is None:
        raise ValueError('Tidak ada model terpilih untuk disimpan.')
    return selected_bundle, report


def predict(bundle, row, specs):
    """Predict only when the ordered features, weights, kinds and scales still match."""
    config = _specs(specs)
    if bundle['specs'] != config or bundle['features'] != [s['code'] for s in config]:
        raise ValueError('Konfigurasi model sudah usang. Latih ulang sebelum prediksi.')
    x = _row(row, len(config))
    return int(bundle['model'].predict([x])[0])
