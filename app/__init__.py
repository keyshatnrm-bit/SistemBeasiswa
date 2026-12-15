"""Application factory. Initialization and data imports are always explicit."""
import os
import secrets
from datetime import timedelta
from pathlib import Path
from flask import Flask, abort, render_template, request
from werkzeug.exceptions import HTTPException


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SQLALCHEMY_DATABASE_URI=os.environ.get('DATABASE_URL') or 'sqlite:///beasiswa.sqlite3',
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        LOCAL_ACCOUNT_MODE=False, INDIVIDUAL_ENABLED=False, INDIVIDUAL_DIR=None,
        RESEARCH_DESKTOP=False,
        SECRET_KEY=os.environ.get('SECRET_KEY') or secrets.token_hex(32),
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,
        MODEL_DIR=os.path.join(app.instance_path, 'models'),
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1',
        PERMANENT_SESSION_LIFETIME=timedelta(hours=2),
    )
    app.config.update(test_config or {})
    from .store import db
    from .security import secure
    from .views import bp as web
    from .manage import bp as manage
    from .intake import bp as intake
    from .commands import register
    db.init_app(app)
    if app.config.get('SCHEMA_RELATIONAL'):
        from . import relational  # register the v2 relations before any request
    secure(app)
    if app.config.get('RESEARCH_DESKTOP'):
        @app.before_request
        def protect_research_inputs():
            args = request.view_args or {}
            editing = (request.blueprint == 'manage' and args.get('key') in
                       {'criteria', 'scales', 'students', 'assessments'} and args.get('action') != 'list')
            if editing or (request.method == 'POST' and request.endpoint in ('web.wp', 'intake.import_file')):
                abort(403, description='Data penelitian tidak diubah. Untuk latihan perubahan gunakan npm run demo.')

    from .accounts import bp as accounts
    from .individual import bp as individual, individual_available
    app.jinja_env.globals['individual_available'] = individual_available
    for bp in (web, manage, intake, accounts, individual):
        app.register_blueprint(bp)
    register(app)
    app.config['ACCOUNT_ROUTES'] = True

    @app.errorhandler(HTTPException)
    def http_error(err):
        return render_template('error.html', message=err.description, status=err.code), err.code
    return app


def create_uas_app(directory):
    """Latihan lokal dengan database dan model tersendiri; bukan launcher snapshot."""
    return _create_draft(directory, 'uas-draft')


def create_option_b_app(directory):
    """Profil usulan enam kriteria, terpisah dari semua profil historis."""
    return _create_draft(directory, 'option-b-draft')


def _create_draft(directory, name):
    root = Path(directory).expanduser().resolve(strict=True)
    if not root.is_dir() or root.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError('Gunakan direktori latihan lokal yang sudah dibuat di luar repository.')
    from sqlalchemy.engine import URL
    database = root / f'{name}.sqlite3'
    models = root / f'{name}-models'
    if database.resolve() != database or models.resolve() != models or (database.exists() and database.stat().st_nlink != 1):
        raise ValueError('Database dan folder model latihan tidak boleh berupa link.')
    return create_app({'SQLALCHEMY_DATABASE_URI': URL.create('sqlite', database=str(database)),
                       'MODEL_DIR': str(models), 'SCHEMA_RELATIONAL': True, 'APPLICANT_REVIEW': True,
                       'OPTION_B_DRAFT': name == 'option-b-draft'})
