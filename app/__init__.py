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
