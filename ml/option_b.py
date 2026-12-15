"""Draft ordinal scale for the six attributes in the research workbook."""
import re

CATEGORY_SCORES = {
    'C1': dict(zip(('3,00–3,24', '3,25–3,49', '3,50–3,74', '3,75–4,00'), range(2, 6))),
    'C2': dict(zip(('Sangat mampu', 'Mampu', 'Cukup', 'Kurang mampu', 'Sangat kurang mampu'), range(1, 6))),
    'C3': dict(zip(('Belum memiliki tujuan', 'Memiliki gambaran umum', 'Memiliki tujuan yang cukup jelas',
                    'Memiliki tujuan dan rencana yang jelas',
                    'Memiliki tujuan, rencana, dan kontribusi yang ingin diwujudkan'), range(1, 6))),
    'C4': dict(zip(('Belum memiliki prestasi', 'Tingkat program studi/fakultas', 'Tingkat universitas',
                    'Tingkat regional/nasional', 'Tingkat internasional'), range(1, 6))),
    'C5': dict(zip(('Tidak pernah mengikuti', 'Pernah mengikuti kegiatan', 'Menjadi anggota aktif',
                    'Menjadi pengurus', 'Menjadi ketua atau memiliki kontribusi besar'), range(1, 6))),
    'C6': dict(zip(('Tidak bersedia', 'Kurang bersedia', 'Cukup bersedia', 'Bersedia',
                    'Sangat bersedia dan siap berkontribusi aktif'), range(1, 6))),
}
FEATURES = tuple(CATEGORY_SCORES)
NAMES = {'C1': 'IPK', 'C2': 'Tingkat kebutuhan ekonomi keluarga',
         'C3': 'Motivasi dan rencana karier', 'C4': 'Tingkat prestasi',
         'C5': 'Keterlibatan sosial/organisasi', 'C6': 'Kesediaan edukasi BI dan GenBI'}
WEIGHTS = {'C1': 20, 'C2': 30, 'C3': 10, 'C4': 15, 'C5': 15, 'C6': 10}


def canonical_category(code, value):
    if not isinstance(value, str):
        return None
    if code == 'C1':
        value = re.sub(r'\s*[-‐‑‒–—−]\s*', '–', value.strip())
    return value if value in CATEGORY_SCORES.get(code, ()) else None


def score_category(code, value):
    """Return score for an exact supported category, otherwise None."""
    category = canonical_category(code, value)
    return None if category is None else CATEGORY_SCORES[code][category]
