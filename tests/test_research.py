"""Only synthetic survey responses. No repository dataset used by tests."""
import csv
from pathlib import Path
import pytest


def test_research_cohort_consent_and_matching(tmp_path):
    from ml import research
    from app import create_app
    from app.store import db, seed_parameters, spec
    app = create_app({'SQLALCHEMY_DATABASE_URI':'sqlite:///:memory:'})
    path = tmp_path/'source.csv'
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.writer(f); w.writerow(['Timestamp','Persetujuan penggunaan data untuk penelitian','IPK terakhir','Penghasilan orang tua per bulan','Jumlah tanggungan keluarga','Prestasi yang pernah diperoleh','Tingkat keaktifan organisasi','Kolom 1'])
        args=['3.8','0','2','Tidak ada','Anggota aktif']; invalid=[*args[:2],'0',*args[3:]]
        for t,c,vals in [('a','Ya, saya setuju',args),('b','Tidak setuju',args),('c','Ya, saya setuju',invalid),('d','Ya, saya setuju',args)]: w.writerow([t,c,*vals,'ya'])
    with app.app_context():
        db.create_all(); seed_parameters(); parsed=research.parse_survey(path,spec())
    assert len(parsed['records'])==2 and len(parsed['excluded'])==2
    ref=[{'id':'M001','values':args,'label':1},{'id':'M002','values':invalid,'label':0}]
    matches=research.reconcile(parsed,ref)
    assert [r['status'] for r in matches]==['ambigu','tidak_valid']
    assert all('label_narasumber' not in r for r in parsed['records'])


def test_research_refuses_overwrite(tmp_path):
    from ml import research
    out=tmp_path/'existing'; out.mkdir(); marker=out/'important'; marker.write_text('keep')
    with pytest.raises(FileExistsError): research.build(Path('unused'),out,None)
    assert marker.read_text()=='keep'
