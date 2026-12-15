"""Session verification, anti-CSRF and server-side access policy."""
from collections import deque
from functools import wraps
from math import ceil
from threading import Lock
from time import monotonic
from ipaddress import ip_address
import re
import hashlib
import hmac
import secrets
from flask import abort, current_app, g, has_request_context, redirect, request, session, url_for


MAX_PASSWORD = 128
STRONG_MIN = 12
USERNAME_PATTERN = r'[A-Za-z0-9_.\-]{1,64}'


def local_account_mode():
    """Only a trusted loopback launcher may opt in; headers cannot enable it."""
    if current_app.config.get('LOCAL_ACCOUNT_MODE') is not True or not has_request_context():
        return False
    if any(k.lower() in {'forwarded', 'via', 'x-real-ip', 'x-forwarded'}
               or k.lower().startswith('x-forwarded-') for k in request.headers.keys()):
        return False
    try:
        peer = ip_address(request.remote_addr or '')
        # Validate the whole authority, including brackets/port, not a prefix.
        host = re.fullmatch(r'(localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?',
                            request.host, re.IGNORECASE)
        return peer.is_loopback and host is not None
    except ValueError:
        return False


def desktop_only_key(uid: int) -> str:
    return f'desktop-only:{uid}'


def account_allowed_here(user) -> bool:
    """Only explicitly marked accounts require a trusted desktop request."""
    from .store import _Seed, db
    if db.session.get(_Seed, f'desktop-disabled:{user.id}') is not None:
        return False
    return local_account_mode() or db.session.get(_Seed, desktop_only_key(user.id)) is None


def applicant_review_enabled():
    config = current_app.config
    return (config.get('APPLICANT_REVIEW') is True and not config.get('RESEARCH_DESKTOP')
            and config.get('RESEARCH_SUMMARY') is None)


def password_min():
    return 1 if local_account_mode() else STRONG_MIN


def account_username(value):
    if not re.fullmatch(USERNAME_PATTERN, value):
        raise ValueError('Gunakan nama pengguna 1–64 karakter: huruf Latin, angka, titik, garis bawah, atau tanda hubung.')
    return value


def account_hash(value, confirmation):
    from werkzeug.security import generate_password_hash
    minimum = password_min()
    if not value.strip() or not minimum <= len(value) <= MAX_PASSWORD:
        raise ValueError(f'Kata sandi harus berisi {minimum}–{MAX_PASSWORD} karakter dan bukan hanya spasi.')
    if value != confirmation:
        raise ValueError('Konfirmasi kata sandi tidak cocok.')
    return generate_password_hash(value)


def csrf_token():
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_urlsafe(32)
    return session['_csrf']


# Publicly specified desktop initial values, never accepted on a public login.
DESKTOP_INITIAL = frozenset({'admin', 'user'})


def bind_login(user, *, desktop_credential=False):
    session.clear()
    session.permanent = True
    session['uid'] = user.id
    session['desktop_credential'] = desktop_credential
    session['auth'] = _auth_stamp(user)


def _session_generations(uid):
    from .store import _Seed
    return _Seed.key.startswith(f'web-auth:{uid}:')


def retire_sessions(user, *, deleted=False):
    """Jangan hidupkan sesi lama jika nama atau peran dikembalikan."""
    from .store import _Seed, db
    db.session.execute(db.delete(_Seed).where(_session_generations(user.id)))
    if not deleted:
        db.session.add(_Seed(key=f'web-auth:{user.id}:{secrets.token_hex(16)}'))


def _auth_stamp(user):
    # Never put the database password hash in the signed (readable) cookie.
    from .store import _Seed, db
    marker = db.session.scalar(db.select(_Seed.key).where(_session_generations(user.id))) or ''
    key = current_app.secret_key
    if not key:
        raise RuntimeError('Kunci sesi belum dikonfigurasi.')
    return hmac.new(key.encode() if isinstance(key, str) else key,
                    f'auth-v2:{user.id}:{user.username}:{user.role}:{user.password_hash}:{marker}'.encode(), hashlib.sha256).hexdigest()


def valid_account_session(user) -> bool:
    return ((not session.get('desktop_credential') or local_account_mode())
            and account_allowed_here(user) and hmac.compare_digest(_auth_stamp(user), session.get('auth', '')))


class LocalLoginBudget:
    """One desktop process, no names, cookies, passwords or persistent lockouts."""
    def __init__(self):
        self.lock = Lock()
        self.attempts = deque()

    def reserve(self):
        with self.lock:
            now = monotonic()
            while self.attempts and self.attempts[0][0] <= now - 30:
                self.attempts.popleft()
            if len(self.attempts) >= 5:
                return None, max(1, ceil(self.attempts[0][0] + 30 - now))
            ticket = (now, object())
            self.attempts.append(ticket)
            return ticket, 0

    def succeeded(self, ticket):
        with self.lock:
            if ticket in self.attempts:
                self.attempts.remove(ticket)


def secure(app):
    from .store import User, db
    app.config.setdefault('LOCAL_ACCOUNT_MODE', False)
    app.extensions['local_login_budget'] = LocalLoginBudget()
    app.jinja_env.globals.update(csrf_token=csrf_token, password_min=password_min,
                                 max_password=MAX_PASSWORD, username_pattern=USERNAME_PATTERN,
                                 applicant_review_enabled=applicant_review_enabled)

    @app.before_request
    def check_request():
        if request.endpoint == 'static':
            return
        uid = session.get('uid')
        g.user = db.session.get(User, uid) if type(uid) is int else None
        if uid is not None and (g.user is None or not valid_account_session(g.user)):
            session.clear()
            g.user = None
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            expected = session.get('_csrf', '')
            supplied = request.form.get('csrf_token', '')
            if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
                abort(400, description='Sesi formulir tidak valid. Muat ulang halaman.')

    @app.after_request
    def protect(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Frame-Options'] = 'DENY'
        if request.endpoint != 'static':
            response.headers['Cache-Control'] = 'no-store'
        return response


def roles(*allowed):
    def decorate(view):
        @wraps(view)
        def check(*args, **kwargs):
            if g.user is None:
                return redirect(url_for('web.login'))
            if g.user.role not in allowed:
                abort(403, description='Peran Anda tidak memiliki akses ke tindakan ini.')
            return view(*args, **kwargs)
        return check
    return decorate
