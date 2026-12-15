"""Audit lokal ekspor formulir UAS. Hanya agregat; bukan jalur impor atau pelatihan."""
import argparse
import json
import re
import sys
import warnings
from collections import Counter
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

from app import create_app
from app.store import category_key, convert, db, seed_parameters, spec
from ml.option_b import FEATURES as OPTION_B_FEATURES, canonical_category as option_b_category

HEADERS = (
    'Cap waktu', 'Fakultas', 'Program Studi',
    'Bagaimana kondisi ekonomi keluarga dalam memenuhi kebutuhan pendidikan dan sehari-hari?',
    'Berapa IPK terakhir yang kamu peroleh?', 'Keterlibatan Sosial/Organisasi',
    'Motivasi & Rencana Karier', 'Kesediaan Edukasi BI & GenBI', 'Tingkat Prestasi Tertinggi',
)
MAX_BYTES = 5 * 1024 * 1024
MAX_EXPANDED = 32 * 1024 * 1024
MAX_ROWS = 10_000
MIN_TRAINING_COHORT = 60  # Setelah reservasi validasi narasumber, sebelum split luar.
GPA = r'[0-9]+(?:[.,][0-9]+)?'
STATES = ('cocok_skala_draft', 'kosong', 'ambigu', 'tidak_cocok', 'kolom_tidak_ada')


class WorkbookError(ValueError):
    """Pesan tetap, tanpa nama berkas, lembar, atau isi sel."""


def _key(value):
    return category_key(value) if isinstance(value, str) else value


def _blank(value):
    return value is None or isinstance(value, str) and not value.strip()


