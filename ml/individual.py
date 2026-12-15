"""Eksperimen WP dan klasifikasi individual; tidak menerbitkan model."""
import math
import re

from app.store import convert
from ml.engine import rank, signed_powers, train
from ml.research import CODES, flat


def profile(digits):
    if not isinstance(digits, str) or not re.fullmatch('[0-9]{4}', digits):
        raise ValueError('Masukkan tepat empat digit ASCII (0–9), termasuk nol di depan.')
    k = int(digits[-2:])
    return dict(digits=digits, k=k, weights=[*(int(d) + 1 for d in digits), k % 5 + 1],
                seed=int(digits[-3:]), split='70:30' if k % 2 == 0 else '80:20')


def _worksheet(settings, columns, sample, features):
    powers = signed_powers(columns)
    aliases = [str(i) for i in range(3)]
    ranked = {r['code']: r for r in rank(aliases, features[:3], columns)}
    rows = []
    for i, raw in enumerate(sample):
        x = features[i]
        result = ranked[str(i)]
        rows.append(dict(raw=raw, converted=x, factors=[v ** p for v, p in zip(x, powers)],
                         s=result['s'], v=result['v'], rank=result['rank']))
    return dict(profile=settings, codes=list(CODES), kinds=[c['kind'] for c in columns],
                powers=powers, sum_s=math.fsum(r['s'] for r in rows), rows=rows)


def experiment(digits, specs, records):
    """Entrinya (kode internal, lima nilai mentah); hanya tiga profil lolos ke lembar.

    Urutan kode ditentukan sebelum melihat skor atau membagi data. Hasil kedua
    sengaja diproyeksikan: digit, seed, bobot dan sidik anggota tidak diekspor.
    """
    settings = profile(digits)
    if [s['code'] for s in specs] != CODES:
        raise ValueError('Eksperimen individual memerlukan tepat C1–C5 sesuai urutan.')
    columns = [dict(c, weight=w) for c, w in zip(specs, settings['weights'])]
    sample, features = [], []
    excluded = 0
    for _, values in sorted(records, key=lambda r: r[0]):
        if len(values) != len(columns):
            raise ValueError('Jumlah kolom penilaian tidak sesuai.')
        try:
            row = [convert(c, v) for c, v in zip(columns, values)]
        except ValueError:
            excluded += 1
            continue
        features.append(row)
        if len(sample) < 3:
            sample.append(list(values))
    if len(sample) < 3:
        raise ValueError('Diperlukan setidaknya tiga alternatif valid.')
    sheet = _worksheet(settings, columns, sample, features)
    aggregate = dict(n_valid=len(features), n_excluded=excluded, split=settings['split'],
                     status='kurang_data', models={})
    if len(features) < 60:
        return sheet, aggregate

    # Satu panggilan, satu split: engine melatih dua model pada train yang sama;
    # median label dan scaler tidak dipelajari dari data uji. Bundle dibuang.
    aliases = [str(i) for i in range(len(features))]
    q = .3 if settings['split'] == '70:30' else .2
    try:
        _, report = train(aliases, features, columns, seed=settings['seed'], splits=(q,))
    except ValueError as exc:
        if 'satu kelas' not in str(exc) and 'lipatan latih' not in str(exc):
            raise
        aggregate['status'] = 'kelas_tidak_cukup'
        return sheet, aggregate
    for model in flat(report):
        metrics = {k: model[k] for k in ('accuracy', 'confusion_matrix', 'per_class')}
        classes = metrics['per_class'].values()
        metrics['macro'] = {k: math.fsum(c[k] for c in classes) / 2 for k in ('precision', 'recall', 'f1')}
        metrics['weighted_f1'] = math.fsum(c['f1'] * c['support'] for c in classes) / model['n_test']
        aggregate['models'][model['model']] = metrics
    split = report['splits'][0]
    aggregate.update(status='selesai', **{k: split[k] for k in ('threshold', 'n_train', 'n_test')})
    return sheet, aggregate
