"""Local operator commands. No respondent-level files are generated in Git."""
import csv
import hashlib
import json
from pathlib import Path
import click
from .accounts import account_write, add_account
from ml.engine import train, rank, predict, agreement
from .modelio import publish, active_bundle, compatible_bundle
from .store import db, spec, matrix, seed_parameters


def _key(code):
    return hashlib.sha256(str(code).encode()).hexdigest()


def _individual_specs(columns):
    weights = {'C1': 1, 'C2': 1, 'C3': 9, 'C4': 9, 'C5': 4}
    if {s['code'] for s in columns} != weights.keys():
        raise ValueError('Profil 0088 memerlukan lima kriteria awal; periksa versi parameter.')
    return [dict(s, weight=weights[s['code']]) for s in columns]


def register(app):
    @app.cli.command('init-db')
    def init_db():
        """Create missing tables and seed only reference parameters; never drop tables."""
        from .store import relational
        if relational():
            from .relational import initialize
            initialize()
        else:
            from sqlalchemy import inspect
            if 'perhitungan_wp' in inspect(db.engine).get_table_names():
                raise click.ClickException('Target v2: gunakan factory app.relational_site.')
            db.create_all(); seed_parameters(); db.session.commit()
        click.echo('Skema dan parameter awal siap. Tidak ada responden atau akun bawaan.')

    @app.cli.command('create-admin')
    @click.option('--username', prompt='Nama pengguna')
    def create_admin(username):
        """Buat admin dengan prompt rahasia. CLI selalu memakai kebijakan nonlokal."""
        password = click.prompt('Kata sandi baru', hide_input=True, confirmation_prompt='Konfirmasi kata sandi')
        try:
            with account_write():
                add_account(username, 'admin', password, password)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from None
        click.echo('Akun admin dibuat.')

    @app.cli.command('train')
    @click.option('--seed', type=click.IntRange(0,2**32-1), default=88, show_default=True)
    @click.option('--individual', is_flag=True, help='0088: split 70:30, tidak mengaktifkan model publik.')
    @click.option('--reserve-ids', type=click.Path(exists=True, dir_okay=False,path_type=Path), help='Daftar ID validasi tanpa header, satu per baris. Tidak ikut eksperimen.')
    def train_command(seed,individual,reserve_ids):
        try:
            codes,X=matrix(); specs=spec()
            if len(codes)<60: raise ValueError('Butuh minimal 60 alternatif valid; tidak ada model yang dilatih.')
            excluded=set() if reserve_ids is None else set(reserve_ids.read_text(encoding='utf-8-sig').splitlines())
            excluded={key.strip() for key in excluded if key.strip()}
            if reserve_ids is not None and not excluded: raise ValueError('Daftar ID validasi kosong.')
            if not excluded.issubset(set(codes)): raise ValueError('Ada ID validasi yang belum cocok dengan data.')
            pairs=[(c,x) for c,x in zip(codes,X) if c not in excluded]
            if individual:
                if seed != 88: raise ValueError('Eksperimen individual 0088 menggunakan seed 88.')
                specs = _individual_specs(specs)
            bundle, report = train([p[0] for p in pairs], [p[1] for p in pairs], specs,
                                   seed=seed, splits=(0.3,) if individual else (0.3, 0.2))
            bundle['cohort_code_hashes']=[_key(p[0]) for p in pairs]
            scope = 'individual' if individual else ('validasi' if excluded else 'kelompok')
            report=dict(report, reserved_count=len(excluded), scope=scope)
            run=publish(bundle,report,scope,activate=(scope=='kelompok'))
        except (ValueError, OSError) as err: raise click.ClickException(str(err)) from err
        click.echo(f'Artefak lokal: {run}; ringkasan evaluasi: metrics.json.')

    @app.cli.command('validasi')
    @click.argument('manual_csv',type=click.Path(exists=True,dir_okay=False,path_type=Path))
    @click.option('--run-id', help='ID run validasi terpisah. Tanpa opsi ini, bandingkan dengan model publik dan laporkan irisannya.')
    def validate_manual(manual_csv, run_id):
        """Compare reconciled independent labels against WP and ML; return aggregates only."""
        try:
            bundle=compatible_bundle(run_id,'validasi') if run_id is not None else active_bundle()
            if bundle is None: raise ValueError('Model tidak tersedia, salah lingkup, atau sudah usang.')
            codes,X=matrix(); specs=spec(); by_code=dict(zip(codes,X)); ids=[]; manual=[]
            with manual_csv.open(encoding='utf-8-sig',newline='') as source:
                table=csv.DictReader(source)
                if table.fieldnames!=['id_alternatif','label_narasumber']:
                    raise ValueError('Header harus id_alternatif,label_narasumber. Jangan sertakan atribut pribadi.')
                for n,row in enumerate(table,2):
                    code=(row.get('id_alternatif') or '').strip(); label=row.get('label_narasumber')
                    if None in row or code not in by_code or code in ids or label not in ('0','1'):
                        raise ValueError(f'Baris {n}: ID tidak cocok/ganda atau label tidak valid.')
                    ids.append(code); manual.append(int(label))
            if len(ids)<10: raise ValueError('Diperlukan minimal 10 penilaian valid yang sudah dicocokkan.')
            known = bundle.get('cohort_code_hashes')
            cohort = set(known or ())
            overlap = None if known is None else sum(_key(i) in cohort for i in ids)
            if run_id is not None and (not cohort or overlap != 0):
                raise ValueError('Validasi independen ditolak: irisan tidak nol atau manifest kohor tidak tersedia.')
            feats=[by_code[i] for i in ids]; wp={r['code']:r['label'] for r in rank(ids,feats,specs,threshold=bundle['threshold'])}
            pred=[int(predict(bundle,x,specs)) for x in feats]
            result={'n':len(ids),'run_id':bundle['run_id'],'scope':bundle['cohort'],'overlap_with_experiment':overlap,'narasumber_vs_wp':agreement(manual,[wp[i] for i in ids]),'narasumber_vs_ml':agreement(manual,pred),'beda_wp_dan_ml':sum(wp[i]!=y for i,y in zip(ids,pred))}
        except (ValueError,OSError) as err: raise click.ClickException(str(err)) from err
        click.echo(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))

    @app.cli.command('wp-individual')
    @click.argument('ids', nargs=3)
    def individual_wp(ids):
        """Verification tool only; use exactly three verified alternatives, never write to group tables."""
        try:
            specs = _individual_specs(spec())
            codes,X=matrix(specs); by_code=dict(zip(codes,X))
            if len(set(ids))!=3 or not set(ids).issubset(by_code): raise ValueError('Pilih tiga ID nyata yang berbeda dan valid.')
            rows=rank(list(ids),[by_code[i] for i in ids],specs)
        except ValueError as err: raise click.ClickException(str(err)) from err
        for row in rows: click.echo(f"{row['code']}  S={row['s']:.9g}  V={row['v']:.9g}  peringkat={row['rank']}")