def _timestamp(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        # Format teks ekspor ini bulan/hari. Jangan menebak urutan lokal lain.
        for pattern in ('%m/%d/%Y %H:%M:%S', '%m/%d/%Y %H:%M'):
            try:
                return datetime.strptime(value.strip(), pattern)
            except ValueError:
                pass
    return None


def _criterion(code, value, rule):
    if code == 'C3':
        return 'kolom_tidak_ada'
    if _blank(value):
        return 'kosong'
    if code == 'C2':  # Kondisi ekonomi tidak menyatakan rupiah per bulan.
        return 'tidak_cocok'
    text = str(value).strip()
    if code == 'C1':
        span = re.fullmatch(rf'({GPA})\s*[-–—]\s*({GPA})', text)
        if span:
            low, high = (Decimal(n.replace(',', '.')) for n in span.groups())
            return 'ambigu' if 0 <= low < high <= 4 else 'tidak_cocok'
        if not re.fullmatch(GPA, text):
            return 'tidak_cocok'
        text = text.replace(',', '.')
    try:
        convert(rule, text)
    except ValueError:
        if code == 'C4':
            # Satu opsi yang mencampur level berbeda tidak bisa diberi skor tunggal.
            groups = ('jurusan|fakultas|universitas', 'regional|provinsi', 'nasional', 'internasional')
            if sum(bool(re.search(rf'\b(?:{group})\b', text.casefold())) for group in groups) > 1:
                return 'ambigu'
        return 'tidak_cocok'
    return 'cocok_skala_draft'


def _snapshot(path):
    try:
        with Path(path).open('rb') as stream:
            data = stream.read(MAX_BYTES + 1)
    except OSError:
        raise WorkbookError('XLSX tidak dapat dibaca atau tidak valid.') from None
    if not data or len(data) > MAX_BYTES:
        raise WorkbookError('Berkas kosong atau melebihi batas 5 MiB.')
    return data


def _rows(path):
    yield from _snapshot_rows(_snapshot(path))


def _snapshot_rows(data):
    try:
        with ZipFile(BytesIO(data)) as archive:
            parts = archive.infolist()
            if len(parts) > 512 or sum(p.file_size for p in parts) > MAX_EXPANDED:
                raise WorkbookError('Isi XLSX melebihi batas audit.')
        # Peringatan parser dapat memuat nama/isi dari workbook; jangan teruskan.
        with warnings.catch_warnings():
            warnings.simplefilter('error')
            with closing(load_workbook(BytesIO(data), read_only=True, keep_links=False)) as book:
                if len(book.sheetnames) != 1 or not book.worksheets or book.worksheets[0].sheet_state != 'visible':
                    raise WorkbookError('XLSX harus berisi tepat satu lembar kerja terlihat.')
                sheet = book.worksheets[0]
                sheet.reset_dimensions()
                for index, cells in enumerate(sheet.rows):
                    if index > MAX_ROWS:
                        raise WorkbookError('Batas 10.000 baris data per berkas terlampaui.')
                    if any(cell.data_type in ('f', 'e') for cell in cells):
                        raise WorkbookError('Rumus atau galat Excel tidak diizinkan.')
                    row = [cell.value for cell in cells]
                    while row and _blank(row[-1]):
                        row.pop()
                    yield row
    except WorkbookError:
        raise
    except Exception:
        raise WorkbookError('XLSX tidak dapat dibaca atau tidak valid.') from None


def _repeated(counts):
    sizes = [n for n in counts.values() if n > 1]
    return {'kelompok': len(sizes), 'baris': sum(sizes), 'lebih_dari_satu_per_kelompok': sum(n - 1 for n in sizes)}


def audit_workbook(path, specs=None, *, option_b=False):
    """Agregat saja. Tidak mengeluarkan ID, baris, timestamp, opsi, atau skor."""
    if option_b:
        return _audit_option_b(path)
    if specs is None:
        raise WorkbookError('Skema audit tidak tersedia.')
    rules = {r['code']: r for r in specs}
    criteria = {code: dict.fromkeys(STATES, 0) for code in ('C1', 'C2', 'C3', 'C4', 'C5')}
    all_rows, answers, times = Counter(), Counter(), Counter()
    missing = dict.fromkeys(('cap_waktu', 'fakultas', 'program_studi', 'ekonomi', 'ipk',
                             'organisasi', 'motivasi', 'kesediaan_edukasi', 'prestasi'), 0)
    no_metadata = invalid_time = total = 0
    structural = Counter()
    with closing(_rows(path)) as rows:
        header = [_key(v) for v in next(rows, ())]
        expected = [_key(v) for v in HEADERS]
        if len(header) != len(expected) or set(header) != set(expected):
            raise WorkbookError('Header ekspor formulir tidak sesuai atau ganda.')
        for row in rows:
            if not row:
                continue
            if len(row) > len(header):
                raise WorkbookError('Ada data di luar kolom formulir.')
            values = dict(zip(header, row))
            ordered = [values.get(h) for h in expected]
            time, faculty, program, economy, gpa, org, _, _, achievement = ordered
            total += 1
            for field, value in zip(missing, ordered):
                missing[field] += _blank(value)
            no_metadata += all(_blank(v) for v in (time, faculty, program))
            instant = _timestamp(time)
            if instant is not None:
                times[instant] += 1
            elif not _blank(time):
                invalid_time += 1
            # Kunci hanya untuk agregasi dalam proses lokal. Kesamaan bukan bukti identitas.
            normalized = tuple(None if _blank(v) else _key(v) for v in ordered)
            if any(not isinstance(v, str) or _blank(v) for v in ordered[3:]):
                structural['ditolak'] += 1
            elif instant is None or any(not isinstance(v, str) or _blank(v) for v in (faculty, program)):
                structural['perlu_verifikasi'] += 1
            else:
                structural['valid'] += 1
            all_rows[normalized] += 1
            if all(v is not None for v in normalized[3:]):
                answers[normalized[3:]] += 1
            for code, value in zip(criteria, (gpa, economy, None, achievement, org)):
                criteria[code][_criterion(code, value, rules[code])] += 1
    return {
        'status': 'belum_siap', 'baris_respons': total, 'kolom_sumber': len(HEADERS),
        'kosong_per_kolom': missing, 'tanpa_metadata': no_metadata, 'cap_waktu_tidak_valid': invalid_time,
        'struktur_respons': {key: structural[key] for key in ('valid', 'perlu_verifikasi', 'ditolak')},
        'kriteria': criteria,
        'indikasi_duplikat': {'baris_lengkap': _repeated(all_rows), 'jawaban_lengkap': _repeated(answers),
                             'cap_waktu': _repeated(times)},
        # Seluruh versi skema ini tidak memuat C3 maupun izin penelitian eksplisit.
        'hambatan': ['C2_bukan_rupiah_bulanan', 'C3_tidak_tersedia', 'izin_penelitian_tidak_tersedia'],
        'baris_layak': 0, 'minimum_setelah_reservasi': MIN_TRAINING_COHORT,
    }


def _audit_option_b(path):
    from scripts.option_b_workbook import audit_workbook
    return audit_workbook(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook', type=Path, metavar='WORKBOOK.xlsx')
    parser.add_argument('--option-b', action='store_true', help='Audit profil draft enam kriteria.')
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error('Argumen tidak dikenal.')
    # ponytail: bandingkan dengan skala operasional draft. Pemetaan final butuh keputusan narasumber.
    site = create_app({'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:'})
    with site.app_context():
        db.create_all()
        seed_parameters()
        try:
            report = audit_workbook(args.workbook, spec(), option_b=args.option_b)
        except WorkbookError as exc:
            print(exc, file=sys.stderr)
            return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
