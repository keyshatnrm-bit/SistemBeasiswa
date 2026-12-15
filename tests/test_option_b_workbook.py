from scripts.option_b_workbook import _bindings
from ml.option_b import CATEGORY_SCORES, score_category


def test_option_b_scales_and_stable_binding():
    assert tuple(CATEGORY_SCORES) == ('C1', 'C2', 'C3', 'C4', 'C5', 'C6')
    assert score_category('C1', '3,00 - 3,24') == 2
    assert score_category('C2', 'Sangat kurang mampu') == 5
    assert score_category('C6', 'Sangat bersedia dan siap berkontribusi aktif') == 5
    assert _bindings('a' * 64, {2}, b'k' * 32) == _bindings('a' * 64, {2}, b'k' * 32)
    assert _bindings('a' * 64, {2}, b'k' * 32) != _bindings('b' * 64, {2}, b'k' * 32)
