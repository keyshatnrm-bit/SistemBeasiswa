import json
from datetime import datetime

import pytest
from openpyxl import Workbook

from scripts.form_workbook import HEADERS, main


PRIVATE = 'PRIVATE_SYNTHETIC_RESPONSE'
ROW = (datetime(2026, 10, 25, 11), PRIVATE, PRIVATE, 'Kategori ekonomi sintetis',
       '3,50', 'Anggota aktif', PRIVATE, PRIVATE, 'Tingkat Universitas')


def workbook(tmp_path, rows, headers=HEADERS, *, reverse=False, extra_sheet=False):
    path = tmp_path / f'{PRIVATE}.xlsx'
    book = Workbook()
    book.active.title = PRIVATE
    book.active.append(tuple(reversed(headers)) if reverse else headers)
    for row in rows:
        book.active.append(tuple(reversed(row)) if reverse else row)
    if extra_sheet:
        book.create_sheet('extra').sheet_state = 'hidden'
    book.save(path)
    book.close()
    return path


def test_audit_only_aggregates(tmp_path, capsys):
    partial = (None, None, None, ROW[3], '3,50–3,74', None, *ROW[6:8], 'Tingkat Regional/Nasional')
    unreadable = ('timestamp nonstandard', *ROW[1:4], '4,20–5,00', 'Peran sintetis lain',
                  *ROW[6:8], 'Kategori tanpa padanan')
    time_text = ('10/25/2026 11:00', *ROW[1:])
    path = workbook(tmp_path, [ROW, ROW, time_text, partial, unreadable, (None,) * len(ROW)],
                    tuple(f'  {h.upper()}  ' for h in HEADERS), reverse=True)
    before = path.read_bytes()
    assert main([str(path)]) == 0
    out, err = capsys.readouterr()
    assert not err
    for secret in (PRIVATE, '10/25/2026', 'Anggota aktif', 'Kategori ekonomi sintetis'):
        assert secret not in out
    report = json.loads(out)
    assert report['status'] == 'belum_siap'
    assert report['baris_respons'] == 5
    assert report['baris_layak'] == 0
    assert report['struktur_respons'] == dict(valid=3, perlu_verifikasi=1, ditolak=1)
    assert report['minimum_setelah_reservasi'] == 60
    assert report['tanpa_metadata'] == report['cap_waktu_tidak_valid'] == 1
    assert report['kosong_per_kolom']['organisasi'] == 1
    assert report['kriteria']['C1'] == dict(cocok_skala_draft=3, kosong=0, ambigu=1,
                                           tidak_cocok=1, kolom_tidak_ada=0)
    assert report['kriteria']['C2']['tidak_cocok'] == report['kriteria']['C3']['kolom_tidak_ada'] == 5
    assert report['kriteria']['C4']['ambigu'] == 1
    assert report['kriteria']['C4']['tidak_cocok'] == report['kriteria']['C5']['tidak_cocok'] == 1
    assert report['indikasi_duplikat'] == {
        'baris_lengkap': dict(kelompok=1, baris=2, lebih_dari_satu_per_kelompok=1),
        'jawaban_lengkap': dict(kelompok=1, baris=3, lebih_dari_satu_per_kelompok=2),
        'cap_waktu': dict(kelompok=1, baris=3, lebih_dari_satu_per_kelompok=2),
    }
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize('problem', ['header', 'extra_cell', 'formula', 'cell_error', 'hidden_sheet', 'corrupt', 'missing'])
def test_invalid_workbook_does_not_echo_or_export(tmp_path, capsys, problem):
    if problem in ('corrupt', 'missing'):
        path = tmp_path / f'{PRIVATE}.xlsx'
        if problem == 'corrupt':
            path.write_text(PRIVATE)
    else:
        rows = [ROW]
        if problem == 'extra_cell':
            rows.append((*ROW, PRIVATE))
        if problem == 'formula':
            rows.append((*ROW[:-1], f'="{PRIVATE}"'))
        if problem == 'cell_error':
            rows.append((*ROW[:-1], '#VALUE!'))
        headers = (*HEADERS[:-1], HEADERS[0]) if problem == 'header' else HEADERS
        path = workbook(tmp_path, rows, headers, extra_sheet=problem == 'hidden_sheet')
    assert main([str(path)]) == 2
    out, err = capsys.readouterr()
    assert not out
    assert err and PRIVATE not in err and 'Traceback' not in err
