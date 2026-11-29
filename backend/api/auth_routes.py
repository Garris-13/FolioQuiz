"""Login sessions, account self-service and administrator routes.

Login sessions live only in server memory together with the unwrapped data key. The browser holds an
opaque HttpOnly, SameSite=Strict cookie; restarting the server signs everyone out and drops every key.
"""
import hashlib
import secrets
import threading
import time
from fastapi import Request, Response
from pydantic import BaseModel, Field, StrictInt
from backend.storage import accounts
from backend.coursework import course_library
from backend.storage import history_store
from backend.models import model_service as service

COOKIE = 'cw_session'
IDLE = 2 * 60 * 60
ABSOLUTE = 12 * 60 * 60
PER_USER = 10
PUBLIC = {'/api/health', '/api/auth/status', '/api/auth/login', '/api/auth/register', '/api/auth/recover'}
WHILE_MUST_CHANGE = {'/api/auth/me', '/api/auth/logout', '/api/account', '/api/account/password'}
logins = {}
mutex = threading.RLock()


class Credentials(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class Recovery(BaseModel):
    username: str = Field(max_length=64)
    recovery_code: str = Field(max_length=64)
    new_password: str = Field(max_length=256)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class PasswordOnly(BaseModel):
    password: str = Field(max_length=256)


class Deletion(BaseModel):
    password: str = Field(max_length=256)
    username: str = Field(max_length=64)


class Registration(BaseModel):
    limit: StrictInt = Field(ge=1, le=accounts.HARD_LIMIT)
    open: bool


class UserStatus(BaseModel):
    enabled: bool


def zero(buffer):
    for i in range(len(buffer)):
        buffer[i] = 0


def drop(token):
    item = logins.pop(token, None)
    if item:
        zero(item['dek'])


def expire():
    t = time.monotonic()
    for token in [k for k, v in logins.items() if t - v['seen'] > IDLE or t - v['created'] > ABSOLUTE]:
        drop(token)


def start(request, response, user, dek):
    token = secrets.token_urlsafe(32)
    t = time.monotonic()
    with mutex:
        expire()
        mine = sorted((v['created'], k) for k, v in logins.items() if v['user_id'] == user['id'])
        for _, k in mine[:max(0, len(mine) - PER_USER + 1)]:
            drop(k)
        logins[token] = dict(user_id=user['id'], dek=dek, created=t, seen=t, started=accounts.stamp(), seen_at=accounts.stamp(),
                             agent=request.headers.get('user-agent', '')[:160], id=hashlib.sha256(token.encode()).hexdigest()[:12])
    response.set_cookie(COOKIE, token, httponly=True, samesite='strict', path='/')


def end_user(user_id, keep=None):
    with mutex:
        for token in [k for k, v in logins.items() if v['user_id'] == user_id and k != keep]:
            drop(token)


def lookup(request):
    """Return the signed-in account for a request, or None. Disabled or deleted users are signed out."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with mutex:
        item = logins.get(token)
        t = time.monotonic()
        if item is None:
            return None
        if t - item['seen'] > IDLE or t - item['created'] > ABSOLUTE:
            drop(token)
            return None
        item['seen'], item['seen_at'] = t, accounts.stamp()
    user = accounts.get(item['user_id'])
    if user is None or user['status'] != 'active':
        with mutex:
            drop(token)
        return None
    return dict(user=user, dek=item['dek'], token=token, session_id=item['id'])


def install(api):
    app = api.app

    @app.exception_handler(accounts.AccountError)
    async def account_error(request, exc):
        return api.JSONResponse({'detail': str(exc)}, status_code=exc.status)

    def admin(request):
        account = request.state.account
        if account['user']['role'] != 'admin':
            raise accounts.AccountError('仅管理员可以执行此操作。', 403)
        return account

    def forget_courses(user_id):
        with api.lock:
            for token in [k for k, v in api.sessions.items() if v['owner'] == user_id]:
                del api.sessions[token]

    def purge(user_id):
        end_user(user_id)
        forget_courses(user_id)
        course_library.purge(user_id)
        history_store.purge(user_id)
        service.purge(user_id)
        accounts.purge_avatar(user_id)

    def claim(user, dek):
        principal = service.Principal(user['id'], dek)
        summary = dict(versions=course_library.claim_legacy(user['id']), history=history_store.claim_legacy(user['id']),
                       **service.claim_legacy(principal))
        if summary['versions'] or summary['history'] or summary['runs'] or summary['credentials'] or summary['warning']:
            accounts.record(user['id'], 'legacy_claimed', f"课件版本 {summary['versions']}，历史 {summary['history']}，"
                                                          f"调用记录 {summary['runs']}，API Key {summary['credentials']}"
                                                          + (f"；{summary['warning']}" if summary['warning'] else ''))
        return summary

    def bootstrap():
        created = accounts.ensure_admin()
        if created:
            user, dek = created
            try:
                claim(user, dek)
            finally:
                zero(dek)

    @app.get('/api/auth/status')
    def auth_status():
        bootstrap()
        return accounts.status()

    @app.post('/api/auth/register')
    def register(request: Request, response: Response, body: Credentials):
        bootstrap()
        user, dek, code = accounts.register(body.username, body.password)
        start(request, response, user, dek)
        return dict(user=user, recovery_code=code)

    @app.post('/api/auth/login')
    def login(request: Request, response: Response, body: Credentials):
        bootstrap()
        user, dek = accounts.authenticate(body.username, body.password)
        start(request, response, user, dek)
        return dict(user=user)

    @app.post('/api/auth/recover')
    def recover(request: Request, response: Response, body: Recovery):
        bootstrap()
        user, dek, code = accounts.recover(body.username, body.recovery_code, body.new_password)
        end_user(user['id'])
        start(request, response, user, dek)
        return dict(user=user, recovery_code=code)

    @app.post('/api/auth/logout')
    def logout(request: Request, response: Response):
        with mutex:
            drop(request.state.account['token'])
        response.delete_cookie(COOKIE, path='/', httponly=True, samesite='strict')
        return dict(ok=True)

    @app.get('/api/auth/me')
    def me(request: Request):
        return dict(user=request.state.account['user'])

    @app.get('/api/account')
    def account(request: Request):
        current = request.state.account
        with mutex:
            mine = [dict(id=v['id'], started=v['started'], last_seen=v['seen_at'], agent=v['agent'], current=k == current['token'])
                    for k, v in logins.items() if v['user_id'] == current['user']['id']]
        return dict(user=current['user'], sessions=sorted(mine, key=lambda s: s['started'], reverse=True),
                    events=accounts.events(current['user']['id']))

    @app.post('/api/account/password')
    def change_password(request: Request, body: PasswordChange):
        current = request.state.account
        user, _ = accounts.change_password(current['user']['id'], body.current_password, body.new_password)
        end_user(user['id'], keep=current['token'])
        code = None
        if not user['has_recovery']:
            code = accounts.regenerate_recovery(user['id'], body.new_password)
            user = accounts.get(user['id'])
        return dict(user=user, recovery_code=code)

    @app.post('/api/account/recovery')
    def regenerate(request: Request, body: PasswordOnly):
        return dict(recovery_code=accounts.regenerate_recovery(request.state.account['user']['id'], body.password))

    @app.post('/api/account/sessions/revoke')
    def revoke(request: Request):
        current = request.state.account
        end_user(current['user']['id'], keep=current['token'])
        return dict(ok=True)

    @app.get('/api/account/avatar')
    def get_avatar(request: Request):
        path = accounts.avatar_file(request.state.account['user']['id'])
        if not path.is_file():
            raise accounts.AccountError('当前没有已保存的头像。', 404)
        return api.FileResponse(path, media_type='image/png', filename='avatar.png')

    @app.post('/api/account/avatar')
    async def upload_avatar(request: Request):
        raw = await api.limited_body(request, accounts.MAX_AVATAR)
        user = accounts.save_avatar(request.state.account['user']['id'], raw)
        return dict(user=user)

    @app.delete('/api/account/avatar')
    def delete_avatar(request: Request):
        return dict(user=accounts.remove_avatar(request.state.account['user']['id']))

    @app.post('/api/account/delete')
    def delete(request: Request, response: Response, body: Deletion):
        user = request.state.account['user']
        if body.username != user['username']:
            raise accounts.AccountError('请输入当前用户名以确认注销。')
        accounts.delete_account(user['id'], body.password)
        purge(user['id'])
        response.delete_cookie(COOKIE, path='/', httponly=True, samesite='strict')
        return dict(ok=True)

    @app.get('/api/admin/overview')
    def overview(request: Request):
        admin(request)
        versions, snapshots = course_library.usage(), history_store.usage()
        users = [dict(u, versions=versions.get(u['id'], 0), history=snapshots.get(u['id'], 0)) for u in accounts.listing()]
        return dict(registration=dict(accounts.status(), hard_limit=accounts.HARD_LIMIT), users=users)

    @app.post('/api/admin/registration')
    def registration(request: Request, body: Registration):
        accounts.configure_registration(admin(request)['user']['id'], body.limit, body.open)
        return overview(request)

    @app.post('/api/admin/users/{user_id}/status')
    def user_status(request: Request, user_id: str, body: UserStatus):
        accounts.set_status(admin(request)['user']['id'], user_id, body.enabled)
        if not body.enabled:
            end_user(user_id)
            forget_courses(user_id)
        return overview(request)

    @app.post('/api/admin/users/{user_id}/reset')
    def user_reset(request: Request, user_id: str, body: PasswordOnly):
        temporary = accounts.admin_reset(admin(request)['user']['id'], body.password, user_id)
        end_user(user_id)
        service.purge(user_id, credentials_only=True)
        return dict(overview(request), temporary_password=temporary)

    @app.post('/api/admin/users/{user_id}/delete')
    def user_delete(request: Request, user_id: str, body: PasswordOnly):
        accounts.admin_delete(admin(request)['user']['id'], body.password, user_id)
        purge(user_id)
        return overview(request)
