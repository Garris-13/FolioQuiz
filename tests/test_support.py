"""Shared test setup: an isolated data directory, a cheap KDF and signed-in clients."""
import os
import tempfile
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.storage import accounts
from backend.api import auth_routes
from backend.models import model_service as service
from backend.api.web_server import app, sessions

PASSWORD = 'Coursework-test-1'


def isolate(test):
    """Point every store at a temporary directory; never touch the real data folder."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    for active in (patch.dict(os.environ, {'COURSEWORK_DATA_DIR': folder.name}), patch.object(accounts, 'KDF', (2**10, 8, 1))):
        active.start()
        test.addCleanup(active.stop)
    sessions.clear()
    auth_routes.logins.clear()
    test.addCleanup(sessions.clear)
    test.addCleanup(auth_routes.logins.clear)
    return folder.name


def register(username='tester', password=PASSWORD):
    client = TestClient(app)
    response = client.post('/api/auth/register', json=dict(username=username, password=password))
    assert response.status_code == 200, response.text
    client.registration = response.json()
    return client


def login(username='tester', password=PASSWORD):
    client = TestClient(app)
    response = client.post('/api/auth/login', json=dict(username=username, password=password))
    assert response.status_code == 200, response.text
    return client


def admin():
    """Sign in as the built-in administrator with the default password."""
    return login(accounts.DEFAULT_ADMIN, accounts.DEFAULT_PASSWORD)


def principal(client):
    item = auth_routes.logins[client.cookies.get(auth_routes.COOKIE)]
    return service.Principal(item['user_id'], item['dek'])
