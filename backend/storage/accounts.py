"""Local accounts: memory-hard password hashing, per-user data keys and a registration cap.

Each account owns a random 32-byte data key. The key is stored only in wrapped form: once under a
key derived from the password and once under a key derived from the recovery code. Whoever can read
the database still cannot unwrap it without one of those secrets, so per-user API keys sealed with
the data key stay unreadable to other accounts and to administrators.
"""
import base64
import hashlib
import hmac
import io
import math
import os
import re
import secrets
import sqlite3
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from project_paths import PROJECT_ROOT
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KDF = (2**15, 8, 3)
DEFAULT_ADMIN = 'admin'
DEFAULT_PASSWORD = 'Admin20041205'
DEFAULT_LIMIT = 10
HARD_LIMIT = 50
MAX_FAILURES = 5
LOCK_MINUTES = 15
RECOVERY_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
USERNAME = re.compile(r'[A-Za-z0-9_\-.\u4e00-\u9fff]{2,32}')
GENERIC = '用户名或密码错误；连续输错5次将临时锁定15分钟。'
COMMON = {
    'password', 'password1', 'password123', 'passw0rd', '12345678', '123456789', '1234567890', '87654321',
    '11111111', '00000000', '88888888', '66666666', 'qwertyui', 'qwerty123', 'qwer1234', '1qaz2wsx',
    'abc12345', 'abcd1234', 'a1234567', 'aa123456', 'admin123', 'admin888', 'iloveyou', 'zxcvbnm1',
    'woaini1314', '5201314a', 'asdf1234', 'asdfghjk', '1q2w3e4r', 'p@ssw0rd', 'abc@1234', 'test1234',
}
LABELS = {
    'register': '注册账号', 'login': '登录成功', 'login_failed': '密码错误', 'locked': '连续失败被临时锁定',
    'password_changed': '修改密码', 'recovered': '使用恢复码重设密码', 'recovery_failed': '恢复码错误',
    'recovery_regenerated': '生成新的恢复码', 'disabled': '被管理员停用', 'enabled': '被管理员启用',
    'reset_by_admin': '被管理员重置密码（已清除保存的 API Key）', 'promoted': '接任管理员',
    'registration_changed': '修改注册设置', 'admin_action': '管理员操作', 'legacy_claimed': '接管原单用户数据',
    'avatar_changed': '更新头像', 'avatar_removed': '移除头像',
}
MAX_AVATAR = 2 * 1024 * 1024
AVATAR_SIZE = 256
AVATAR_PIXELS = 25_000_000


class AccountError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def root():
    return Path(os.environ.get('COURSEWORK_DATA_DIR', PROJECT_ROOT/'data'))


def now():
    return datetime.now(timezone.utc)


def stamp(value=None):
    return (value or now()).isoformat(timespec='seconds')


@contextmanager
def connect():
    root().mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root()/'accounts.sqlite3', timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, username TEXT NOT NULL, username_key TEXT UNIQUE NOT NULL, '
                       'role TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL, password_changed TEXT NOT NULL, '
                       'last_login TEXT, previous_login TEXT, failures INTEGER NOT NULL DEFAULT 0, locked_until TEXT, '
                       'must_change INTEGER NOT NULL DEFAULT 0, password TEXT NOT NULL, dek_password BLOB NOT NULL, '
                       'recovery TEXT, dek_recovery BLOB)')
            db.execute('CREATE TABLE IF NOT EXISTS options (name TEXT PRIMARY KEY, value TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, time TEXT NOT NULL, '
                       'kind TEXT NOT NULL, detail TEXT NOT NULL)')
            yield db
    finally:
        db.close()


def b64(raw):
    return base64.b64encode(raw).decode()


def derive(secret, salt, params):
    n, r, p = params
    return hashlib.scrypt(secret.encode('utf-8'), salt=salt, n=n, r=r, p=p, maxmem=256*1024*1024, dklen=64)


def seal_secret(secret):
    """Return a verifier record and a separate wrapping key from one scrypt derivation."""
    salt = os.urandom(16)
    out = derive(secret, salt, KDF)
    return '$'.join(['scrypt', *map(str, KDF), b64(salt), b64(out[:32])]), out[32:]


