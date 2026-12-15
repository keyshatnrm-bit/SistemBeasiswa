# /// script
# requires-python = ">=3.11"
# dependencies = ["Markdown==3.11.4", "playwright==1.66.0", "PyMuPDF>=1.25,<3"]
# ///
"""Bangun naskah publik dan PDF; tidak membaca baris responden atau DB aplikasi."""
import argparse
import base64
import json
import math
import os
import re
import tempfile
from html import escape
from pathlib import Path
from urllib.parse import unquote, quote

import sys

ROOT = Path(__file__).resolve().parents[2]
# The PEP 723 CLI may put scripts/laporan, not the repository, on sys.path.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DOC = ROOT / 'docs/03-laporan'
DESIGN = ROOT / 'docs/02-perancangan'
MD = DOC / 'laporan-kelompok.md'
PDF = DOC / 'laporan-kelompok.pdf'
MODELS = {'DecisionTreeClassifier': 'Pohon', 'MLPClassifier': 'MLP'}
ORIGINAL = {'konteks': 'diagram-konteks/01_Diagram_Konteks.png', 'dfd': 'dfd/02_DFD_Level_1.png', 'erd': 'erd/Diagram ERD Pastel 13 Tabel Terstruktur.png', 'usecase': 'use-case/Anggota_4_Use_Case.drawio.png'}
INTEGRATED = {'konteks': 'diagram-konteks/integrasi-konteks.png', 'dfd': 'dfd/integrasi-dfd-lembar-1.png',
              'erd': 'erd/relasional-v2.svg', 'usecase': 'use-case/integrasi-use-case.png'}
TITLES = {'konteks': 'Diagram konteks', 'dfd': 'DFD level 1', 'erd': 'ERD', 'usecase': 'Use case'}


def num(x, d=4):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError('Nilai agregat bukan angka terhingga.')
    return f'{x:.{d}f}'.replace('.', ',')


def count(x):
    if type(x) is not int or x < 0:
        raise ValueError('Cacah pada agregat harus bilangan bulat nonnegatif.')
    return x


def need(condition, message):
    if not condition:
        raise ValueError(message)


def table(headers, rows):
    return '\n'.join('| ' + ' | '.join(map(str, r)) + ' |' for r in [headers, ['---'] * len(headers), *rows])


def check_cm(row, n):
    m = row['confusion_matrix']
    need(len(m) == 2 and all(len(r) == 2 for r in m) and sum(count(x) for r in m for x in r) == n, 'Jumlah matriks kebingungan tidak sesuai.')
    return m[0] + m[1]


def check_validation_support(wp, ml):
    need(list(map(sum, wp)) == list(map(sum, ml)), 'Support aktual matriks validasi tidak sama.')


def read_final_summary(path, root=ROOT):
    """Read one final overlay and verify it against its baseline and active run."""
    import importlib.util

    helper_path = ROOT/'app/research_summary.py'
    spec = importlib.util.spec_from_file_location('_report_research_summary', helper_path)
    if spec is None or spec.loader is None:
        raise ValueError('Helper verifikasi agregat tidak tersedia.')
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)

    baseline_path = root/'instance/research-v2/summary.json'
    active_path = root/'instance/research-v2/models/active'
    expected_summary = root/'instance/validasi-berikut/summary.json'
    provenance_path = root/'instance/validasi-berikut/provenance.json'
    need(path.resolve() == expected_summary.resolve(), 'Ringkasan final harus berasal dari overlay validasi-berikut.')
    try:
        baseline_bytes = baseline_path.read_bytes()
        validation_bytes = path.read_bytes()
        active_run = active_path.read_text(encoding='ascii').strip()
        provenance_bytes = provenance_path.read_bytes()
    except OSError as exc:
        raise ValueError('Baseline, run aktif, overlay, atau provenance final tidak tersedia.') from exc
    summary = helper.final_summary_for(baseline_bytes, validation_bytes, active_run, provenance_bytes)
    need(summary is not None, 'Provenance, run aktif, cohort, jumlah valid, atau matriks validasi tidak cocok.')
    return summary


def read_summary(args, root=ROOT):
    """Final aggregate input always passes the same integrity gate as the site."""
    return read_final_summary(args.summary, root=root)


