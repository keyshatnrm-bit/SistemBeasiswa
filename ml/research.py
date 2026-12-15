"""Reproducible offline survey run. Raw input is read-only; output is a NEW private directory."""
import argparse
import csv
import hashlib
import json
import math
import warnings
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from decimal import Decimal, InvalidOperation
from time import perf_counter

from sklearn.model_selection import train_test_split
from app import create_app
from app.commands import _individual_specs, _key
from app.modelio import publish
from app.store import db, seed_parameters, spec, convert, category_key, add_records, matrix, WPRun, signature
from ml.engine import train, rank, predict, agreement

QUESTIONS = ['IPK terakhir','Penghasilan orang tua per bulan','Jumlah tanggungan keluarga',
             'Prestasi yang pernah diperoleh','Tingkat keaktifan organisasi']
CODES = ['C1','C2','C3','C4','C5']
CONSENT = 'Persetujuan penggunaan data untuk penelitian'
ROOT = Path(__file__).resolve().parents[1]


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False),encoding='utf-8')


def table(path, fields, rows):
    with path.open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)


def parse_survey(path, specs):
    with path.open(encoding='utf-8-sig', newline='') as f:
        r=csv.DictReader(f); headers=[k.strip() for k in r.fieldnames or []]; r.fieldnames=headers
        if len(set(headers))!=len(headers) or not set([*QUESTIONS,CONSENT,'Timestamp'])<=set(headers):
            raise ValueError('Header CSV Form tidak sesuai atau ganda.')
        source=[row for row in r if any(row.values())]
    if [s['code'] for s in specs] != CODES: raise ValueError('Eksperimen ini khusus C1–C5.')
    times=Counter(row['Timestamp'] for row in source); records=[]; excluded=[]; candidates=[]; crosswalk=[]
    missing=Counter(); unknown=Counter(); flag_high=0
    for pos, row in enumerate(source,1):
        if None in row or None in row.values(): raise ValueError(f'Lebar CSV tidak konsisten, baris data {pos}.')
        # Use source position ONLY inside this immutable snapshot, not as a feature or identity across exports.
        code=f'A{pos:03d}'; base={'source_row':pos+1,'code':code}
        if row[CONSENT].strip().casefold()!='ya, saya setuju':
            excluded.append(dict(base,reason='tanpa_persetujuan_eksplisit')); continue
        vals=[row[k].strip() for k in QUESTIONS]; scores=[]; problems=[]
        if not row['Timestamp'] or times[row['Timestamp']]!=1: problems.append('identitas_respons_ambigu')
        for c,val in zip(specs,vals):
            if not val: missing[c['code']]+=1
            try: scores.append(convert(c,val))
            except ValueError:
                reason='kosong' if not val else ('tanggungan_nol' if c['code']=='C3' and val in {'0','0.0'} else 'luar_skala')
                problems.append(f"{c['code']}:{reason}"); unknown[c['code']]+=1
        crosswalk.append(dict(base,timestamp=row['Timestamp']))
        candidates.append(dict(code=code,values=vals,status='tidak_valid' if problems else 'valid',
                               annotation=row.get('Kolom 1','').strip().casefold()))
        if problems: excluded.append(dict(base,reason=';'.join(problems))); continue
        if Decimal(vals[1])>=100_000_000: flag_high+=1  # review flag only, never a filter
        records.append(dict(code=code,values=vals,scores=scores))
    return dict(n_raw=len(source),records=records,excluded=excluded,candidates=candidates,crosswalk=crosswalk,
                missing=dict(missing),invalid_fields=dict(unknown),income_ge_100m=flag_high,
                duplicate_timestamps=sum(n-1 for n in times.values() if n>1),
                duplicate_valid_profiles=sum(n-1 for n in Counter(profile(r['values']) for r in records).values() if n>1))


def profile(values):
    try: return tuple(Decimal(str(x)) for x in values[:3])+tuple(category_key(x) for x in values[3:])
    except (InvalidOperation,ValueError): return None


def reconcile(parsed, references):
    candidates=defaultdict(list)
    for row in parsed['candidates']:
        k=profile(row['values']);
        if k is not None: candidates[k].append(row)
    result=[]; keys=[profile(r['values']) for r in references]; counts=Counter(keys)
    if len({r['id'] for r in references})!=len(references): raise ValueError('ID transkripsi ganda.')
    for ref,k in zip(references,keys):
        if type(ref['label']) is not int or ref['label'] not in (0,1): raise ValueError('Label manual bukan 0/1.')
        hits=candidates.get(k,[]); match=hits[0] if len(hits)==1 and counts[k]==1 else None
        status=('ambigu' if hits else 'tidak_cocok') if match is None else match['status']
        check=match['annotation'] if match else ''
        if status=='valid' and check and check!=('ya' if ref['label'] else 'tidak'): status='anotasi_berbeda'
        result.append(dict(manual_id=ref['id'],code=match['code'] if match else None,label=ref['label'],
                           status=status,annotation_agrees=check==('ya' if ref['label'] else 'tidak') if check else None))
    return result


