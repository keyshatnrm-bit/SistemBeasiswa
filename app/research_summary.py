"""Ringkasan manual agregat untuk snapshot kelompok, tanpa informasi per kasus."""
import hashlib
import json
from pathlib import Path


def matching_json_bytes(data, digest):
    """Accept only the pinned bytes or the same text after Git's EOL conversion."""
    if hashlib.sha256(data).hexdigest() == digest:
        return data
    lf = data.replace(b'\r\n', b'\n')
    crlf = lf.replace(b'\n', b'\r\n')
    if b'\r' not in lf and data in (lf, crlf):
        for candidate in (lf, crlf):
            if hashlib.sha256(candidate).hexdigest() == digest:
                return candidate
    return None


def final_summary_for(baseline_bytes, validation_bytes, active_run, provenance_bytes):
    """Return a bound final aggregate only when its snapshot provenance is valid."""
    try:
        baseline = json.loads(baseline_bytes)
        validation = json.loads(validation_bytes)
        provenance = json.loads(provenance_bytes)
        group_run = baseline['runs']['kelompok']
        if (not isinstance(group_run, str) or not group_run or active_run != group_run
                or matching_json_bytes(baseline_bytes, provenance['baseline_summary_sha256']) is None
                or validation['n_valid'] != baseline['n_valid']):
            return None
        agg = validation_for(validation_bytes, group_run)
        if (not agg or agg['n'] < 10 or agg['pool'] + agg['n'] != baseline['n_valid']):
            return None
        return validation
    except (KeyError, TypeError, ValueError):
        return None


def validation_for(path, group_run):
    if not path or not group_run:
        return None
    try:
        snapshot = json.loads(path if isinstance(path, bytes) else Path(path).read_bytes())
        runs = snapshot['runs']
        if runs['kelompok'] != group_run or not runs['validasi'] or runs['validasi'] == group_run:
            return None
        v = snapshot['validation']
        n, matched, submitted, pool, fit, overlap = (v[k] for k in (
            'n_valid', 'n_matched', 'n_submitted', 'n_pool', 'n_fit', 'overlap'))
        if any(type(x) is not int for x in (n, matched, submitted, pool, fit, overlap)):
            return None
        if not (0 < n <= matched <= submitted and 0 < fit <= pool and overlap == 0):
            return None
        out = dict(n=n, matched=matched, submitted=submitted, pool=pool, fit=fit)
        for key in ('wp', 'ml'):
            metric = v[key]; cm = metric['confusion_matrix']
            if (metric['labels'] != [0, 1] or metric['n'] != n or len(cm) != 2
                    or any(not isinstance(row, list) or len(row) != 2 for row in cm)
                    or any(type(x) is not int or x < 0 for row in cm for x in row)
                    or sum(map(sum, cm)) != n):
                return None
            if key == 'wp':
                actual_support = list(map(sum, cm))
            elif list(map(sum, cm)) != actual_support:
                return None
            out[key] = cm[0][0] + cm[1][1]
            out[key + '_matrix'] = cm
        return out
    except (OSError, KeyError, IndexError, TypeError, ValueError):
        return None
