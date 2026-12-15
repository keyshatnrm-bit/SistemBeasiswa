"""Synthetic, in-memory examples only; never load or write research rows."""

import pytest


def specs():
    return [
        {"code": "A", "name": "A", "weight": 2, "kind": "benefit", "scales": [1, 4]},
        {"code": "B", "name": "B", "weight": 2, "kind": "cost", "scales": [1, 4]},
    ]


def test_weighted_product_and_stable_competition_ranks():
    from ml import rank

    # sqrt(a/b); equal scores share rank, stable in caller order.
    codes, X = ["z", "a", "b"], [[4, 1], [4, 1], [1, 4]]
    rows = rank(codes, X, specs(), threshold=2.0)
    assert [r["code"] for r in rows] == codes
    assert [r["s"] for r in rows] == pytest.approx([2, 2, 0.5])
    assert [r["v"] for r in rows] == pytest.approx([4 / 9, 4 / 9, 1 / 9])
    assert [r["rank"] for r in rows] == [1, 1, 3]
    assert [r["label"] for r in rows] == [1, 1, 0]
    assert all(r["label"] is None for r in rank(codes, X, specs()))
    assert all(set(r) == {"code", "s", "v", "rank", "label"} for r in rows)


def test_agreement_keeps_order_orientation_and_absent_classes():
    from ml import agreement

    stats = agreement([0, 1, 1, 1, 0], [0, 0, 0, 1, 1])
    assert stats["labels"] == [0, 1]
    assert stats["confusion_matrix"] == [[1, 1], [2, 1]]
    assert stats["n"] == 5 and stats["percent"] == pytest.approx(40)
    assert agreement([1], [1])["confusion_matrix"] == [[0, 0], [0, 1]]


@pytest.mark.parametrize("actual,pred", [([], []), ([0], []), ([0], [2]), ([None], [1]),
                                          ([1], [0.9]), ([1], ["1"])])
def test_agreement_refuses_unpaired_or_nonbinary_labels(actual, pred):
    from ml import agreement

    with pytest.raises(ValueError):
        agreement(actual, pred)


def synthetic():
    # Deliberately not the research schema; row position is not a feature.
    X = [[1 + i % 5, 1 + (i // 5) % 5] for i in range(40)]
    return [f"TEST-ONLY-{i}" for i in range(len(X))], X


def test_train_compares_paired_models_and_returns_selected_training_reference():
    from ml import train
    import json
    from statistics import median
    from sklearn.model_selection import train_test_split

    codes, X = synthetic()
    bundle, report = train(codes, X, specs(), seed=11)
    assert "TEST-ONLY-" not in json.dumps(report, allow_nan=False)
    assert [r["test_size"] for r in report["splits"]] == [0.3, 0.2]
    assert bundle["features"] == ["A", "B"] and bundle["specs"] == specs()
    assert bundle["seed"] == 11 and bundle["test_size"] == 0.3
    assert bundle["threshold"] == report["splits"][0]["threshold"]
    assert bundle["model_name"] == report["selected"]["model_name"]
    for run in report["splits"]:
        tr, te = train_test_split(range(len(X)), test_size=run["test_size"], random_state=11)
        # Same unrounded weighted product used by this synthetic two-criterion policy.
        s = [a ** 0.5 * b ** -0.5 for a, b in X]
        t = median(s[i] for i in tr)
        actual = [int(s[i] >= t) for i in te]
        assert run["threshold"] == pytest.approx(t)
        assert [run["n_train"], run["n_test"]] == [len(tr), len(te)]
        assert set(run["models"]) == {"MLPClassifier", "DecisionTreeClassifier"}
        for name, metrics in run["models"].items():
            matrix = metrics["confusion_matrix"]
            assert list(map(sum, matrix)) == [actual.count(0), actual.count(1)]
            assert metrics["accuracy"] == pytest.approx((matrix[0][0] + matrix[1][1]) / len(te))
            for k in (0, 1):
                assert metrics["per_class"][str(k)]["support"] == actual.count(k)
            if run["test_size"] == bundle["test_size"] and name == bundle["model_name"]:
                from ml import agreement

                predictions = bundle["model"].predict([X[i] for i in te])
                assert agreement(actual, predictions)["confusion_matrix"] == matrix


def test_changing_only_heldout_rows_cannot_change_selected_model_or_threshold():
    from ml import train
    from sklearn.model_selection import train_test_split

    codes, X = synthetic()
    _, te = train_test_split(range(len(X)), test_size=0.3, random_state=88)
    changed = [([6 - row[0], 6 - row[1]] if i in te else row) for i, row in enumerate(X)]
    a, ar = train(codes, X, specs(), splits=(0.3,))
    b, br = train(codes, changed, specs(), splits=(0.3,))
    assert a["threshold"] == b["threshold"] and a["model_name"] == b["model_name"]
    assert ar["selection"] == br["selection"]
    assert a["model"].predict(X).tolist() == b["model"].predict(X).tolist()