def run_model(root, scope, codes, X, config, splits, digest):
    started=perf_counter()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always'); bundle, report=train(codes,X,config,seed=88,splits=splits)
    report.update(scope=scope,source_sha256=digest,seconds_total=perf_counter()-started,
                  warnings=[f'{w.category.__name__}: {w.message}' for w in caught])
    bundle['cohort_code_hashes']=[_key(c) for c in codes]; bundle['source_sha256']=digest
    report['hyperparameters']={'DecisionTreeClassifier':{'max_depth':5,'min_samples_leaf':2},
        'MLPClassifier':{'hidden_layer_sizes':[12],'solver':'lbfgs','alpha':0.1,'max_iter':1000,'scaler':'StandardScaler'}}
    for split in report['splits']:
        for m in split['models'].values():
            both=list(m['per_class'].values()); m['macro']={k:sum(a[k] for a in both)/2 for k in ['precision','recall','f1']}
            m['weighted_f1']=sum(a['f1']*a['support'] for a in both)/m['n']
    run=publish(bundle,report,scope,activate=(scope=='kelompok'))
    out=root/'models'/run
    for s in report['splits']:
        tr,te=train_test_split(codes,test_size=s['test_size'],random_state=88)
        t=s['threshold']; y={r['code']:r['label'] for r in rank(codes,X,config,t)}
        table(out/f"split-{int(100*s['test_size'])}.csv",['id_alternatif','bagian','label_wp'],
              (dict(id_alternatif=i,bagian=kind,label_wp=y[i]) for kind,ids in [('latih',tr),('uji',te)] for i in ids))
    return bundle, report, run


def flat(report):
    return [dict(model=name,split=f"{100-round(s['test_size']*100)}:{round(s['test_size']*100)}",
                 n_train=s['n_train'],n_test=s['n_test'],threshold=s['threshold'],train_support=s['train_support'],**metrics)
            for s in report['splits'] for name,metrics in s['models'].items()]


