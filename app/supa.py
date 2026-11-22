"""Supabase : vérification des sessions, rôles, gestion des comptes et paramètres de l'agent.

Variables d'environnement :
- SUPABASE_URL, SUPABASE_ANON_KEY : publiques (le navigateur s'en sert pour se connecter) ;
- SUPABASE_SERVICE_ROLE_KEY : secrète, utilisée uniquement côté serveur (jamais envoyée au navigateur).
Tables attendues : voir supabase/schema.sql.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone


class SupabaseError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _cfg() -> tuple[str, str, str]:
    return (os.environ.get("SUPABASE_URL", "").strip().rstrip("/"),
            os.environ.get("SUPABASE_ANON_KEY", "").strip(),
            os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip())


def configured() -> bool:
    return all(_cfg())


def public_config() -> dict:
    url, anon, _ = _cfg()
    return {"supabase_url": url, "supabase_anon_key": anon}


def _request(method: str, path: str, *, service: bool, token: str | None = None,
             body=None, prefer: str | None = None):
    url, anon, service_key = _cfg()
    key = service_key if service else anon
    req = urllib.request.Request(url + path, method=method,
                                 data=None if body is None else json.dumps(body).encode())
    req.add_header("apikey", key)
    req.add_header("Authorization", f"Bearer {token or key}")
    req.add_header("Content-Type", "application/json")
    if prefer:
        req.add_header("Prefer", prefer)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        try:
            p = json.loads(e.read() or b"{}")
        except ValueError:
            p = {}
        msg = p.get("msg") or p.get("message") or p.get("error_description") or p.get("error") or f"Erreur Supabase ({e.code})"
        raise SupabaseError(e.code, str(msg)) from None
    except (urllib.error.URLError, TimeoutError):
        raise SupabaseError(503, "Supabase injoignable.") from None


# ------------------------------------------------------------- sessions et rôles
def get_user(access_token: str) -> dict:
    """Utilisateur correspondant au jeton de session (vérifié par Supabase Auth)."""
    return _request("GET", "/auth/v1/user", service=False, token=access_token)


def get_role(user_id: str) -> str:
    rows = _request("GET", f"/rest/v1/profiles?id=eq.{user_id}&select=role", service=True) or []
    return rows[0]["role"] if rows else "user"


# ------------------------------------------------------------ gestion des comptes
def list_users() -> list[dict]:
    users = (_request("GET", "/auth/v1/admin/users?per_page=1000", service=True) or {}).get("users", [])
    roles = {r["id"]: r["role"] for r in _request("GET", "/rest/v1/profiles?select=id,role", service=True) or []}
    return sorted(({"id": u["id"], "email": u.get("email"), "role": roles.get(u["id"], "user"),
                    "cree_le": u.get("created_at"), "derniere_connexion": u.get("last_sign_in_at")}
                   for u in users), key=lambda u: (u["email"] or ""))


def _set_role(user_id: str, email: str | None, role: str) -> None:
    _request("POST", "/rest/v1/profiles", service=True, body={"id": user_id, "email": email, "role": role},
             prefer="resolution=merge-duplicates,return=minimal")


def create_user(email: str, password: str, role: str) -> dict:
    u = _request("POST", "/auth/v1/admin/users", service=True,
                 body={"email": email, "password": password, "email_confirm": True})
    _set_role(u["id"], email, role)
    return {"id": u["id"], "email": email, "role": role}


def update_user(user_id: str, *, role: str | None = None, password: str | None = None) -> None:
    if password:
        _request("PUT", f"/auth/v1/admin/users/{user_id}", service=True, body={"password": password})
    if role:
        u = _request("GET", f"/auth/v1/admin/users/{user_id}", service=True)
        _set_role(user_id, u.get("email"), role)


def delete_user(user_id: str) -> None:
    _request("DELETE", f"/auth/v1/admin/users/{user_id}", service=True)


# ---------------------------------------------------------- paramètres de l'agent
def get_settings() -> dict:
    rows = _request("GET", "/rest/v1/agent_settings?id=eq.1&select=settings", service=True) or []
    return rows[0]["settings"] if rows else {}


def save_settings(settings: dict, user_id: str) -> None:
    _request("POST", "/rest/v1/agent_settings", service=True, prefer="resolution=merge-duplicates,return=minimal",
             body={"id": 1, "settings": settings, "updated_by": user_id,
                   "updated_at": datetime.now(timezone.utc).isoformat()})
