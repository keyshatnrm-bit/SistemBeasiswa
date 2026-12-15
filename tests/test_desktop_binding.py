"""Integrasi kontrak launcher tanpa akun, hasil mahasiswa, atau file penelitian asli."""
import hashlib
import json
from pathlib import Path

import pytest


def test_baseline_checkout_lf_matches_crlf_provenance_only():
    from app.research_summary import final_summary_for
    lf = b'{\n"runs":{"kelompok":"g"},"n_valid":110\n}'
    provenance = json.dumps({'baseline_summary_sha256': hashlib.sha256(lf.replace(b'\n', b'\r\n')).hexdigest()}).encode()
    m = {'labels':[0,1], 'n':10, 'confusion_matrix':[[1,2],[2,5]]}
    v = {'runs':{'kelompok':'g','validasi':'v'}, 'n_valid':110, 'validation':{'n_valid':10,'n_submitted':11,'n_matched':11,'n_pool':100,'n_fit':70,'overlap':0,'wp':m,'ml':m}}
    blob = json.dumps(v).encode()
    assert final_summary_for(lf, blob, 'g', provenance) == v
    assert final_summary_for(lf+b' ', blob, 'g', provenance) is None


def test_json_model_pins_with_checkout_eol_do_not_relax_binary(tmp_path):
    from scripts.portabilitas_riset import verified
    orig = b'one\r\ntwo\r\n'; lf = orig.replace(b'\r\n', b'\n'); digest = hashlib.sha256(orig).hexdigest()
    path=tmp_path/'metadata.json'; path.write_bytes(lf)
    assert verified(path,'metrics',{'metrics':digest}) == orig
    with pytest.raises(ValueError): verified(path,'model',{'model':digest})
    path.write_bytes(lf+b' ')
    with pytest.raises(ValueError): verified(path,'metrics',{'metrics':digest})


def test_desktop_research_refuses_mutable_reference_workflows():
    from app import create_app
    app=create_app({'TESTING':True, 'RESEARCH_DESKTOP':True,
                    'SQLALCHEMY_DATABASE_URI':'sqlite:///:memory:'})
    c=app.test_client()
    # Same protection on the edit form and submitted action, including non-UI clients.
    with c.session_transaction() as s: s['_csrf']='fixture'
    for path in ('/manage/criteria/new','/manage/students/1/delete','/manage/scales/1/edit'):
        assert c.get(path).status_code==403
        assert c.post(path,data={'csrf_token':'fixture'}).status_code==403
    assert c.post('/import',data={'csrf_token':'fixture'}).status_code==403
    assert c.post('/wp',data={'csrf_token':'fixture'}).status_code==403


def test_research_templates_do_not_offer_unavailable_actions():
    from types import SimpleNamespace
    from flask import Flask, g, render_template, render_template_string
    from app.intake import _FORM
    site = Flask('app'); site.config.update(RESEARCH_DESKTOP=True)
    site.jinja_env.globals.update(url_for=lambda endpoint, **kw: endpoint, csrf_token=lambda: 'test')
    with site.test_request_context('/'):
        g.user = SimpleNamespace(role='penilai')
        html = render_template('manage_list.html', resource=SimpleNamespace(label='Data', help='', columns=['Kode']),
                               rows=[(1, ['kontrol'])], key='students')
        assert 'RUN_DEMO.bat' in html and 'Tambah data' not in html
        assert 'Tindakan' not in html and 'manage.students_edit' not in html
        assert 'RUN_DEMO.bat' in html and 'kontrol' in html
        html = render_template_string(_FORM, headers=[])
        assert 'type="file"' not in html and 'intake.export_scores' in html
        site.config.update(RESEARCH_DESKTOP=False)
        assert 'type="file"' in render_template_string(_FORM, headers=[])


def test_desktop_never_uses_repository_database(tmp_path, monkeypatch):
    from app import relational_site as s
    monkeypatch.setattr(s, '__file__', str(tmp_path/'project/app/relational_site.py'))
    base=tmp_path/'project/instance/research-v2'; base.mkdir(parents=True)
    original=base/'web.sqlite3'; original.touch(); (base/'migration.json').write_text('{}')
    with pytest.raises(ValueError,match='salinan'):
        s.create_app(working_db=original, local_accounts=True)
    with pytest.raises(ValueError,match='salinan'):
        s.create_app(local_accounts=True)