def build(source, out, manual=None):
    if out.exists(): raise FileExistsError(f'Output sudah ada; tidak diubah: {out}')
    source=source.resolve(); digest=hashlib.sha256(source.read_bytes()).hexdigest()
    refs=json.loads(manual.read_text(encoding='utf-8')) if manual is not None else []
    out.mkdir(parents=True,exist_ok=False); out=out.resolve()
    site=create_app({'SQLALCHEMY_DATABASE_URI':'sqlite:///'+(out/'web.sqlite3').as_posix(), 'MODEL_DIR':str(out/'models')})
    with site.app_context():
        db.create_all();seed_parameters();db.session.commit(); specs=spec()
        parsed=parse_survey(source,specs); matches=reconcile(parsed,refs)
        rec=parsed['records']; exc=parsed['excluded']; valid=[r for r in matches if r['status']=='valid']
        stats=dict(n_raw=parsed['n_raw'],n_valid=len(rec),n_excluded=len(exc),source_sha256=digest,
            reasons=dict(Counter(r['reason'] for r in exc)), status='preliminary' if len(rec)<60 else 'minimum_terpenuhi',
            scope='Deskriptif: median S seluruh alternatif. ML: median latih per split. Validasi narasumber: model tambahan.',
            audit={k:parsed[k] for k in ['missing','invalid_fields','duplicate_timestamps','duplicate_valid_profiles','income_ge_100m']})
        dump(out/'preprocessing.json',stats); dump(out/'reconciliation.json',matches)
        table(out/'crosswalk-private.csv',['source_row','code','timestamp'],parsed['crosswalk']); table(out/'excluded.csv',['source_row','code','reason'],exc)
        table(out/'clean.csv',['id_alternatif','consent',*CODES],(dict(id_alternatif=r['code'],consent='ya',**dict(zip(CODES,r['values']))) for r in rec))
        add_records([(r['code'],dict(zip(CODES,r['values']))) for r in rec]);db.session.commit(); codes,X=matrix(specs)
        assert len(codes)==len(rec) and codes==sorted(r['code'] for r in rec)
        lookup={r['code']:r for r in rec}; assert all(x==lookup[c]['scores'] for c,x in zip(codes,X))
        table(out/'converted.csv',['id_alternatif',*CODES],(dict(id_alternatif=c,**dict(zip(CODES,x))) for c,x in zip(codes,X)))
        if len(codes) < 60:
            db.session.remove(); db.engine.dispose()
            dump(out/'summary.json', stats)
            return stats
        scores=rank(codes,X,specs); threshold=median(r['s'] for r in scores); rankings=rank(codes,X,specs,threshold)
        table(out/'wp-deskriptif.csv',['code','s','v','rank','label'],rankings)
        sm=math.fsum(r['v'] for r in rankings); assert math.isclose(sm,1,rel_tol=1e-12)
        stats.update(threshold=threshold,labels=dict(Counter(r['label'] for r in rankings)),sum_v=sm,
                     s_range=[rankings[-1]['s'],rankings[0]['s']],v_range=[rankings[-1]['v'],rankings[0]['v']],
                     weights=[s['weight'] for s in specs], n_top=sum(r['rank']==1 for r in rankings))
        dump(out/'parameters.json',specs)
        db.session.add(WPRun(signature=signature(specs),payload={'rows':rankings,'specs':specs,'threshold':threshold,
                       'model_run':None,'basis':'median_seluruh_alternatif','matrix':dict(zip(codes,X))}));db.session.commit()
        group,gr,gid=run_model(out,'kelompok',codes,X,specs,(.3,.2),digest)
        from ml.individual import profile
        personal=_individual_specs(specs, profile('0088')); _,ir,iid=run_model(out,'individual',codes,X,personal,(.3,),digest)
        group_sample=rank(codes[:3],X[:3],specs); person_sample=rank(codes[:3],X[:3],personal)
        for scope,specs_used,sample in [('kelompok',specs,group_sample),('0088',personal,person_sample)]:
            power=[s['weight']*(1 if s['kind']=='benefit' else -1)/sum(i['weight'] for i in specs_used) for s in specs_used]
            z=math.fsum(r['s'] for r in sample); lines=['# Lembar verifikasi program — '+scope,'','Tiga ID valid pertama menurut kode; denominasi V hanya dari sampel ini. Bukan bukti tulisan tangan.','',f'C1–C5; bobot awal: {[s["weight"] for s in specs_used]}; eksponen bertanda: {power}.','']
            for r in sample:
                item=lookup[r['code']]; factors=[v**p for v,p in zip(item['scores'],power)]; ss=math.prod(factors);assert math.isclose(ss,r['s']) and math.isclose(ss/z,r['v'])
                lines += [f"## {r['code']} (peringkat {r['rank']})",'Nilai mentah: '+ ' | '.join(item['values']),'Baris matriks keputusan (C1–C5): '+str(item['scores']), 'S = '+' × '.join(f'{v}^({p:.9f})' for v,p in zip(item['scores'],power)), '  = '+' × '.join(f'{v:.9f}' for v in factors)+f' = {ss:.9f}',f"V = {ss:.9f} / {z:.9f} = {r['v']:.9f}",'']
            (out/f'wp-tiga-{scope}.md').write_text('\n\n'.join(lines),encoding='utf-8')
        stats.update(experiments=flat(gr),selected=gr['selected'],selection=gr['selection'],individual=flat(ir),
                     runs={'kelompok':gid,'individual':iid},warnings={'kelompok':gr['warnings'],'individual':ir['warnings']},
                     validation={'n_submitted':len(refs),'n_matched':sum(bool(r['code']) for r in matches),'n_valid':len(valid),
                     'status':'PARTIAL' if len(valid)<10 else 'DONE','n_disputed':sum(r['status']=='anotasi_berbeda' for r in matches)})
        reserve = {r['code'] for r in valid}
        rest = [(c, x) for c, x in zip(codes, X) if c not in reserve]
        if valid and len(rest) < 60:
            stats['validation'].update(status='INSUFFICIENT_TRAINING_COHORT', n_pool=len(rest))
        elif valid:
            vb,vr,vid=run_model(out,'validasi',[c for c,x in rest],[x for c,x in rest],specs,(.3,),digest)
            vrows=[]; by_id={r['code']:r for r in scores}
            for r in valid:
                code=r['code']; vrows.append(dict(manual_id=r['manual_id'],code=code,manual=r['label'],
                  wp=int(by_id[code]['s']>=vb['threshold']),ml=predict(vb,lookup[code]['scores'],specs),s=by_id[code]['s']))
            table(out/'validasi-kasus.csv',['manual_id','code','manual','wp','ml','s'],vrows)
            stats['validation'].update(n_pool=len(rest),n_fit=vr['splits'][0]['n_train'],overlap=0,model=vb['model_name'],threshold=vb['threshold'],
                **{k:agreement([r['manual'] for r in vrows],[r[k] for r in vrows]) for k in ['wp','ml']}); stats['runs']['validasi']=vid
            stats['warnings']['validasi']=vr['warnings']
        assert (out/'models'/'active').read_text().strip()==gid
        db.session.remove(); db.engine.dispose()
    dump(out/'summary.json',stats);return stats


def main():
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--source',default=ROOT/'data/raw/dataset_beasiswa.csv',type=Path)
    ap.add_argument('--out',default=ROOT/'instance/research',type=Path); ap.add_argument('--manual',default=ROOT/'instance/manual-reference.json',type=Path)
    a=ap.parse_args(); private=(ROOT/'instance').resolve()
    if not a.out.resolve().is_relative_to(private) or a.out.resolve()==private: ap.error('Lokasi keluaran harus subfolder baru di instance/.')
    if not a.manual.is_file(): ap.error('Berkas transkripsi manual lokal tidak tersedia. Jangan membuat penilaian baru.')
    stats=build(a.source,a.out,a.manual); print(f"Respons: {stats['n_raw']}; valid: {stats['n_valid']}; hasil: {a.out.resolve()}")

if __name__=='__main__': main()
