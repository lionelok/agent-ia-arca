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


def _role(r: str | None) -> str:
    # 'user' : ancien nom du rôle public (avant supabase/migration_002_public_blocage.sql)
    return "admin" if r == "admin" else "public"


def get_profile(user_id: str) -> dict:
    """Rôle et date de fin de blocage du compte."""
    try:
        rows = _request("GET", f"/rest/v1/profiles?id=eq.{user_id}&select=role,banned_until", service=True) or []
    except SupabaseError as e:
        if e.status != 400:  # colonne banned_until absente : migration pas encore exécutée
            raise
        rows = _request("GET", f"/rest/v1/profiles?id=eq.{user_id}&select=role", service=True) or []
    row = rows[0] if rows else {}
    return {"role": _role(row.get("role")), "banned_until": row.get("banned_until")}


# ------------------------------------------------------------ gestion des comptes
def list_users() -> list[dict]:
    users = (_request("GET", "/auth/v1/admin/users?per_page=1000", service=True) or {}).get("users", [])
    roles = {r["id"]: _role(r["role"]) for r in _request("GET", "/rest/v1/profiles?select=id,role", service=True) or []}
    return sorted(({"id": u["id"], "email": u.get("email"), "role": roles.get(u["id"], "public"),
                    "cree_le": u.get("created_at"), "derniere_connexion": u.get("last_sign_in_at"),
                    "bloque_jusqu_au": u.get("banned_until")}
                   for u in users), key=lambda u: (u["email"] or ""))


def _set_role(user_id: str, email: str | None, role: str) -> None:
    _request("POST", "/rest/v1/profiles", service=True, body={"id": user_id, "email": email, "role": role},
             prefer="resolution=merge-duplicates,return=minimal")


def create_user(email: str, password: str, role: str) -> dict:
    u = _request("POST", "/auth/v1/admin/users", service=True,
                 body={"email": email, "password": password, "email_confirm": True})
    _set_role(u["id"], email, role)
    return {"id": u["id"], "email": email, "role": role}


# Durées de blocage proposées aux administrateurs (format Supabase ban_duration).
BLOCAGES = {"24h": "24h", "7j": "168h", "30j": "720h", "banni": "876000h", "aucun": "none"}


def update_user(user_id: str, *, role: str | None = None, password: str | None = None,
                blocage: str | None = None) -> None:
    if password:
        _request("PUT", f"/auth/v1/admin/users/{user_id}", service=True, body={"password": password})
    if role:
        u = _request("GET", f"/auth/v1/admin/users/{user_id}", service=True)
        _set_role(user_id, u.get("email"), role)
    if blocage:
        # Supabase refuse alors la connexion et le renouvellement de session ;
        # la copie dans profiles permet au serveur de refuser aussi les sessions encore ouvertes.
        u = _request("PUT", f"/auth/v1/admin/users/{user_id}", service=True,
                     body={"ban_duration": BLOCAGES[blocage]}) or {}
        try:
            _request("PATCH", f"/rest/v1/profiles?id=eq.{user_id}", service=True,
                     body={"banned_until": u.get("banned_until")}, prefer="return=minimal")
        except SupabaseError as e:
            if e.status != 400:  # colonne absente avant la migration : le blocage Supabase suffit
                raise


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


# ---------------------------------------- attestations de référence (QR code, mode test)
def list_test_attestations() -> list[dict]:
    return _request("GET", "/rest/v1/attestations_reference?select=*&order=created_at.desc&limit=1000", service=True) or []


def add_test_attestation(attestation: dict) -> dict:
    rows = _request("POST", "/rest/v1/attestations_reference", service=True, body=attestation,
                    prefer="return=representation")
    return rows[0] if rows else attestation


def delete_test_attestation(reference: str) -> None:
    from urllib.parse import quote
    _request("DELETE", f"/rest/v1/attestations_reference?reference=eq.{quote(reference, safe='')}", service=True)


# ------------------------------------------- fiches Markdown de la base de connaissances
def list_markdown() -> list[tuple[str, str]]:
    rows = _request("GET", "/rest/v1/base_markdown?select=chemin,contenu&order=chemin&limit=1000", service=True) or []
    return [(r["chemin"], r["contenu"]) for r in rows]


def save_markdown(chemin: str, contenu: str, user_id: str) -> None:
    """Ajoute la fiche ou remplace celle qui porte le même chemin."""
    _request("POST", "/rest/v1/base_markdown", service=True, prefer="resolution=merge-duplicates,return=minimal",
             body={"chemin": chemin, "contenu": contenu, "updated_by": user_id,
                   "updated_at": datetime.now(timezone.utc).isoformat()})


def delete_markdown(chemin: str) -> None:
    from urllib.parse import quote
    _request("DELETE", f"/rest/v1/base_markdown?chemin=eq.{quote(chemin, safe='')}", service=True)


# ----------------------------------------------------- conversations WhatsApp
def wa_enregistrer(numero: str, role: str, contenu: str, message_id: str | None = None) -> bool:
    """Ajoute un message. False si message_id est déjà enregistré (Meta renvoie parfois la même notification)."""
    try:
        _request("POST", "/rest/v1/whatsapp_messages", service=True, prefer="return=minimal",
                 body={"numero": numero, "role": role, "contenu": contenu, "message_id": message_id})
    except SupabaseError as e:
        if e.status == 409:
            return False
        raise
    return True


def wa_historique(numero: str, n: int) -> list[dict]:
    """n derniers messages, du plus ancien au plus récent."""
    rows = _request("GET", f"/rest/v1/whatsapp_messages?numero=eq.{numero}&select=role,contenu"
                           f"&order=id.desc&limit={n}", service=True) or []
    return rows[::-1]


def wa_compter_depuis(numero: str, depuis: str) -> int:
    rows = _request("GET", f"/rest/v1/whatsapp_messages?numero=eq.{numero}&role=eq.user"
                           f"&created_at=gte.{depuis}&select=id&limit=1000", service=True) or []
    return len(rows)
