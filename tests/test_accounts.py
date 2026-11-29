import base64
import hashlib
import io
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.storage import accounts
from backend.models import model_service as service
from backend.api.web_server import app, BASE
from tests.test_support import PASSWORD, admin, isolate, register, login, principal

RECOVERY = r'^[A-Z2-9]{5}(-[A-Z2-9]{5}){3}$'

KEY_A = 'sk-test-owner-a-0000000000'
KEY_B = 'sk-test-owner-b-1111111111'


class Catalog:
    """Fake provider: returns a model list and records which credential was presented."""
    seen = []

    def open(self, request, timeout):
        Catalog.seen.append(request.get_header('Authorization'))
        return io.BytesIO(json.dumps({'data': [{'id': 'deepseek-chat'}]}).encode())


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(isolate(self))
        Catalog.seen = []
        mock = patch('urllib.request.build_opener', return_value=Catalog())
        mock.start()
        self.addCleanup(mock.stop)

    def save_key(self, client, key):
        r = client.post('/api/models/settings', json=dict(provider='deepseek', model='deepseek-chat', api_key=key))
        self.assertEqual(r.status_code, 200, r.text)

    def test_requires_login_and_cookie_is_protected(self):
        anonymous = TestClient(app)
        self.assertEqual(anonymous.get('/').status_code, 200)
        self.assertEqual(anonymous.get('/api/auth/status').json()['users'], 1)
        for method, url in [('get', '/api/library'), ('get', '/api/history'), ('get', '/api/models/settings'),
                            ('post', '/api/demo/circuit'), ('get', '/api/account'), ('get', '/api/admin/overview')]:
            r = getattr(anonymous, method)(url)
            self.assertEqual(r.status_code, 401, url)
            self.assertEqual(r.json()['code'], 'auth_required')
        r = anonymous.post('/api/auth/register', json=dict(username='alice', password=PASSWORD))
        cookie = r.headers['set-cookie'].lower()
        self.assertIn('httponly', cookie)
        self.assertIn('samesite=strict', cookie)
        self.assertNotIn('dek', r.text)
        self.assertEqual(r.json()['user']['role'], 'user')
        self.assertRegex(r.json()['recovery_code'], RECOVERY)
        self.assertEqual(anonymous.post('/api/auth/logout').status_code, 200)
        self.assertEqual(anonymous.get('/api/library').status_code, 401)
        cross = login('alice').post('/api/auth/logout', headers={'Sec-Fetch-Site': 'cross-site'})
        self.assertEqual(cross.status_code, 403)

    def test_built_in_admin_can_sign_in_without_forced_change(self):
        anonymous = TestClient(app)
        self.assertEqual(anonymous.post('/api/auth/register', json=dict(username='Admin', password=PASSWORD)).status_code, 409)
        keeper = login(accounts.DEFAULT_ADMIN, accounts.DEFAULT_PASSWORD)
        me = keeper.get('/api/auth/me').json()['user']
        self.assertEqual((me['role'], me['must_change'], me['has_recovery']), ('admin', False, False))
        self.assertEqual(keeper.get('/api/admin/overview').status_code, 200)
        for weak in [accounts.DEFAULT_PASSWORD, 'Admin-2026-new']:
            r = keeper.post('/api/account/password', json=dict(current_password=accounts.DEFAULT_PASSWORD, new_password=weak))
            self.assertEqual(r.status_code, 400, weak)
        r = keeper.post('/api/account/password', json=dict(current_password=accounts.DEFAULT_PASSWORD, new_password='Keeper-test-2026'))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertRegex(r.json()['recovery_code'], RECOVERY)
        self.assertTrue(r.json()['user']['has_recovery'])
        self.assertEqual(TestClient(app).post('/api/auth/login', json=dict(username='admin', password=accounts.DEFAULT_PASSWORD)).status_code, 401)
        self.assertEqual(login('ADMIN', 'Keeper-test-2026').get('/api/admin/overview').status_code, 200)
        self.assertEqual(TestClient(app).get('/api/auth/status').json()['users'], 1)

    def test_registration_rules_and_capacity(self):
        keeper = admin()
        register('alice')
        anonymous = TestClient(app)
        for name, password in [('a', PASSWORD), ('bob', 'short1'), ('bob', 'alllowercase'), ('bob', 'Password1'),
                               ('bobby', 'Bobby-2026-x'), ('bob', '12345678')]:
            self.assertEqual(anonymous.post('/api/auth/register', json=dict(username=name, password=password)).status_code, 400, (name, password))
        self.assertEqual(anonymous.post('/api/auth/register', json=dict(username='ALICE', password=PASSWORD)).status_code, 409)
        self.assertEqual(keeper.post('/api/admin/registration', json=dict(limit=3, open=True)).status_code, 200)
        register('bob')
        self.assertEqual(anonymous.get('/api/auth/status').json()['remaining'], 0)
        full = anonymous.post('/api/auth/register', json=dict(username='carol', password=PASSWORD))
        self.assertEqual(full.status_code, 403)
        self.assertIn('上限', full.json()['detail'])
        self.assertEqual(keeper.post('/api/admin/registration', json=dict(limit=2, open=True)).status_code, 400)
        keeper.post('/api/admin/registration', json=dict(limit=5, open=False))
        self.assertEqual(anonymous.post('/api/auth/register', json=dict(username='carol', password=PASSWORD)).status_code, 403)
        self.assertEqual(login('bob').get('/api/admin/overview').status_code, 403)

    def test_lockout_after_repeated_failures(self):
        register('alice')
        anonymous = TestClient(app)
        for _ in range(accounts.MAX_FAILURES):
            r = anonymous.post('/api/auth/login', json=dict(username='alice', password='Wrong-pass-1'))
            self.assertEqual(r.status_code, 401)
        self.assertEqual(anonymous.post('/api/auth/login', json=dict(username='nobody', password='Wrong-pass-1')).json()['detail'], accounts.GENERIC)
        self.assertEqual(anonymous.post('/api/auth/login', json=dict(username='alice', password=PASSWORD)).status_code, 429)
        with accounts.connect() as db:
            db.execute("UPDATE users SET locked_until='2000-01-01T00:00:00+00:00'")
        self.assertEqual(anonymous.post('/api/auth/login', json=dict(username='alice', password=PASSWORD)).status_code, 200)
        kinds = [e['kind'] for e in anonymous.get('/api/account').json()['events']]
        self.assertIn('locked', kinds)

    def test_courses_history_and_runs_are_private(self):
        alice, bob = register('alice'), register('bob')
        course = alice.post('/api/library/import?filename=电路.pptx', content=(BASE/'样例/电路基础.pptx').read_bytes()).json()
        config = dict(session=course['session'], ids=[p['id'] for p in course['points']], count=3)
        result = alice.post('/api/compare', json=config).json()
        saved = alice.post('/api/history', json=dict(config=config, result=result)).json()
        version = course['library']['version_id']
        self.assertEqual(bob.get('/api/library').json()['items'], [])
        self.assertEqual(bob.get('/api/history').json()['items'], [])
        self.assertEqual(bob.post('/api/compare', json=config).status_code, 404)
        self.assertEqual(bob.post('/api/library/save', json={'session': course['session']}).status_code, 404)
        self.assertEqual(bob.post(f'/api/library/{version}/open').status_code, 404)
        self.assertEqual(bob.get(f'/api/library/{version}/original').status_code, 404)
        self.assertEqual(bob.post(f"/api/history/{saved['id']}/restore").status_code, 404)
        mine = bob.post('/api/library/import?filename=同一文件.pptx', content=(BASE/'样例/电路基础.pptx').read_bytes()).json()
        self.assertFalse(mine['reused'])
        self.assertNotEqual(mine['library']['version_id'], version)
        self.assertEqual(len(alice.get('/api/library').json()['items']), 1)

    def test_api_keys_are_sealed_per_user_and_never_shared(self):
        alice, bob = register('alice'), register('bob')
        self.save_key(alice, KEY_A)
        settings = bob.get('/api/models/settings').json()['providers']
        self.assertFalse(next(p for p in settings if p['id'] == 'deepseek')['configured'])
        course = bob.post('/api/demo/circuit').json()
        r = bob.post('/api/models/generate', json=dict(session=course['session'], ids=['K1'], count=1, provider='deepseek'))
        self.assertEqual(r.status_code, 422)
        self.assertEqual(bob.get('/api/models/catalog/deepseek').status_code, 422)
        self.assertEqual(Catalog.seen, [])
        self.save_key(bob, KEY_B)
        self.assertEqual(alice.get('/api/models/catalog/deepseek').status_code, 200)
        self.assertEqual(bob.get('/api/models/catalog/deepseek').status_code, 200)
        self.assertEqual(Catalog.seen, ['Bearer ' + KEY_A, 'Bearer ' + KEY_B])
        for path in [service.vault_path(), self.folder/'accounts.sqlite3', self.folder/'model_runs.sqlite3']:
            raw = path.read_bytes()
            self.assertNotIn(KEY_A.encode(), raw)
            self.assertNotIn(KEY_B.encode(), raw)
        for text in [alice.get('/api/models/settings').text, alice.get('/api/account').text]:
            self.assertNotIn(KEY_A, text)
        with service.vault() as db:
            rows = {r['user_id']: r['secret'] for r in db.execute('SELECT user_id,secret FROM credentials')}
            a, b = principal(alice).user_id, principal(bob).user_id
            db.execute('UPDATE credentials SET secret=? WHERE user_id=?', (rows[b], a))
        swapped = alice.get('/api/models/catalog/deepseek')
        self.assertEqual(swapped.status_code, 422)
        self.assertIn('无法用当前账号解密', swapped.json()['detail'])
        stolen = service.Principal(a, bytearray(32))
        with self.assertRaises(service.ModelError):
            service.unseal(stolen, 'deepseek', rows[a])

    def test_password_change_and_recovery_keep_keys(self):
        alice = register('alice')
        code = alice.registration['recovery_code']
        self.save_key(alice, KEY_A)
        other = login('alice')
        weak = alice.post('/api/account/password', json=dict(current_password=PASSWORD, new_password='abc'))
        self.assertEqual(weak.status_code, 400)
        wrong = alice.post('/api/account/password', json=dict(current_password='Wrong-pass-1', new_password='Changed-pass-2'))
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(alice.post('/api/account/password', json=dict(current_password=PASSWORD, new_password='Changed-pass-2')).status_code, 200)
        self.assertEqual(other.get('/api/library').status_code, 401)
        self.assertEqual(TestClient(app).post('/api/auth/login', json=dict(username='alice', password=PASSWORD)).status_code, 401)
        relogged = login('alice', 'Changed-pass-2')
        self.assertEqual(relogged.get('/api/models/catalog/deepseek').status_code, 200)
        anonymous = TestClient(app)
        bad = anonymous.post('/api/auth/recover', json=dict(username='alice', recovery_code='AAAAA-AAAAA-AAAAA-AAAAA', new_password='Recovered-pass-3'))
        self.assertEqual(bad.status_code, 400)
        r = anonymous.post('/api/auth/recover', json=dict(username='alice', recovery_code=code.lower(), new_password='Recovered-pass-3'))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(r.json()['recovery_code'], code)
        self.assertEqual(relogged.get('/api/library').status_code, 401)
        self.assertEqual(anonymous.get('/api/models/catalog/deepseek').status_code, 200)
        again = TestClient(app).post('/api/auth/recover', json=dict(username='alice', recovery_code=code, new_password='Another-pass-4'))
        self.assertEqual(again.status_code, 400)
        fresh = anonymous.post('/api/account/recovery', json=dict(password='Recovered-pass-3')).json()['recovery_code']
        self.assertNotEqual(fresh, r.json()['recovery_code'])
        self.assertEqual(Catalog.seen, ['Bearer ' + KEY_A] * 2)

    def test_avatar_upload_process_and_purge(self):
        from PIL import Image
        alice, bob = register('alice'), register('bob')
        self.assertFalse(alice.get('/api/auth/me').json()['user']['has_avatar'])
        self.assertEqual(alice.get('/api/account/avatar').status_code, 404)
        wide = io.BytesIO()
        Image.new('RGB', (400, 200), (30, 120, 80)).save(wide, format='JPEG')
        uploaded = alice.post('/api/account/avatar', content=wide.getvalue())
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        user = uploaded.json()['user']
        self.assertTrue(user['has_avatar'])
        self.assertIsInstance(user['avatar_version'], int)
        image = alice.get('/api/account/avatar')
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.headers['content-type'].split(';')[0], 'image/png')
        processed = Image.open(io.BytesIO(image.content))
        self.assertEqual(processed.size, (256, 256))
        self.assertEqual(len(processed.getexif()), 0)
        self.assertEqual(bob.get('/api/account/avatar').status_code, 404)
        self.assertEqual(alice.post('/api/account/avatar', content=b'not-an-image').status_code, 400)
        self.assertEqual(alice.post('/api/account/avatar', content=b'x' * (accounts.MAX_AVATAR + 1)).status_code, 413)
        tiny = io.BytesIO()
        Image.new('RGB', (16, 16), (1, 2, 3)).save(tiny, format='PNG')
        self.assertEqual(alice.post('/api/account/avatar', content=tiny.getvalue()).status_code, 400)
        removed = alice.delete('/api/account/avatar')
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(removed.json()['user']['has_avatar'])
        self.assertEqual(alice.get('/api/account/avatar').status_code, 404)
        again = alice.post('/api/account/avatar', content=wide.getvalue())
        self.assertEqual(again.status_code, 200)
        path = accounts.avatar_file(again.json()['user']['id'])
        self.assertTrue(path.is_file())
        events = [e['kind'] for e in alice.get('/api/account').json()['events']]
        self.assertIn('avatar_changed', events)
        self.assertIn('avatar_removed', events)
        alice.post('/api/account/delete', json=dict(username='alice', password=PASSWORD))
        self.assertFalse(path.exists())
        self.assertEqual(bob.get('/api/library').status_code, 200)

    def test_logout_drops_data_key_and_sessions_can_be_revoked(self):
        alice = register('alice')
        key = principal(alice).dek
        second = login('alice')
        listing = alice.get('/api/account').json()['sessions']
        self.assertEqual(len(listing), 2)
        self.assertEqual(sum(s['current'] for s in listing), 1)
        alice.post('/api/account/sessions/revoke')
        self.assertEqual(second.get('/api/library').status_code, 401)
        alice.post('/api/auth/logout')
        self.assertEqual(bytes(key), bytes(32))

    def test_admin_disable_reset_and_delete(self):
        keeper, bob = admin(), register('bob')
        bob_id = bob.registration['user']['id']
        self.save_key(bob, KEY_B)
        course = bob.post('/api/demo/circuit').json()
        config = dict(session=course['session'], ids=['K1'], count=1)
        bob.post('/api/history', json=dict(config=config, result=bob.post('/api/compare', json=config).json()))
        overview = keeper.get('/api/admin/overview').json()
        self.assertEqual(next(u for u in overview['users'] if u['id'] == bob_id)['history'], 1)
        self.assertNotIn('password', json.dumps(overview['users']).replace('password_changed', ''))
        keeper.post(f'/api/admin/users/{bob_id}/status', json=dict(enabled=False))
        self.assertEqual(bob.get('/api/library').status_code, 401)
        self.assertEqual(TestClient(app).post('/api/auth/login', json=dict(username='bob', password=PASSWORD)).status_code, 403)
        keeper.post(f'/api/admin/users/{bob_id}/status', json=dict(enabled=True))
        self.assertEqual(keeper.post(f'/api/admin/users/{bob_id}/reset', json=dict(password='Wrong-pass-1')).status_code, 400)
        temporary = keeper.post(f'/api/admin/users/{bob_id}/reset', json=dict(password=accounts.DEFAULT_PASSWORD)).json()['temporary_password']
        self.assertFalse(set(temporary) & set('0O1lI'))
        bob = login('bob', temporary)
        blocked = bob.get('/api/library')
        self.assertEqual((blocked.status_code, blocked.json()['code']), (403, 'password_change_required'))
        self.assertTrue(bob.get('/api/auth/me').json()['user']['must_change'])
        self.assertEqual(bob.post('/api/account/password', json=dict(current_password=temporary, new_password='Bob-new-pass-5')).status_code, 400)
        changed = bob.post('/api/account/password', json=dict(current_password=temporary, new_password='Fresh-pass-5'))
        self.assertEqual(changed.status_code, 200)
        self.assertRegex(changed.json()['recovery_code'], RECOVERY)
        self.assertEqual(bob.get('/api/library').status_code, 200)
        deepseek = next(p for p in bob.get('/api/models/settings').json()['providers'] if p['id'] == 'deepseek')
        self.assertFalse(deepseek['configured'])
        self.assertEqual(len(bob.get('/api/history').json()['items']), 1)
        keeper_id = keeper.get('/api/auth/me').json()['user']['id']
        self.assertEqual(keeper.post(f'/api/admin/users/{keeper_id}/status', json=dict(enabled=False)).status_code, 400)
        keeper.post(f'/api/admin/users/{bob_id}/delete', json=dict(password=accounts.DEFAULT_PASSWORD))
        self.assertEqual(bob.get('/api/library').status_code, 401)
        with closing(sqlite3.connect(self.folder/'history.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM snapshots WHERE owner=?', (bob_id,)).fetchone()[0], 0)
        self.assertEqual(keeper.get('/api/auth/status').json()['users'], 1)

    def test_self_deletion_purges_data_and_hands_over_admin(self):
        keeper, bob = admin(), register('bob')
        keeper.post('/api/library/import?filename=电路.pptx', content=(BASE/'样例/电路基础.pptx').read_bytes())
        self.save_key(keeper, KEY_A)
        self.assertEqual(keeper.post('/api/account/delete', json=dict(username='bob', password=accounts.DEFAULT_PASSWORD)).status_code, 400)
        self.assertEqual(keeper.post('/api/account/delete', json=dict(username='admin', password='Wrong-pass-1')).status_code, 400)
        self.assertEqual(keeper.post('/api/account/delete', json=dict(username='admin', password=accounts.DEFAULT_PASSWORD)).status_code, 200)
        self.assertEqual(keeper.get('/api/library').status_code, 401)
        self.assertEqual(login('bob').get('/api/auth/me').json()['user']['role'], 'admin')
        with service.vault() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM credentials').fetchone()[0], 0)
        self.assertEqual(list((self.folder/'library'/'originals').iterdir()), [])
        self.assertEqual(TestClient(app).get('/api/auth/status').json()['users'], 1)

    def test_built_in_admin_claims_single_user_data(self):
        data = dict(pages=1, skipped=[], points=[], blocks=[], warnings=[])
        (self.folder/'library').mkdir()
        payload = json.dumps(dict(version=1, created='2026-11-01', title='旧练习'))
        for path, statements in [
            (self.folder/'library'/'library.sqlite3', [
                ('CREATE TABLE courses (id TEXT PRIMARY KEY, title TEXT NOT NULL)', ()),
                ('CREATE TABLE versions (id TEXT PRIMARY KEY, course_id TEXT NOT NULL, number INTEGER NOT NULL, filename TEXT NOT NULL, digest TEXT UNIQUE NOT NULL, created TEXT NOT NULL, raw TEXT NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL)', ()),
                ("INSERT INTO courses VALUES ('c1','旧课件.pptx')", ()),
                ("INSERT INTO versions VALUES ('v1','c1',1,'旧课件.pptx','abc','2026-11-01',?,1,?)", (json.dumps(data), json.dumps(data)))]),
            (self.folder/'history.sqlite3', [
                ('CREATE TABLE snapshots (id TEXT PRIMARY KEY, created TEXT NOT NULL, title TEXT NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL)', ()),
                ("INSERT INTO snapshots VALUES ('h1','2026-11-01','旧练习',?,?)", (payload, hashlib.sha256(payload.encode()).hexdigest()))]),
            (self.folder/'model_runs.sqlite3', [
                ('CREATE TABLE calls (id TEXT PRIMARY KEY, day TEXT, provider TEXT, record TEXT)', ()),
                ("INSERT INTO calls VALUES ('r1','2026-11-01','deepseek','{}')", ())])]:
            with closing(sqlite3.connect(path)) as db, db:
                for sql, args in statements:
                    db.execute(sql, args)
        legacy = service.legacy_path()
        legacy.parent.mkdir(parents=True)
        secret = base64.b64encode(service.protect(KEY_A.encode())).decode()
        legacy.write_text(json.dumps(dict(deepseek=dict(model='deepseek-chat', secret=secret, max_tokens=2048, daily_limit=30))), encoding='utf-8')
        self.assertEqual(TestClient(app).get('/api/auth/status').json()['users'], 1)
        self.assertFalse(legacy.exists())
        keeper = admin()
        events = keeper.get('/api/account').json()['events']
        self.assertIn('课件版本 1，历史 1，调用记录 1，API Key 1', next(e['detail'] for e in events if e['kind'] == 'legacy_claimed'))
        self.assertEqual([i['id'] for i in keeper.get('/api/library').json()['items']], ['v1'])
        self.assertEqual([i['id'] for i in keeper.get('/api/history').json()['items']], ['h1'])
        self.assertEqual(keeper.get('/api/models/catalog/deepseek').status_code, 200)
        self.assertEqual(Catalog.seen, ['Bearer ' + KEY_A])
        self.assertNotIn(KEY_A.encode(), service.vault_path().read_bytes())
        bob = register('bob')
        self.assertEqual(bob.get('/api/library').json()['items'], [])
        self.assertEqual(bob.get('/api/history').json()['items'], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
