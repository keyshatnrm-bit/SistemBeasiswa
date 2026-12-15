"""Railway WSGI entry point; no desktop launcher or research data."""
import os
from pathlib import Path

from app import create_app

DATA = Path(os.environ.get('RAILWAY_DATA_DIR', '/data')).resolve()
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'ruang-beasiswa.sqlite3'
MODELS = DATA / 'models'

app = create_app({
    'SQLALCHEMY_DATABASE_URI': f'sqlite:///{DB}',
    'SQLALCHEMY_ENGINE_OPTIONS': {'connect_args': {'check_same_thread': False, 'timeout': 30}},
    'MODEL_DIR': str(MODELS),
    'SCHEMA_RELATIONAL': True,
    'APPLICANT_REVIEW': True,
    'LOCAL_ACCOUNT_MODE': False,
    'INDIVIDUAL_ENABLED': False,
    'RESEARCH_DESKTOP': False,
    'OPTION_B_DRAFT': True,
    'TESTING': False,
    'DEBUG': False,
    'SESSION_COOKIE_SECURE': True,
    'SECRET_KEY': os.environ['SECRET_KEY'],
})

@app.get('/healthz')
def healthz():
    from sqlalchemy import text
    from app.store import db
    db.session.execute(text('SELECT 1'))
    return {'status': 'ok'}

from scripts.railway_start import initialize
initialize(app, DATA)