def open_secret(secret, record):
    """Return the wrapping key when the secret matches the record, otherwise None."""
    _, n, r, p, salt, verifier = record.split('$')
    out = derive(secret, base64.b64decode(salt), (int(n), int(r), int(p)))
    return out[32:] if hmac.compare_digest(out[:32], base64.b64decode(verifier)) else None


def wrap(kek, dek, user_id, purpose):
    nonce = os.urandom(12)
    return nonce + AESGCM(kek).encrypt(nonce, bytes(dek), f'coursework-dek:v1:{user_id}:{purpose}'.encode())


def unwrap(kek, blob, user_id, purpose):
    try:
        return bytearray(AESGCM(kek).decrypt(blob[:12], blob[12:], f'coursework-dek:v1:{user_id}:{purpose}'.encode()))
    except InvalidTag:
        raise AccountError('账号密钥校验失败，请联系管理员。', 500) from None


def recovery_code():
    raw = ''.join(secrets.choice(RECOVERY_ALPHABET) for _ in range(20))
    return '-'.join(raw[i:i+5] for i in range(0, 20, 5))


def normalize_code(code):
    return re.sub(r'[\s-]', '', str(code or '')).upper()


def temporary_password():
    while True:
        value = ''.join(secrets.choice(RECOVERY_ALPHABET + 'abcdefghjkmnpqrstuvwxyz') for _ in range(14))
        if re.search('[a-z]', value) and re.search('[A-Z]', value) and re.search(r'\d', value):
            return value


def normalize_username(name):
    name = unicodedata.normalize('NFKC', name if isinstance(name, str) else '').strip()
    if not USERNAME.fullmatch(name):
        raise AccountError('用户名需为2至32位，可使用中文、字母、数字、下划线、连字符和点。')
    return name, name.casefold()


def check_password(password, username=''):
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise AccountError('密码长度需为8至128位。')
    if any(unicodedata.category(c).startswith('C') for c in password):
        raise AccountError('密码不能包含换行等控制字符。')
    if sum(bool(re.search(p, password)) for p in (r'[a-z]', r'[A-Z]', r'\d', r'[^A-Za-z0-9]')) < 2:
        raise AccountError('密码需至少包含大写字母、小写字母、数字、符号中的两类。')
    lowered = password.casefold()
    if lowered in COMMON or len(set(lowered)) < 4:
        raise AccountError('密码过于常见或重复字符过多，请换一个。')
    if len(username) >= 3 and username.casefold() in lowered:
        raise AccountError('密码不能包含用户名。')


def option(db, name, default):
    row = db.execute('SELECT value FROM options WHERE name=?', (name,)).fetchone()
    return row['value'] if row else default


def limit_of(db):
    try:
        value = int(option(db, 'registration_limit', os.environ.get('COURSEWORK_MAX_USERS', DEFAULT_LIMIT)))
    except ValueError:
        value = DEFAULT_LIMIT
    return min(max(value, 1), HARD_LIMIT)


def log(db, user_id, kind, detail=''):
    db.execute('INSERT INTO events (user_id,time,kind,detail) VALUES (?,?,?,?)', (user_id, stamp(), kind, detail))


def locked_until(row):
    if not row['locked_until']:
        return None
    until = datetime.fromisoformat(row['locked_until'])
    return until if until > now() else None


def avatar_dir():
    return root() / 'avatars'


def avatar_file(user_id):
    return avatar_dir() / f'{user_id}.png'


def avatar_version(user_id):
    path = avatar_file(user_id)
    return int(path.stat().st_mtime) if path.is_file() else None


def public(row):
    version = avatar_version(row['id'])
    return dict(id=row['id'], username=row['username'], role=row['role'], status=row['status'], created=row['created'],
                last_login=row['last_login'], previous_login=row['previous_login'], password_changed=row['password_changed'],
                must_change=bool(row['must_change']), has_recovery=bool(row['recovery']), locked=locked_until(row) is not None,
                has_avatar=version is not None, avatar_version=version)


def fetch(db, user_id):
    row = db.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
    if row is None:
        raise AccountError('账号不存在。', 404)
    return row


def get(user_id):
    with connect() as db:
        row = db.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
    return public(row) if row else None


def status():
    with connect() as db:
        users = db.execute('SELECT count(*) FROM users').fetchone()[0]
        limit = limit_of(db)
        is_open = option(db, 'registration_open', '1') == '1'
    return dict(initialized=users > 0, users=users, limit=limit, registration_open=is_open,
                remaining=max(0, limit - users) if is_open else 0)


