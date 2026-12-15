"""Audit lokal Opsi B. CLI hanya menampilkan agregat; tidak mengimpor atau melatih model.

Manifest JSON privat versi 1: {version, purpose, workbook_sha256, entries}.
Setiap entri: {source_row, pseudonym, evidence_ref, decision}. Gunakan purpose
'option-b-research', nomor baris fisik Excel (header = 1), dan decision
'granted', 'denied', atau 'withdrawn'. Panggil row_bindings() secara lokal
untuk menyiapkan pengikatan, bukan sebagai bukti. Operator berwenang mencatat
entri hanya setelah memeriksa persetujuan penelitian asli serta keterkaitannya
ke respons yang tepat. evidence_ref adalah referensi privat unik ke catatan itu;
perangkat lunak memeriksa pengikatan, bukan keaslian bukti atau identitas.
"""
import argparse
import hashlib
import hmac
import json
import re
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

from ml.option_b import FEATURES, canonical_category, score_category
from scripts.form_workbook import HEADERS, WorkbookError, _blank, _snapshot, _snapshot_rows, _timestamp

PURPOSE = 'option-b-research'
COLUMNS = dict(zip(FEATURES, (4, 3, 6, 8, 5, 7)))
EVIDENCE_ERROR = 'Manifest bukti izin tidak valid atau tidak cocok dengan snapshot respons.'


def _read_rows(path):
    data = _snapshot(path)
    with closing(_snapshot_rows(data)) as rows:
        header = [value.strip() if isinstance(value, str) else value for value in next(rows, ())]
        if len(header) != len(HEADERS) or set(header) != set(HEADERS):
            raise WorkbookError('Header ekspor formulir tidak sesuai atau ganda.')
        order = [header.index(name) for name in HEADERS]
        records = {}
        for row_number, row in enumerate(rows, 2):
            if not row:
                continue
            if len(row) > len(header):
                raise WorkbookError('Ada data di luar kolom formulir.')
            records[row_number] = [row[i] if i < len(row) else None for i in order]
    return hashlib.sha256(data).hexdigest(), records


def _bindings(digest, rows, key):
    if not isinstance(key, bytes) or len(key) != 32:
        raise WorkbookError('Gunakan kunci privat acak tepat 32 byte.')
    return {n: 'OB-' + hmac.digest(key, f'{PURPOSE}:row:v1:{digest}:{n}'.encode('ascii'), 'sha256').hex()[:40]
            for n in rows}


def row_bindings(path, key):
    """Private in-memory (workbook_sha256, {Excel row number: pseudonym}); never log."""
    digest, rows = _read_rows(path)
    return digest, _bindings(digest, rows, key)


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise WorkbookError(EVIDENCE_ERROR)
    return result


def _read_evidence(path, digest, bindings):
    if path is None:
        return {}
    try:
        with Path(path).open('rb') as stream:
            data = stream.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise WorkbookError(EVIDENCE_ERROR)
        manifest = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique_keys)
    except (OSError, ValueError, RecursionError):
        raise WorkbookError(EVIDENCE_ERROR) from None
    if (not isinstance(manifest, dict) or set(manifest) != {'version', 'purpose', 'workbook_sha256', 'entries'}
            or type(manifest['version']) is not int or manifest['version'] != 1 or manifest['purpose'] != PURPOSE
            or manifest['workbook_sha256'] != digest or not isinstance(manifest['entries'], list)
            or len(manifest['entries']) > len(bindings)):
        raise WorkbookError(EVIDENCE_ERROR)
    decisions, refs = {}, set()
    for entry in manifest['entries']:
        if not isinstance(entry, dict) or set(entry) != {'source_row', 'pseudonym', 'evidence_ref', 'decision'}:
            raise WorkbookError(EVIDENCE_ERROR)
        row, pseudonym, ref, decision = (entry[k] for k in ('source_row', 'pseudonym', 'evidence_ref', 'decision'))
        if (type(row) is not int or row not in bindings or row in decisions
                or not isinstance(pseudonym, str) or not re.fullmatch(r'OB-[0-9a-f]{40}', pseudonym)
                or not hmac.compare_digest(pseudonym, bindings[row])
                or not isinstance(ref, str) or not ref.strip() or ref != ref.strip() or len(ref) > 256 or ref in refs
                or decision not in ('granted', 'denied', 'withdrawn')):
            raise WorkbookError(EVIDENCE_ERROR)
        refs.add(ref)
        decisions[row] = decision
    return decisions


def adapt_workbook(path, *, key=None, evidence_path=None):
    """Return aggregate audit and separate private eligible records, in memory only.

    Eligibility here covers data readiness, not methodology approval, cohort
    minimums, administrative verification, or decisions on scholarship awards.
    """
    digest, rows = _read_rows(path)
    if evidence_path is not None and key is None:
        raise WorkbookError('Kunci privat wajib untuk mencocokkan manifest bukti izin.')
    bindings = _bindings(digest, rows, key) if key is not None else {}
    decisions = _read_evidence(evidence_path, digest, bindings)
    metadata = dict.fromkeys(('lengkap', 'perlu_verifikasi'), 0)
    attributes = dict.fromkeys(('lengkap', 'ditolak'), 0)
    consent = dict.fromkeys(('belum_tersedia', 'granted', 'denied', 'withdrawn'), 0)
    criteria = {code: dict.fromkeys(('cocok', 'varian_ipk', 'kosong', 'tidak_dikenal'), 0) for code in FEATURES}
    eligible = []
    for n, row in rows.items():
        metadata_ok = _timestamp(row[0]) is not None and all(isinstance(v, str) and v.strip() for v in row[1:3])
        metadata['lengkap' if metadata_ok else 'perlu_verifikasi'] += 1
        decision = decisions.get(n, 'belum_tersedia')
        consent[decision] += 1
        categories = {}
        for code, i in COLUMNS.items():
            category = canonical_category(code, row[i])
            if category is None:
                criteria[code]['kosong' if _blank(row[i]) else 'tidak_dikenal'] += 1
            else:
                categories[code] = category
                criteria[code]['cocok'] += 1
                criteria[code]['varian_ipk'] += category != row[i]
        attributes_ok = len(categories) == len(FEATURES)
        attributes['lengkap' if attributes_ok else 'ditolak'] += 1
        if metadata_ok and attributes_ok and decision == 'granted':
            eligible.append({'id_alternatif': bindings[n], 'attributes': categories,
                             'scores': {code: score_category(code, category) for code, category in categories.items()}})
    return {'profil': 'option-b-draft-v1', 'baris_respons': len(rows), 'metadata': metadata, 'atribut': attributes,
            'izin_penelitian': consent, 'kriteria': criteria, 'baris_layak': len(eligible),
            'pelatihan_otomatis': False}, eligible


def audit_workbook(path, *, key=None, evidence_path=None):
    return adapt_workbook(path, key=key, evidence_path=evidence_path)[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('workbook', type=Path, metavar='WORKBOOK.xlsx')
    parser.add_argument('--key-file', type=Path, metavar='PRIVATE_KEY', help='Berkas privat berisi 32 byte acak.')
    parser.add_argument('--evidence', type=Path, metavar='MANIFEST.json', help='Manifest bukti persetujuan privat.')
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error('Argumen tidak dikenal.')
    try:
        key = None
        if args.key_file is not None:
            try:
                with args.key_file.open('rb') as stream:
                    key = stream.read(33)
            except OSError:
                raise WorkbookError('Kunci privat tidak dapat dibaca.') from None
        report = audit_workbook(args.workbook, key=key, evidence_path=args.evidence)
    except WorkbookError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
