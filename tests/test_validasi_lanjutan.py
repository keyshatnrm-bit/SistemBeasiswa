"""A single offline reassessment, exclusively synthetic data."""
import csv
import json
import random

import pytest


def test_one_new_rating_only_validation_run(tmp_path):
    from ml import research
    from ml.validasi_lanjutan import update

    src = tmp_path / 'fixture.csv'; rng = random.Random(24); refs = []
    with src.open('w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['Timestamp', research.CONSENT, *research.QUESTIONS])
        for i in range(80):
            vals = [str(rng.choice([2.6, 3, 3.4, 3.6, 4])), str(i*105000), str(1+i%6),
                    rng.choice(['Tidak ada','Tingkat Nasional']), rng.choice(['Anggota aktif','Anggota pasif'])]
            w.writerow([f'q{i}', 'Ya, saya setuju', *vals]);
            if i < 9: refs.append(dict(id=f'Q{i}', values=vals, label=i%2))
    manual = tmp_path / 'refs.json'; manual.write_text(json.dumps(refs), encoding='utf-8')
    old = tmp_path / 'baseline'; baseline = research.build(src, old, manual)
    original = (old / 'summary.json').read_bytes(); active = (old/'models/active').read_bytes()
    extra = tmp_path/'new.csv'; target = tmp_path/'v-next'
    def set_code(c): extra.write_text('id_alternatif,label_narasumber\n'+c+',1\n', encoding='utf-8')
    set_code('A001')
    with pytest.raises(ValueError): update(src, old, manual, extra, target)
    assert not target.exists()
    set_code('A010'); result = update(src, old, manual, extra, target)
    v=result['validation']; assert (v['n_valid'],v['n_fit'],v['n_pool'],v['overlap']) == (10,49,70,0)
    assert v['status']=='DONE' and all(sum(map(sum,v[k]['confusion_matrix']))==10 for k in ('wp','ml'))
    vid=result['runs']['validasi']; assert result['runs']['kelompok']==baseline['runs']['kelompok']
    assert [d.name for d in (target/'models').iterdir()]==[vid]
    manifest=target/'models'/vid/'split-30.csv'
    with manifest.open(encoding='utf-8-sig') as f: assert set(row['id_alternatif'] for row in csv.DictReader(f))=={f'A{i:03d}' for i in range(11,81)}
    assert result['experiments']==baseline['experiments'] and result['individual']==baseline['individual']
    assert (old/'summary.json').read_bytes()==original and (old/'models/active').read_bytes()==active
    with pytest.raises(FileExistsError): update(src, old, manual, extra, target)