def ensure_admin():
    """On an empty system create the built-in administrator with the default password.

    Returns (public, dek) only when the account was created just now, so the caller can hand it the
    legacy single-user data. The default password may be changed later from the account page.
    """
    with connect() as db:
        if db.execute('SELECT 1 FROM users').fetchone():
            return None
    user_id = uuid.uuid4().hex
    dek = bytearray(os.urandom(32))
    record, kek = seal_secret(DEFAULT_PASSWORD)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM users').fetchone():
            return None
        created = stamp()
        db.execute('INSERT INTO users (id,username,username_key,role,status,created,password_changed,password,dek_password) '
                   'VALUES (?,?,?,?,?,?,?,?,?)',
                   (user_id, DEFAULT_ADMIN, DEFAULT_ADMIN.casefold(), 'admin', 'active', created, created, record,
                    wrap(kek, dek, user_id, 'password')))
        log(db, user_id, 'register', '系统内置管理员')
        row = fetch(db, user_id)
    return public(row), dek


def register(username, password):
    """Create a regular account within the registration cap."""
    display, key = normalize_username(username)
    check_password(password, display)
    user_id = uuid.uuid4().hex
    dek = bytearray(os.urandom(32))
    record, kek = seal_secret(password)
    code = recovery_code()
    code_record, code_kek = seal_secret(normalize_code(code))
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        users = db.execute('SELECT count(*) FROM users').fetchone()[0]
        if option(db, 'registration_open', '1') != '1':
            raise AccountError('管理员已暂停新用户注册。', 403)
        limit = limit_of(db)
        if users >= limit:
            raise AccountError(f'注册人数已达上限（{limit} 人），请联系管理员。', 403)
        if db.execute('SELECT 1 FROM users WHERE username_key=?', (key,)).fetchone():
            raise AccountError('该用户名已被注册。', 409)
        created = stamp()
        db.execute('INSERT INTO users (id,username,username_key,role,status,created,password_changed,last_login,password,dek_password,recovery,dek_recovery) '
                   'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                   (user_id, display, key, 'user', 'active', created, created, created, record, wrap(kek, dek, user_id, 'password'),
                    code_record, wrap(code_kek, dek, user_id, 'recovery')))
        log(db, user_id, 'register')
        row = fetch(db, user_id)
    return public(row), dek, code


def failed(user_id, kind):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = fetch(db, user_id)
        failures = row['failures'] + 1
        if failures >= MAX_FAILURES:
            db.execute('UPDATE users SET failures=0, locked_until=? WHERE id=?', (stamp(now() + timedelta(minutes=LOCK_MINUTES)), user_id))
            log(db, user_id, 'locked')
        else:
            db.execute('UPDATE users SET failures=? WHERE id=?', (failures, user_id))
            log(db, user_id, kind)


def ensure_unlocked(row):
    until = locked_until(row)
    if until:
        minutes = max(1, math.ceil((until - now()).total_seconds() / 60))
        raise AccountError(f'尝试次数过多，账号已临时锁定，请约{minutes}分钟后再试。', 429)


def check(row, secret, field, message, status=400):
    """Verify a password or recovery code against a row, counting failures toward the lockout."""
    ensure_unlocked(row)
    record = row[field]
    kek = open_secret(secret, record) if record and isinstance(secret, str) and secret else None
    if kek is None:
        failed(row['id'], 'recovery_failed' if field == 'recovery' else 'login_failed')
        raise AccountError(message, status)
    return kek


def by_username(username):
    try:
        _, key = normalize_username(username)
    except AccountError:
        return None
    with connect() as db:
        return db.execute('SELECT * FROM users WHERE username_key=?', (key,)).fetchone()


def authenticate(username, password):
    row = by_username(username)
    if row is None:
        seal_secret(password if isinstance(password, str) else '')
        raise AccountError(GENERIC, 401)
    kek = check(row, password, 'password', GENERIC, 401)
    if row['status'] != 'active':
        raise AccountError('该账号已被管理员停用，请联系管理员。', 403)
    dek = unwrap(kek, row['dek_password'], row['id'], 'password')
    with connect() as db:
        db.execute('UPDATE users SET failures=0, locked_until=NULL, previous_login=last_login, last_login=? WHERE id=?', (stamp(), row['id']))
        log(db, row['id'], 'login')
        row = fetch(db, row['id'])
    return public(row), dek


