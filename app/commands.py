"""Local operator commands. No respondent-level files are generated in Git."""
import csv
import hashlib
import json
from pathlib import Path
import click
from .accounts import account_write, add_account
from ml.engine import train, rank, predict, agreement
from .intake import ranking_matrix
from .modelio import publish, active_bundle, compatible_bundle
from .store import OPTION_B_SEED, _Seed, db, spec, seed_parameters


def _key(code):
    return hashlib.sha256(str(code).encode()).hexdigest()


def _individual_specs(columns, settings):
    from ml.research import CODES
    if [s['code'] for s in columns] != CODES:
        raise ValueError('Profil NIM memerlukan tepat C1–C5 sesuai urutan.')
    return [dict(s, weight=w) for s, w in zip(columns, settings['weights'])]


def register(app):
    @app.cli.command('init-db')
    @click.option('--uas-draft', is_flag=True, help='Bobot laporan; hanya database SQLite latihan baru.')
    @click.option('--option-b', is_flag=True, help='Enam kriteria; hanya dengan factory create_option_b_app.')
    def init_db(uas_draft, option_b):
        """Create missing tables and seed only reference parameters; never drop tables."""
        from flask import current_app
        from sqlalchemy import inspect
        from .intake import REVIEW
        from .security import applicant_review_enabled
        from .store import relational
        review = applicant_review_enabled()
        draft_b = current_app.config.get('OPTION_B_DRAFT') is True
        if (option_b and not (draft_b and review)) or (draft_b and uas_draft):
            raise click.ClickException('Gunakan factory dan opsi inisialisasi yang sesuai dengan profil.')
        if review and not (uas_draft or option_b) and (
            db.engine.dialect.name != 'sqlite' or not inspect(db.engine).has_table(_Seed.__tablename__)
            or db.session.get(_Seed, OPTION_B_SEED if draft_b else 'parameter-uas-draft-v1') is None
        ):
            option = '--option-b' if draft_b else '--uas-draft'
            raise click.ClickException(f'Inisialisasi basis latihan baru dengan init-db {option}.')
        if (uas_draft or option_b) and (db.engine.dialect.name != 'sqlite' or current_app.config.get('RESEARCH_DESKTOP') or
                                        inspect(db.engine).get_table_names()):
            raise click.ClickException('Gunakan database SQLite latihan baru, bukan database yang sudah ada.')
        if relational():
            from .relational import initialize
            initialize(uas=uas_draft, option_b=option_b)
        else:
            if 'perhitungan_wp' in inspect(db.engine).get_table_names():
                raise click.ClickException('Target v2: gunakan factory app.relational_site.')
            db.create_all(); seed_parameters(uas=uas_draft); db.session.commit()
        if review:
            REVIEW.create(db.engine, checkfirst=True)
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
    @click.option('--seed', type=click.IntRange(0,2**32-1), help='Default kelompok: 88. Individual mengikuti NIM.')
    @click.option('--individual', is_flag=True, help='Eksperimen nonpublik; default profil kompatibilitas 0088.')
    @click.option('--nim', help='Empat digit terakhir NIM; memerlukan --individual.')
    @click.option('--reserve-ids', type=click.Path(exists=True, dir_okay=False,path_type=Path), help='Daftar ID validasi tanpa header, satu per baris. Tidak ikut eksperimen.')
    def train_command(seed, individual, nim, reserve_ids):
        from flask import current_app
        from ml.individual import profile
        try:
            if current_app.config.get('OPTION_B_DRAFT') or (current_app.config.get('SCHEMA_RELATIONAL')
                                                            and db.session.get(_Seed, OPTION_B_SEED)):
                raise ValueError('Opsi B belum disahkan: pelatihan penelitian dinonaktifkan. Gunakan fixture teknis untuk pengujian.')
            if nim is not None and not individual:
                raise ValueError('--nim memerlukan --individual.')
            settings = profile('0088' if nim is None else nim) if individual else None
            if settings is not None and seed is not None and seed != settings['seed']:
                raise ValueError('Seed individual harus sesuai profil NIM.')
            specs=spec(); codes,X=ranking_matrix(specs)
            excluded=set() if reserve_ids is None else set(reserve_ids.read_text(encoding='utf-8-sig').splitlines())
            excluded={key.strip() for key in excluded if key.strip()}
            if reserve_ids is not None and not excluded: raise ValueError('Daftar ID validasi kosong.')
            if not excluded.issubset(set(codes)): raise ValueError('Ada ID validasi yang belum cocok dengan data.')
            pairs=[(c,x) for c,x in zip(codes,X) if c not in excluded]
            if len(pairs) < 60:
                raise ValueError('Butuh minimal 60 alternatif valid setelah reservasi; tidak ada model yang dilatih.')
            splits = (0.3, 0.2)
            if settings is not None:
                specs = _individual_specs(specs, settings)
                seed = settings['seed']
                splits = (0.3,) if settings['split'] == '70:30' else (0.2,)
            bundle, report = train([p[0] for p in pairs], [p[1] for p in pairs], specs,
                                   seed=88 if seed is None else seed, splits=splits)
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
            specs=spec(); codes,X=ranking_matrix(specs); by_code=dict(zip(codes,X)); ids=[]; manual=[]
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
    @click.option('--nim', default='0088', show_default=True, help='Empat digit terakhir NIM.')
    def individual_wp(ids, nim):
        """Verification tool only; use exactly three verified alternatives, never write to group tables."""
        from ml.individual import profile
        from flask import current_app
        try:
            if current_app.config.get('OPTION_B_DRAFT'):
                raise ValueError('Eksperimen individual Opsi B menunggu konfirmasi dosen; gunakan profil lima kriteria lama.')
            specs = _individual_specs(spec(), profile(nim))
            codes,X=ranking_matrix(specs); by_code=dict(zip(codes,X))
            if len(set(ids))!=3 or not set(ids).issubset(by_code): raise ValueError('Pilih tiga ID nyata yang berbeda dan valid.')
            rows=rank(list(ids),[by_code[i] for i in ids],specs)
        except ValueError as err: raise click.ClickException(str(err)) from err
        for row in rows: click.echo(f"{row['code']}  S={row['s']:.9g}  V={row['v']:.9g}  peringkat={row['rank']}")
