"""Tambah satu keputusan asli pada baseline beku; hanya latih model pembanding."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from app import create_app
from app.modelio import checked_id
from ml import research as r
from ml.engine import agreement, predict, rank


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def update(source, base, manual, extra, out):
    if out.exists():
        raise FileExistsError('Tujuan sudah ada; tidak ada hasil yang ditimpa.')
    if out.resolve().is_relative_to(base.resolve()):
        raise ValueError('Keluaran harus di luar snapshot sumber.')
    stats = load(base / 'summary.json')
    cfg = load(base / 'parameters.json')
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    group = checked_id((base / 'models/active').read_text(encoding='ascii').strip())
    if stats['source_sha256'] != digest or stats['runs']['kelompok'] != group:
        raise ValueError('Versi dataset atau model kelompok berbeda.')
    parsed = r.parse_survey(source, cfg)
    rows = {item['code']: item['scores'] for item in parsed['records']}
    matches = r.reconcile(parsed, load(manual))
    if (matches != load(base / 'reconciliation.json') or len(rows) != stats['n_valid']
            or stats['validation']['n_submitted'] != len(matches)):
        raise ValueError('Baseline atau penilaian awal berbeda; tinjau sebelum melanjutkan.')
    labels = {m['code']: m['label'] for m in matches if m['status'] == 'valid'}
    if len(labels) != stats['validation']['n_valid']:
        raise ValueError('Jumlah pasangan awal berbeda.')
    with extra.open(encoding='utf-8-sig', newline='') as f:
        csv_input = csv.DictReader(f); new = list(csv_input)
        if csv_input.fieldnames != ['id_alternatif', 'label_narasumber'] or len(new) != 1 or None in new[0]:
            raise ValueError('Perlu tepat satu keputusan baru dengan header id_alternatif,label_narasumber.')
    code, value = new[0]['id_alternatif'], new[0]['label_narasumber']
    if code not in rows or code in {m['code'] for m in matches} or value not in ('0', '1'):
        raise ValueError('Alternatif belum sah, sudah dinilai, atau keputusan bukan 0/1.')
    annotation = next(c['annotation'] for c in parsed['candidates'] if c['code'] == code)
    if annotation and annotation != ('ya' if value == '1' else 'tidak'):
        raise ValueError('Anotasi sumber berbeda; klarifikasi, jangan memilih label sendiri.')
    labels[code] = int(value)
    if len(labels) < 10:
        raise ValueError('Minimum sepuluh pasangan sah belum tercapai.')
    pool = sorted(rows.keys() - labels.keys())
    if len(pool) < 60:
        raise ValueError('Butuh minimal 60 alternatif valid setelah reservasi; tidak ada model yang dilatih.')
    out.mkdir(parents=True, exist_ok=False)
    site = create_app({'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:', 'MODEL_DIR': str(out / 'models')})
    with site.app_context():
        bundle, report, run = r.run_model(out, 'validasi', pool, [rows[c] for c in pool], cfg, (.3,), digest)
    with (out/'models'/run/'split-30.csv').open(encoding='utf-8-sig') as f:
        actual = [x['id_alternatif'] for x in csv.DictReader(f)]
    if sorted(actual) != pool or set(actual).intersection(labels):
        raise ValueError('Isi manifest tidak cocok; ringkasan tidak diterbitkan.')
    wp = {x['code']: x['label'] for x in rank(list(labels), [rows[c] for c in labels], cfg, bundle['threshold'])}
    cases = [dict(code=c, manual=v, wp=wp[c], ml=predict(bundle, rows[c], cfg)) for c, v in labels.items()]
    r.table(out/'validasi-kasus.csv', ['code','manual','wp','ml'], cases)
    v = stats['validation']; v.update(n_submitted=len(matches)+1, n_matched=sum(bool(m['code']) for m in matches)+1,
        n_valid=len(labels), n_pool=len(pool), n_fit=report['splits'][0]['n_train'], overlap=0, status='DONE',
        model=bundle['model_name'], threshold=bundle['threshold'],
        **{k: agreement(list(labels.values()), [x[k] for x in cases]) for k in ('wp','ml')})
    stats['runs']['validasi']=run; stats['warnings']['validasi']=report['warnings']
    r.dump(out/'provenance.json', {'source_sha256':digest,'baseline_summary_sha256':hashlib.sha256((base/'summary.json').read_bytes()).hexdigest(),
           'additional_rating_sha256':hashlib.sha256(extra.read_bytes()).hexdigest(), 'seed':88,'rule':'median_train_S','split':'70:30'})
    r.dump(out/'summary.json', stats)  # readiness marker, last
    return stats


def main():
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--extra',type=Path,required=True)
    ap.add_argument('--out',type=Path,required=True); a=ap.parse_args(); private=(r.ROOT/'instance').resolve()
    if a.out.resolve().parent != private or not a.extra.resolve().is_relative_to(private):
        ap.error('CSV harus berada di instance/; tujuan harus subfolder baru langsung di instance/.')
    result=update(r.ROOT/'data/raw/dataset_beasiswa.csv',private/'research',private/'manual-reference.json',a.extra,a.out.resolve())
    print('Pasangan sah:',result['validation']['n_valid'],'· irisan:',result['validation']['overlap'],'· ringkasan:',a.out/'summary.json')


if __name__=='__main__': main()