def verify_password(user_id, password, message='当前密码不正确。'):
    with connect() as db:
        row = fetch(db, user_id)
    return row, check(row, password, 'password', message)


def change_password(user_id, current, new):
    row, kek = verify_password(user_id, current)
    check_password(new, row['username'])
    if new == current:
        raise AccountError('新密码不能与当前密码相同。')
    dek = unwrap(kek, row['dek_password'], user_id, 'password')
    record, new_kek = seal_secret(new)
    with connect() as db:
        db.execute('UPDATE users SET password=?, dek_password=?, password_changed=?, must_change=0, failures=0, locked_until=NULL WHERE id=?',
                   (record, wrap(new_kek, dek, user_id, 'password'), stamp(), user_id))
        log(db, user_id, 'password_changed')
        row = fetch(db, user_id)
    return public(row), dek


def recover(username, code, new):
    message = '用户名或恢复码错误。'
    row = by_username(username)
    if row is None or not row['recovery']:
        seal_secret(normalize_code(code))
        raise AccountError(message)
    kek = check(row, normalize_code(code), 'recovery', message)
    if row['status'] != 'active':
        raise AccountError('该账号已被管理员停用，请联系管理员。', 403)
    check_password(new, row['username'])
    dek = unwrap(kek, row['dek_recovery'], row['id'], 'recovery')
    record, new_kek = seal_secret(new)
    fresh = recovery_code()
    code_record, code_kek = seal_secret(normalize_code(fresh))
    with connect() as db:
        db.execute('UPDATE users SET password=?, dek_password=?, recovery=?, dek_recovery=?, password_changed=?, must_change=0, '
                   'failures=0, locked_until=NULL, previous_login=last_login, last_login=? WHERE id=?',
                   (record, wrap(new_kek, dek, row['id'], 'password'), code_record, wrap(code_kek, dek, row['id'], 'recovery'),
                    stamp(), stamp(), row['id']))
        log(db, row['id'], 'recovered')
        row = fetch(db, row['id'])
    return public(row), dek, fresh


def regenerate_recovery(user_id, password):
    row, kek = verify_password(user_id, password)
    dek = unwrap(kek, row['dek_password'], user_id, 'password')
    code = recovery_code()
    record, code_kek = seal_secret(normalize_code(code))
    with connect() as db:
        db.execute('UPDATE users SET recovery=?, dek_recovery=? WHERE id=?', (record, wrap(code_kek, dek, user_id, 'recovery'), user_id))
        log(db, user_id, 'recovery_regenerated')
    return code


def events(user_id, limit=20):
    with connect() as db:
        rows = db.execute('SELECT time,kind,detail FROM events WHERE user_id=? ORDER BY id DESC LIMIT ?', (user_id, limit)).fetchall()
    return [dict(time=r['time'], kind=r['kind'], label=LABELS.get(r['kind'], r['kind']), detail=r['detail']) for r in rows]


def remove(db, user_id):
    """Delete a user row; hand the administrator role on if the last administrator leaves."""
    row = fetch(db, user_id)
    db.execute('DELETE FROM users WHERE id=?', (user_id,))
    db.execute('DELETE FROM events WHERE user_id=?', (user_id,))
    if row['role'] == 'admin' and not db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
        heir = db.execute("SELECT id FROM users ORDER BY status='active' DESC, created LIMIT 1").fetchone()
        if heir:
            db.execute("UPDATE users SET role='admin' WHERE id=?", (heir['id'],))
            log(db, heir['id'], 'promoted', '原管理员注销账号')


def delete_account(user_id, password):
    verify_password(user_id, password)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        remove(db, user_id)


def listing():
    with connect() as db:
        return [public(r) for r in db.execute('SELECT * FROM users ORDER BY created')]


def configure_registration(actor_id, limit, is_open):
    if not 1 <= limit <= HARD_LIMIT:
        raise AccountError(f'注册上限需为1至{HARD_LIMIT}人。')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        users = db.execute('SELECT count(*) FROM users').fetchone()[0]
        if limit < users:
            raise AccountError(f'上限不能低于现有账号数（{users} 人）。')
        db.execute('INSERT OR REPLACE INTO options VALUES (?,?)', ('registration_limit', str(limit)))
        db.execute('INSERT OR REPLACE INTO options VALUES (?,?)', ('registration_open', '1' if is_open else '0'))
        log(db, actor_id, 'registration_changed', f'上限 {limit} 人，{"开放" if is_open else "暂停"}注册')