def metrics(s):
    # Never interpolate arbitrary input keys, text, paths, lists of cases, IDs or warnings.
    raw, valid, excluded = (count(s[k]) for k in ('n_raw', 'n_valid', 'n_excluded'))
    need(raw == valid + excluded and valid > 0, 'N masuk, valid dan eksklusi tidak konsisten.')
    reasons = s['reasons']; no = count(reasons.get('tanpa_persetujuan_eksplisit', 0)); zero = count(reasons.get('C3:tanggungan_nol', 0))
    other = excluded - no - zero
    need(other >= 0, 'Jumlah alasan melebihi total eksklusi.')
    labels = [count(s['labels'].get(str(i), 0)) for i in (0, 1)]
    need(sum(labels) == valid, 'Distribusi deskriptif tidak sesuai jumlah valid.')
    need(s['weights'] == [4, 3, 3, 5, 4], 'Bobot berubah; periksa tabel metode sebelum menerbitkan ulang.')
    exp = {(e['model'], e['split']): e for e in s['experiments']}
    need(len(s['experiments']) == 4 and set(exp) == {(m, r) for m in MODELS for r in ('70:30', '80:20')}, 'Perlu empat eksperimen kelompok lengkap.')
    rows, pcs, detail = [], [], []
    for ratio in ('70:30', '80:20'):
        err = []
        for model, name in MODELS.items():
            e = exp[model, ratio]; nt, ne = count(e['n_train']), count(e['n_test']); need(nt + ne == valid, 'Jumlah split tidak cocok.')
            a,b,c,d = check_cm(e,ne); need(math.isclose((a+d)/ne, e['accuracy']), 'Akurasi tidak konsisten dengan matriks.')
            rows.append([name,ratio,f'{nt}/{ne}',num(e['threshold'],5),num(100*e['accuracy'],2)+'%',num(e['macro']['f1']),f'{a}, {b} / {c}, {d}'])
            for k in ('0','1'):
                p=e['per_class'][k]; support=count(p['support']);need(support == ([a+b,c+d][int(k)]), 'Support tidak cocok.')
                pcs.append([name,ratio,k,*[num(p[h]) for h in ('precision','recall','f1')],support])
            err.append(b+c)
        detail.append(f'Pada {ratio}, pohon berbeda dari label WP pada {err[0]} kasus dan MLP pada {err[1]} kasus')
    cv=s['selection']['cv_mean']; chosen=MODELS[s['selected']['model_name']]
    v = s['validation']; nv, matched, submitted = (count(v[k]) for k in ('n_valid','n_matched','n_submitted'))
    need(0 < nv <= matched <= submitted, 'Validasi kosong atau cacahnya tidak konsisten; revisi narasi.')
    pool, fit, overlap = (count(v[k]) for k in ('n_pool','n_fit','overlap'));need(pool+nv==valid and fit<=pool and overlap==0, 'Pemisahan validasi perlu ditinjau.')
    vrows=[]; desc=[]
    for key,name in [('wp','WP'),('ml',MODELS[v['model']]+' tambahan')]:
        a,b,c,d=check_cm(v[key],nv); pct=v[key]['percent'];need(math.isclose((a+d)*100/nv,pct), 'Persentase validasi tidak cocok.')
        vrows.append([name,f'{a+d}/{nv}',num(pct,2)+'%',f'{a}, {b} / {c}, {d}']);desc.append(f'{name}: {b} label manual 0 dipetakan ke 1, dan {c} label manual 1 dipetakan ke 0.')
    check_validation_support(v['wp']['confusion_matrix'], v['ml']['confusion_matrix'])
    gap=max(0,10-nv); gaptext=(f'Kurang {gap} pasangan sah dari minimum sepuluh.' if gap else 'Minimum sepuluh pasangan sah tercapai.')
    return {
        'ikhtisar': f'Survei memuat {raw} respons; {valid} alternatif lolos pemeriksaan. Dua model dibandingkan pada pembagian 70:30 dan 80:20. Pada uji 70:30, akurasi MLP terhadap label WP adalah {num(exp["MLPClassifier","70:30"]["accuracy"]*100,2)}%. Terhadap {nv} penilaian manual yang disisihkan dari eksperimen tambahan, kesesuaian WP adalah {vrows[0][2]} dan model {vrows[1][2]}. {gaptext} Perbedaan ini membatasi penggunaan prediksi sebagai nasihat bagi pemohon.',
        'sampel': table(['Tahap','Jumlah','Dasar perlakuan'],[['Respons mentah',raw,'Satu versi ekspor, sebelum filter'],['Tanpa izin eksplisit',no,'Tidak diikutkan'],['Berizin, tanggungan nol',zero,'Bertentangan dengan definisi yang menyertakan responden'],*([['Eksklusi lain',other,'Rincian pada catatan preprocessing terbatas']] if other else []),['Total dikeluarkan',excluded,'Jumlah seluruh alasan eksklusi'],['Alternatif valid',valid,('Memenuhi' if valid>=60 else 'Belum memenuhi')+' minimum 60']]),
        'deskriptif': f'Pada {valid} alternatif, S berkisar {num(s["s_range"][0],6)}–{num(s["s_range"][1],6)}, V berkisar {num(s["v_range"][0],6)}–{num(s["v_range"][1],6)}, dan jumlah V = {num(s["sum_v"],6)}. Dengan median seluruh S = **{num(s["threshold"],6)}**, terdapat {labels[0]} alternatif kelas 0 dan {labels[1]} kelas 1.',
        'ekstrem_wp': table(['Posisi deskriptif (tanpa identitas)', 'S', 'V'],
            [['Tertinggi', num(s['s_range'][1], 7), num(s['v_range'][1], 7)],
             ['Terendah', num(s['s_range'][0], 7), num(s['v_range'][0], 7)]]),
        'pilihan': f'Pada pemilihan internal, rerata F1 makro adalah {num(cv["MLPClassifier"])} untuk MLP dan {num(cv["DecisionTreeClassifier"])} untuk pohon; model kelompok terpilih ialah **{chosen}**. Nilai ini berasal dari validasi silang bagian latih, bukan akurasi pada set uji.',
        'metrik': 'Baris matriks = aktual menurut WP; kolom = prediksi, urutan kelas 0 lalu 1. Notasi “a, b / c, d” menyatakan dua baris, dengan a dan d pada diagonal. Nilai ditampilkan setelah pembulatan; label dihitung pada presisi penuh.\n\n'+table(['Model','Split','Latih/uji','Median S latih','Akurasi','F1 makro','Matriks'],rows),
        'perkelas':'### Kinerja tiap kelas pada data uji\n\n'+table(['Model','Split','Kelas','Precision','Recall','F1','Support'],pcs),
        'interpretasi':'. '.join(detail)+'. Precision mengukur proporsi prediksi kelas yang sesuai target; recall mengukur proporsi anggota kelas aktual yang ditemukan. F1 menyeimbangkan keduanya; F1 makro memberi bobot sama bagi dua kelas. Kedua split berasal dari survei yang sama, bukan replikasi independen. Selisih satu kasus pada set uji kecil tidak membuktikan keunggulan pada angkatan lain.',
        'validasi':f'Dari {submitted} penilaian, {matched} cocok unik dan {nv} memenuhi syarat validasi. {gaptext} Penilaian tambahan dalam berkas sumber bukan fitur maupun label latih. Untuk run khusus ini, {nv} kasus disisihkan sebelum semua fit; {pool} tersisa, {fit} dipakai melatih dan {pool-fit} untuk uji luar. Irisan kasus validasi dengan kumpulan eksperimen tambahan: {overlap}. Ambang S latihnya **{num(v["threshold"],6)}**, bukan median seluruh survei.\n\n'+table(['Pembanding','Sesuai/total','Kesesuaian','Matriks manual × keluaran'],vrows)+'\n\n'+ ' '.join(desc)+' Baris adalah keputusan manual 0/1, kolom keluaran 0/1. Pemisahan data dapat diperiksa pada pipeline; belum ada bukti bahwa narasumber sama sekali belum pernah melihat hasil sistem sebelumnya.'}


