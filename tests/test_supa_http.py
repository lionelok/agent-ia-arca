"""Requêtes HTTP de app/supa.py contre un faux serveur Supabase local."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app import supa

seen = []


class Faux(BaseHTTPRequestHandler):
    def _reply(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        seen.append((self.command, self.path, self.headers.get("apikey"), self.headers.get("Authorization")))
        if self.path == "/auth/v1/user":
            if self.headers["Authorization"] == "Bearer bon":
                return self._reply(200, {"id": "u1", "email": "a@b.cd"})
            return self._reply(401, {"msg": "invalid JWT"})
        if self.path.startswith("/rest/v1/profiles?id=eq.u1"):
            return self._reply(200, [{"role": "admin"}])
        if self.path.startswith("/rest/v1/agent_settings"):
            return self._reply(200, [{"settings": {"model": "m"}}])
        self._reply(404, {"message": "introuvable"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        seen.append((self.command, self.path, self.headers.get("Prefer"), json.loads(self.rfile.read(n) or b"null")))
        self._reply(422, {"msg": "A user with this email address has already been registered"}) \
            if self.path == "/auth/v1/admin/users" else self._reply(201, {})

    def log_message(self, *a):
        pass


@pytest.fixture
def serveur(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), Faux)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("SUPABASE_URL", f"http://127.0.0.1:{srv.server_port}/")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "srv")
    seen.clear()
    yield
    srv.shutdown()


def test_session_role_et_cles(serveur):
    assert supa.get_user("bon")["id"] == "u1"
    assert seen[-1][2:] == ("anon", "Bearer bon")  # le jeton de l'utilisateur, avec la clé publique
    assert supa.get_role("u1") == "admin"
    assert seen[-1][2:] == ("srv", "Bearer srv")  # lecture des rôles : clé serveur
    with pytest.raises(supa.SupabaseError) as e:
        supa.get_user("mauvais")
    assert e.value.status == 401 and e.value.message == "invalid JWT"


def test_parametres_et_erreurs_lisibles(serveur):
    assert supa.get_settings() == {"model": "m"}
    supa.save_settings({"model": "n"}, "u1")
    method, path, prefer, body = seen[-1]
    assert path == "/rest/v1/agent_settings" and "merge-duplicates" in prefer
    assert body["id"] == 1 and body["settings"] == {"model": "n"} and body["updated_by"] == "u1"
    with pytest.raises(supa.SupabaseError) as e:
        supa.create_user("a@b.cd", "motdepasse1", "user")
    assert e.value.status == 422 and "already been registered" in e.value.message


def test_injoignable(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "srv")
    with pytest.raises(supa.SupabaseError) as e:
        supa.get_user("x")
    assert e.value.status == 503