def target_of(db, actor_id, target_id):
    if actor_id == target_id:
        raise AccountError('请在“账号安全”中管理自己的账号。')
    return fetch(db, target_id)


def set_status(actor_id, target_id, enabled):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = target_of(db, actor_id, target_id)
        db.execute('UPDATE users SET status=? WHERE id=?', ('active' if enabled else 'disabled', target_id))
        log(db, target_id, 'enabled' if enabled else 'disabled')
        log(db, actor_id, 'admin_action', f'{"启用" if enabled else "停用"} {row["username"]}')


def admin_reset(actor_id, actor_password, target_id):
    """Issue a temporary password. The old data key is unrecoverable, so saved API keys must be discarded."""
    verify_password(actor_id, actor_password, '管理员密码不正确。')
    temporary = temporary_password()
    dek = bytearray(os.urandom(32))
    record, kek = seal_secret(temporary)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = target_of(db, actor_id, target_id)
        db.execute('UPDATE users SET password=?, dek_password=?, recovery=NULL, dek_recovery=NULL, must_change=1, failures=0, '
                   'locked_until=NULL, password_changed=? WHERE id=?', (record, wrap(kek, dek, target_id, 'password'), stamp(), target_id))
        log(db, target_id, 'reset_by_admin')
        log(db, actor_id, 'admin_action', f'重置 {row["username"]} 的密码')
    return temporary


def admin_delete(actor_id, actor_password, target_id):
    verify_password(actor_id, actor_password, '管理员密码不正确。')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = target_of(db, actor_id, target_id)
        remove(db, target_id)
        log(db, actor_id, 'admin_action', f'删除账号 {row["username"]}')


def record(user_id, kind, detail=''):
    with connect() as db:
        log(db, user_id, kind, detail)


def process_avatar(raw):
    """Validate an uploaded image, center-crop to a square and re-encode as a 256px PNG without EXIF."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise AccountError('请选择要上传的头像图片。')
    if len(raw) > MAX_AVATAR:
        raise AccountError('头像文件过大，请使用不超过 2 MB 的图片。')
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as exc:
        raise AccountError('本机未安装图像处理组件，暂时无法处理头像。', 500) from exc
    previous = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = AVATAR_PIXELS
    try:
        try:
            image = Image.open(io.BytesIO(raw))
            image.load()
        except UnidentifiedImageError as exc:
            raise AccountError('无法识别图片，请使用 JPG、PNG、WebP 或 GIF。') from exc
        except Image.DecompressionBombError as exc:
            raise AccountError('图片尺寸过大，请先缩小后再上传。') from exc
        except OSError as exc:
            raise AccountError('图片已损坏或无法读取，请换一张再试。') from exc
        image = ImageOps.exif_transpose(image)
        if getattr(image, 'n_frames', 1) > 1:
            image.seek(0)
        image = image.convert('RGBA')
        side = min(image.size)
        if side < 32:
            raise AccountError('图片过小，请使用边长至少 32 像素的图片。')
        left = (image.width - side) // 2
        top = (image.height - side) // 2
        image = image.crop((left, top, left + side, top + side)).resize((AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, format='PNG', optimize=True)
        return out.getvalue()
    finally:
        Image.MAX_IMAGE_PIXELS = previous


def save_avatar(user_id, raw):
    data = process_avatar(raw)
    folder = avatar_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = avatar_file(user_id)
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(data)
    temporary.replace(path)
    with connect() as db:
        log(db, user_id, 'avatar_changed', f'{AVATAR_SIZE}×{AVATAR_SIZE} PNG')
        row = fetch(db, user_id)
    return public(row)


def remove_avatar(user_id):
    path = avatar_file(user_id)
    if not path.is_file():
        raise AccountError('当前没有已保存的头像。', 404)
    path.unlink()
    with connect() as db:
        log(db, user_id, 'avatar_removed')
        row = fetch(db, user_id)
    return public(row)


def purge_avatar(user_id):
    path = avatar_file(user_id)
    path.unlink(missing_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.unlink(missing_ok=True)