def figure(path, title, caption):
    path = path.resolve(); need((path.is_relative_to(DESIGN) or path.is_relative_to(DOC/'gambar')) and path.suffix.lower() in {'.png','.jpg','.jpeg','.svg'} and path.is_file(), 'Gambar tidak ditemukan atau di luar direktori diagram/gambar.')
    url = quote(os.path.relpath(path, DOC).replace('\\','/'),safe='/.-_')
    return f'![{title}]({url})\n\n*{caption}*'


def expand(args):
    source = (DOC / 'laporan.template.md').read_text(encoding='utf-8')
    tokens = metrics(read_summary(args))
    for i,key in enumerate(ORIGINAL,1):
        path = getattr(args,key) or DESIGN/INTEGRATED[key]
        origin = 'rancangan anggota' if path.resolve() == (DESIGN/ORIGINAL[key]).resolve() else 'versi integrasi untuk tinjauan tim'
        tokens['gambar_'+key]=figure(path, TITLES[key], f'Gambar {i if key!="usecase" else 6}. {TITLES[key]} · {origin}.')
    tokens['gambar_ui'] = '\n\n'.join(figure(DOC/'gambar'/f'{name}.png', name, f'Gambar {i}. {cap}') for i,(name,cap) in enumerate([('beranda','Beranda: peringkat WP dibedakan dari keputusan resmi.'),('prediksi','Halaman prediksi setelah tautan dibuka; lima isian tanpa bobot.')],4))
    return re.sub(r'\{\{(\w+)\}\}', lambda m: tokens[m[1]], source)


