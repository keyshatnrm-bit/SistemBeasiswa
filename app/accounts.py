"""Akun petugas. Semua penulis akun memakai kunci transaksi yang sama."""
from contextlib import contextmanager
import sqlite3

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.security import check_password_hash

from .security import (MAX_PASSWORD, account_hash, account_username, desktop_only_key,
                       local_account_mode, retire_sessions, roles, valid_account_session)
from .store import ROLES, User, _Seed, db

bp = Blueprint('accounts', __name__)


@contextmanager
def account_write():
    # Akhiri snapshot pembacaan hook sesi. INSERT/upsert pertama mengambil kunci
    # tulis SQLite atau kunci baris InnoDB, bahkan sebelum ada pengguna pertama.
    db.session.rollback()
    row = _Seed.__table__
    value = {'key': 'account-write-lock-v1'}
    dialect = db.engine.dialect.name
    if dialect == 'sqlite':
        from sqlalchemy.dialects.sqlite import insert
        stmt = insert(row).values(**value).on_conflict_do_nothing(index_elements=[row.c.key])
    elif dialect in ('mysql', 'mariadb'):
        from sqlalchemy.dialects.mysql import insert
        stmt = insert(row).values(**value).on_duplicate_key_update(key=row.c.key)
    else:
        raise ValueError('Transaksi akun belum didukung untuk basis data ini.')
    try:
        db.session.execute(stmt)
        yield
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ValueError('Nama pengguna sudah terpakai atau akun masih dirujuk.') from None
    except OperationalError:
        db.session.rollback()
        raise ValueError('Transaksi akun belum dapat disimpan. Silakan coba lagi.') from None
    except Exception:
        db.session.rollback()
        raise


def has_admin():
    return db.session.scalar(db.select(User.id).where(User.role == 'admin').limit(1)) is not None


def add_account(username, role, password, confirmation):
    if role not in ROLES:
        raise ValueError('Peran tidak valid.')
    user = User(username=account_username(username), role=role,
                password_hash=account_hash(password, confirmation))
    db.session.add(user)


@bp.route('/setup', methods=['GET', 'POST'])
def setup():
    if not local_account_mode():
        abort(403, description='Setup hanya tersedia dari peluncur lokal.')
    def require_empty():
        if has_admin():
            abort(403, description='Admin sudah tersedia. Silakan masuk.')
    if request.method != 'POST':
        require_empty()
        return render_template('accounts/setup.html')
    try:
        with account_write():
            require_empty()
            f = request.form
            add_account(f.get('username', ''), 'admin', f.get('password', ''), f.get('confirm_password'))
    except ValueError as exc:
        return render_template('accounts/setup.html', error=str(exc)), 400
    session.clear()
    flash('Admin pertama berhasil dibuat. Silakan masuk.', 'success')
    return redirect(url_for('web.login'))


def _actor(admin=False):
    # Lakukan ulang pemeriksaan sesi SETELAH memperoleh kunci. Permintaan lain
    # mungkin baru saja menghapus, menurunkan peran, atau mereset sandi petugas.
    user = db.session.get(User, session.get('uid'))
    if user is None or not valid_account_session(user):
        session.clear()
        g.user = None
        abort(403, description='Sesi telah berubah. Silakan masuk kembali.')
    if admin and user.role != 'admin':
        abort(403, description='Hanya admin yang dapat mengelola akun.')
    return user


def _target(uid):
    if uid > 2**63 - 1:
        abort(404, description='Akun tidak ditemukan.')
    return db.get_or_404(User, uid, description='Akun tidak ditemukan.')


def _admin_form(action, target=None, error=None):
    return render_template('accounts/admin_form.html', action=action, target=target,
                           roles=ROLES, error=error), (400 if error else 200)


def _change_user(actor, target, action, f):
    is_self = actor.id == target.id
    role = f.get('role', '') if action == 'edit' else target.role
    if role not in ROLES:
        raise ValueError('Peran tidak valid.')
    if target.role == 'admin' and (action == 'delete' or role != 'admin'):
        if not db.session.scalar(db.select(User.id).where(User.role == 'admin', User.id != target.id).limit(1)):
            raise ValueError('Admin terakhir tidak dapat dihapus atau diturunkan perannya.')
    if is_self and (action == 'delete' or role != actor.role):
        raise ValueError('Anda tidak dapat menghapus akun atau mengubah peran sendiri.')
    if action == 'delete':
        # Cegah ID basis data yang didaur ulang mewarisi identitas eksperimen lama.
        from .individual import StorageError, purge_account_archive
        uid = target.id
        retire_sessions(target, deleted=True)
        db.session.execute(db.delete(_Seed).where(_Seed.key.in_((desktop_only_key(uid), f'desktop-disabled:{uid}'))))
        db.session.delete(target)
        db.session.flush()  # Check database constraints before removing private runs.
        try:
            purge_account_archive(uid)
        except (StorageError, OSError, sqlite3.Error) as exc:
            raise ValueError('Arsip individual tidak dapat dibersihkan; akun belum dihapus.') from exc
        db.session.execute(db.delete(_Seed).where(_Seed.key.startswith(f'individual-owner:{uid}:')))
        return
    password = f.get('password', '')
    if action == 'reset' or password or f.get('confirm_password'):
        if is_self:
            raise ValueError('Gunakan Pengaturan akun untuk mengubah kata sandi sendiri.')
        target.password_hash = account_hash(password, f.get('confirm_password'))
    if action == 'edit':
        username = account_username(f.get('username', ''))
        if (username, role) != (target.username, target.role):
            retire_sessions(target)
        target.username, target.role = username, role


def manage_user(action, item_id=None):
    """Dipanggil oleh endpoint manage.users* (GET/POST dilindungi roles)."""
    if action == 'list':
        users = db.session.execute(db.select(User.id, User.username, User.role).order_by(User.username))
        return render_template('accounts/list.html', users=users.all())
    if request.method != 'POST':
        return _admin_form(action, _target(item_id) if item_id is not None else None)
    try:
        with account_write():
            actor = _actor(admin=True)
            f = request.form
            if action == 'new':
                add_account(f.get('username', ''), f.get('role'), f.get('password', ''), f.get('confirm_password'))
            else:
                _change_user(actor, _target(item_id), action, f)
    except ValueError as exc:
        return _admin_form(action, _target(item_id) if item_id is not None else None, str(exc))
    flash({'new': 'Akun berhasil ditambahkan.', 'edit': 'Perubahan akun disimpan.',
           'delete': 'Akun dihapus.', 'reset': 'Kata sandi pengguna sudah diganti.'}[action], 'success')
    return redirect(url_for('manage.users'))


@bp.route('/akun', methods=['GET', 'POST'])
@roles(*ROLES)
def profile():
    if request.method != 'POST':
        return render_template('accounts/profile.html')
    try:
        with account_write():
            actor = _actor()
            f = request.form
            if 'role' in f:
                raise ValueError('Peran sendiri tidak dapat diubah.')
            old = f.get('current_password', '')
            if not 0 < len(old) <= MAX_PASSWORD or not check_password_hash(actor.password_hash, old):
                raise ValueError('Kata sandi saat ini tidak cocok.')
            actor.password_hash = account_hash(f.get('password', ''), f.get('confirm_password'))
    except ValueError as exc:
        return render_template('accounts/profile.html', error=str(exc)), 400
    session.clear()
    flash('Kata sandi berhasil diubah. Silakan masuk kembali.', 'success')
    return redirect(url_for('web.login'))
