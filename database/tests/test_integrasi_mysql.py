"""Uji opt-in pada proses mysqld baru; tidak menerima URL/server yang sudah berjalan."""
import os
import secrets
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import pymysql
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError, IntegrityError


@pytest.fixture(scope="module")
def target():
    binary = os.environ.get("UJI_MYSQLD")
    if not binary:
        pytest.skip("Set UJI_MYSQLD ke biner MySQL lokal untuk uji terisolasi.")
    binary = Path(binary).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="rekonsiliasi-mysql-") as tmp:
        work = Path(tmp).resolve()
        data = work / "data"
        base = [str(binary), "--no-defaults", f"--basedir={binary.parent.parent.as_posix()}",
                f"--datadir={data.as_posix()}", f"--tmpdir={work.as_posix()}",
                f"--log-error={(work / 'server.log').as_posix()}"]
        subprocess.run(base + ["--initialize-insecure"], cwd=work, check=True,
                       timeout=100, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        secret = secrets.token_hex(32)
        init = work / "provision.sql"
        with open(init, "x", opener=lambda p, f: os.open(p, f, 0o600)) as f:
            f.write(f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{secret}';\n")
        server = subprocess.Popen(base + ["--bind-address=127.0.0.1", f"--port={port}",
                                  "--mysqlx=OFF", "--skip-log-bin", f"--init-file={init.as_posix()}"],
                                  cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        engine = conn = None
        verified = False
        try:
            for _ in range(120):
                if server.poll() is not None:
                    pytest.fail("Proses mysqld sementara berhenti saat startup.")
                try:
                    conn = pymysql.connect(host="127.0.0.1", port=port, user="root", password=secret,
                                           connect_timeout=1, autocommit=True)
                    break
                except pymysql.MySQLError:
                    time.sleep(0.25)
            if conn is None:
                pytest.fail("Timeout mysqld sementara.")
            init.unlink()
            with conn.cursor() as cur:
                cur.execute("SELECT @@datadir, @@port")
                found, active_port = cur.fetchone()
                if not Path(found).samefile(data) or active_port != port:
                    pytest.fail("Target bukan datadir uji; tidak ada DDL dijalankan.")
                verified = True
                cur.execute("CREATE DATABASE uji_integrasi CHARACTER SET utf8mb4")
            url = URL.create("mysql+pymysql", username="root", password=secret, host="127.0.0.1",
                             port=port, database="uji_integrasi", query={"charset": "utf8mb4"})
            engine = create_engine(url, hide_parameters=True)
            yield engine
        finally:
            if engine is not None:
                engine.dispose()
            if conn is not None:
                try:
                    if verified:
                        with conn.cursor() as cur:
                            cur.execute("SHUTDOWN")
                except pymysql.MySQLError:
                    pass
                conn.close()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=10)


def test_mysql_relational(target, tmp_path, monkeypatch):
    from app import create_app
    from app.relational import Run, Cell, ScaleRule, initialize
    from app.store import db, spec, signature, add_records, matrix, Criterion
    from ml.engine import rank
    # Fixture telah mencocokkan datadir/port; schema kedua tidak menerima DSN eksternal.
    with target.connect() as conn:
        conn.exec_driver_sql('CREATE DATABASE uji_relasi_v2 CHARACTER SET utf8mb4')
    from app import relational_site
    monkeypatch.setattr(relational_site, '__file__', str(tmp_path/'app'/'relational_site.py'))
    monkeypatch.setenv('RELATIONAL_SNAPSHOT', 'latihan-v2')
    monkeypatch.setenv('RELATIONAL_DATABASE_URL', target.url.set(database='uji_relasi_v2').render_as_string(hide_password=False))
    app = relational_site.create_app()
    assert app.test_cli_runner().invoke(args=['init-db']).exit_code == 0
    assert app.test_client().get('/prediksi').status_code == 200
    with app.app_context():
        initialize(); initialize(); cols=spec()
        names=inspect(db.engine).get_table_names(); assert len(names)==13 and 'wp_run' not in names
        assert ScaleRule.query.count()==26 and matrix(cols)==([],[])
        raw=dict(C1='3.5',C2='100',C3='2',C4='Tidak ada',C5='Anggota aktif')
        add_records([('QA001',raw),('QA002',dict(raw,C4='Tingkat Nasional'))]); ids,x=matrix(cols)
        p={'specs':cols,'rows':rank(ids,x,cols), 'matrix':dict(zip(ids,x)), 'threshold':None, 'model_run':None}
        run=Run.freeze(signature(cols),p); db.session.add(run); db.session.commit(); rid=run.id
        Criterion.query.filter_by(code='C2').one().weight=7; db.session.commit(); db.session.remove()
        persisted=db.session.get(Run,rid)
        assert persisted is not None and persisted.payload==p and Cell.query.count()==10
        assert not any('JSON' in str(c['type']) for n in names for c in inspect(db.engine).get_columns(n))
        db.session.remove(); db.engine.dispose()


def test_proyeksi_arsip_dan_api(target, tmp_path):
    from app import create_app
    from app.store import Assessment, Criterion, Scale, Student, WPRun, add_records, db, matrix, signature, spec
    from ml.engine import rank

    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": target.url,
                      "MODEL_DIR": str(tmp_path / "models")})
    cli = app.test_cli_runner()
    for _ in range(2):
        assert cli.invoke(args=["init-db"]).exit_code == 0
    assert len(inspect(target).get_table_names()) == 8
    with app.app_context():
        assert Criterion.query.count() == 5 and Scale.query.count() == 26
        assert Student.query.count() == Assessment.query.count() == 0
        cols = spec()
        raw = dict(zip([c["code"] for c in cols], ["3.5", "100", "2", "Tidak ada", "Anggota aktif"]))
        add_records([("QA001", raw), ("QA002", raw)])
        codes, scores = matrix(cols)
        rows = rank(codes, scores, cols)
        payload = {"rows": rows, "specs": cols, "threshold": None, "model_run": None}
        run = WPRun(signature=signature(cols), payload=payload)
        db.session.add_all([run, WPRun(signature="x" * 64, payload={"lama": True})])
        db.session.commit()
        rid = run.id
        db.session.remove()
        assert matrix(cols) == (codes, scores)
    ddl = Path(__file__).resolve().parents[1] / "integrasi_v1.sql"
    assert ddl.is_file(), "DDL proyeksi belum tersedia"
    from database.integrasi_mysql import periksa, pasang, TargetTidakSesuai
    with target.connect() as conn:
        with pytest.raises(TargetTidakSesuai):
            pasang(conn, "bukan_target")
        assert periksa(conn, "uji_integrasi") == ()
        pasang(conn, "uji_integrasi")
        assert len(periksa(conn, "uji_integrasi")) == 5
        with pytest.raises(TargetTidakSesuai):
            pasang(conn, "uji_integrasi")
    assert len(inspect(target).get_table_names()) == 8
    assert len(inspect(target).get_view_names()) == 5
    with target.connect() as c:
        assert c.scalar(text("SELECT COUNT(*) FROM information_schema.views WHERE table_schema=DATABASE() "
                             "AND is_updatable='NO' AND security_type='INVOKER'")) == 5
        assert sum(len(inspect(c).get_foreign_keys(t)) for t in inspect(c).get_table_names()) == 3
        with pytest.raises(IntegrityError):
            c.execute(text("INSERT INTO assessment(student_id,criterion_id,raw_value) "
                           "SELECT student_id,criterion_id,raw_value FROM assessment LIMIT 1"))
        c.rollback()
        with pytest.raises(IntegrityError):
            c.execute(text("INSERT INTO assessment(student_id,criterion_id,raw_value) "
                           "VALUES (-1,-1,'uji')"))
        c.rollback()
        with pytest.raises(DBAPIError):
            c.execute(text("DELETE FROM v1_wp_hasil WHERE run_id=:r"), {"r": rid})
        c.rollback()
        def get(sql):
            return c.execute(text(sql), {"r": rid}).all()
        assert get("SELECT COUNT(*) FROM v1_wp_bobot") == [(5,)]
        assert get("SELECT COUNT(*) FROM v1_wp_aturan") == [(26,)]
        assert get("SELECT COUNT(*) FROM v1_skala_kategori") == [(11,)]
        assert get("SELECT COUNT(*) FROM v1_skala_rentang") == [(15,)]
        assert get("SELECT kode, nilai_s, nilai_v, peringkat, label_wp FROM v1_wp_hasil "
                   "WHERE run_id=:r ORDER BY hasil_ke") == [tuple(row[k] for k in
                    ("code", "s", "v", "rank", "label")) for row in rows]
        assert get("SELECT COUNT(*) FROM v1_wp_aturan a JOIN v1_wp_bobot b "
                   "USING (run_id, kriteria_ke) WHERE b.kode='C4'") == [(6,)]
        assert get("SELECT COUNT(*) FROM v1_skala_rentang WHERE batas_atas IS NULL") == [(2,)]
        assert get("SELECT COUNT(*) FROM v1_skala_rentang WHERE bulat=1") == [(5,)]
    with app.app_context():
        c1 = Criterion.query.filter_by(code="C1").one()
        c1.weight = 9
        db.session.commit()
        db.session.remove()
        assert db.session.get(WPRun, rid).payload == payload and matrix()[0] == codes
        assert db.session.execute(text("SELECT bobot FROM v1_wp_bobot WHERE run_id=:r AND kode='C1'"),
                                  {"r": rid}).scalar_one() == 4