def render(source,browser_name,qa=None):
    import markdown
    import pymupdf
    from playwright.sync_api import sync_playwright

    css=(Path(__file__).with_name('laporan.css')).read_text(encoding='utf-8')
    pieces=source.strip().split('\n---\n');need(12<=len(pieces)<=15,'Jumlah bagian harus 12–15.')
    sections=[];titles=[]
    def embed(match):
        path=(DOC / unquote(match[1])).resolve()
        need(path.is_relative_to(DESIGN) or path.is_relative_to(DOC/'gambar'), 'Sumber gambar di luar direktori yang diizinkan.')
        mime={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.svg':'image/svg+xml'}[path.suffix.lower()]
        return 'src="data:'+mime+';base64,'+base64.b64encode(path.read_bytes()).decode()+'"'
    for i,s in enumerate(pieces,1):
        title=re.search(r'^# (.+)$',s,re.M)[1];titles.append(title)
        h=markdown.markdown(s.strip(),extensions=['tables'])
        h=re.sub('src="([^"]+)"',embed,h)
        sections.append(f'<section class="page p{i}"><div class="kicker">UAS SISTEM INFORMASI <b> / </b> LAPORAN KELOMPOK</div>{h}<footer>Studi beasiswa internal fakultas <span>{i:02} / {len(pieces):02}</span></footer></section>')
    html=f'<!doctype html><html lang="id"><meta charset="UTF-8"><title>Seleksi beasiswa internal fakultas – laporan kelompok</title><style>{css}</style><body>'+''.join(sections)+'</body></html>'
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
        candidate=Path(tmp)/'laporan.pdf'
        with sync_playwright() as p:
            b=p.chromium.launch(channel=None if browser_name=='chromium' else browser_name)
            page=b.new_page(java_script_enabled=False);page.route('**/*',lambda r:r.abort());page.set_content(html,wait_until='load');page.emulate_media(media='print')
            for i,sec in enumerate(page.locator('.page').all(),1):
                overflow=sec.evaluate('s => Array.from(s.children).filter(e=>e.tagName!=="FOOTER").some(e=>e.getBoundingClientRect().bottom>s.querySelector("footer").getBoundingClientRect().top-8)');need(not overflow,f'Isi melewati kaki halaman {i}; ringkas teks atau gambar.')
            page.pdf(path=candidate,prefer_css_page_size=True,print_background=True,tagged=True);b.close()
        with pymupdf.open(candidate) as pdf:
            need(len(pdf)==len(pieces),'Pemenggalan halaman menyimpang.')
            for i,p in enumerate(pdf):
                text=' '.join(p.get_text().split());need(titles[i] in text and (i == 0 or f'{i+1:02} / {len(pdf):02}' in text),f'Teks judul/folio hilang di halaman {i+1}.');need(all(w[0]>=32 and w[2]<=p.rect.width-32 for w in p.get_text('words')),f'Teks melampaui margin halaman {i+1}.')
            if qa:
                from PIL import Image,ImageOps,ImageDraw
                qa.mkdir(parents=True,exist_ok=True); thumbs=[]
                for i,p in enumerate(pdf,1):
                    pix=p.get_pixmap(matrix=pymupdf.Matrix(1,1));im=Image.frombytes('RGB',[pix.width,pix.height],pix.samples);im.save(qa/f'{i:02}.png');im.thumbnail((288,408));thumbs.append(im)
                sheet=Image.new('RGB',(len(thumbs[:5])*300,((len(thumbs)+4)//5)*424),'#c8cfce');[sheet.paste(im,(300*(i%5)+6,424*(i//5)+5)) for i,im in enumerate(thumbs)];sheet.save(qa/'contact.png')
        data=candidate.read_bytes()
    return data,len(pieces)


def source_for_args(args):
    """Load an existing public draft or expand a verified final aggregate."""
    return MD.read_text(encoding='utf-8') if args.from_md else expand(args)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--summary',type=Path,default=ROOT/'instance/validasi-berikut/summary.json');ap.add_argument('--from-md',action='store_true',help='Render naskah publik tanpa mengakses agregat lokal.');ap.add_argument('--browser',default='chrome');ap.add_argument('--qa',type=Path)
    for k in ORIGINAL: ap.add_argument('--'+k,type=Path,help='Gambar integrasi terverifikasi di docs/02-perancangan/.')
    args=ap.parse_args();source=source_for_args(args);data,n=render(source,args.browser,args.qa)
    if not args.from_md:MD.write_text(source,encoding='utf-8')
    PDF.write_bytes(data);print(f'{MD.name} dan {PDF.name} | {n} halaman | {len(data):,} byte')


if __name__=='__main__':main()
