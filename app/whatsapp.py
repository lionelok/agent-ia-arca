"""WhatsApp (Meta Cloud API) : réception par webhook, envoi des réponses, téléchargement des médias.

Variables d'environnement :
- WHATSAPP_TOKEN : jeton d'accès (utilisateur système Meta Business), secret ;
- WHATSAPP_PHONE_NUMBER_ID : identifiant du numéro d'envoi (WhatsApp → API Setup) ;
- WHATSAPP_VERIFY_TOKEN : chaîne libre, recopiée dans la configuration du webhook chez Meta ;
- WHATSAPP_APP_SECRET : secret de l'application Meta, pour vérifier la signature des notifications ;
- WHATSAPP_NUMEROS_AUTORISES : numéros séparés par des virgules (ex. 243812345678). Vide : ouvert à tous ;
- WHATSAPP_QUOTA_JOUR : messages traités par numéro et par jour (défaut 30) ;
- WHATSAPP_HISTORIQUE : messages précédents repris comme contexte (défaut 10).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import urllib.error
import urllib.request

GRAPH = "https://graph.facebook.com/v23.0"
MAX_TEXTE = 4000  # limite WhatsApp : 4096 caractères par message


class WhatsAppError(Exception):
    pass


def _env(nom: str) -> str:
    return os.environ.get(nom, "").strip()


def configured() -> bool:
    return all(_env(n) for n in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_VERIFY_TOKEN",
                                 "WHATSAPP_APP_SECRET"))


def verify_token_ok(token: str | None) -> bool:
    attendu = _env("WHATSAPP_VERIFY_TOKEN")
    return bool(attendu) and hmac.compare_digest(attendu, token or "")


def signature_ok(body: bytes, header: str | None) -> bool:
    """En-tête X-Hub-Signature-256 = sha256=<HMAC du corps brut avec le secret de l'application>."""
    secret = _env("WHATSAPP_APP_SECRET")
    if not secret or not header or not header.startswith("sha256="):
        return False
    attendu = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(attendu, header[7:])


def autorise(numero: str) -> bool:
    liste = {n.strip().lstrip("+") for n in _env("WHATSAPP_NUMEROS_AUTORISES").split(",") if n.strip()}
    return not liste or numero in liste


def quota_jour() -> int:
    return int(_env("WHATSAPP_QUOTA_JOUR") or 30)


def taille_historique() -> int:
    return int(_env("WHATSAPP_HISTORIQUE") or 10)


def messages_entrants(payload: dict) -> list[dict]:
    """Messages reçus dans une notification (les accusés de lecture/livraison sont ignorés)."""
    out = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            for m in (change.get("value") or {}).get("messages") or []:
                msg = {"id": m.get("id"), "de": m.get("from"), "type": m.get("type"), "texte": "", "media": None}
                if m.get("type") == "text":
                    msg["texte"] = (m.get("text") or {}).get("body", "")
                elif m.get("type") in ("image", "document"):
                    media = m.get(m["type"]) or {}
                    msg["texte"] = media.get("caption", "")
                    msg["media"] = {"id": media.get("id"), "mime": media.get("mime_type", ""),
                                    "nom": media.get("filename") or f"{m['type']}"}
                if msg["id"] and msg["de"]:
                    out.append(msg)
    return out


# ------------------------------------------------------------------ appels Graph
def _graph(method: str, url: str, body: dict | None = None, raw: bool = False):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode())
    req.add_header("Authorization", f"Bearer {_env('WHATSAPP_TOKEN')}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
            return (data, r.headers.get("Content-Type", "")) if raw else json.loads(data or b"null")
    except urllib.error.HTTPError as e:
        raise WhatsAppError(f"Graph {e.code} : {e.read()[:300]!r}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise WhatsAppError(f"Graph injoignable : {e}") from None


def _envoyer(body: dict):
    return _graph("POST", f"{GRAPH}/{_env('WHATSAPP_PHONE_NUMBER_ID')}/messages",
                  {"messaging_product": "whatsapp", **body})


def marquer_lu(message_id: str) -> None:
    """Coches bleues + « en train d'écrire… » pendant la préparation de la réponse."""
    _envoyer({"status": "read", "message_id": message_id, "typing_indicator": {"type": "text"}})


def envoyer_texte(numero: str, texte: str) -> None:
    for morceau in decouper(texte):
        _envoyer({"recipient_type": "individual", "to": numero, "type": "text",
                  "text": {"body": morceau, "preview_url": False}})


def telecharger_media(media_id: str) -> tuple[bytes, str]:
    info = _graph("GET", f"{GRAPH}/{media_id}")
    return _graph("GET", info["url"], raw=True)


# ------------------------------------------------------------------ mise en forme
def format_whatsapp(md: str) -> str:
    """Markdown de l'assistant → mise en forme WhatsApp (*gras*, _italique_, liens en clair)."""
    t = re.sub(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", r"*\1*", md, flags=re.M)        # titres → gras
    t = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"*{m[1] or m[2]}*", t)  # gras
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", t)       # liens
    t = re.sub(r"^(\s*)[-*]\s+", r"\1• ", t, flags=re.M)                     # puces
    t = re.sub(r"^\s*\|?\s*:?-{3,}.*$\n?", "", t, flags=re.M)               # séparateurs de tableau
    t = re.sub(r"`{3}\w*\n?", "```", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def decouper(texte: str, n: int = MAX_TEXTE) -> list[str]:
    """Coupe aux paragraphes, puis aux lignes, puis brutalement si une ligne dépasse la limite."""
    morceaux, cur = [], ""
    for bloc in re.split(r"(\n\n|\n)", texte):
        if len(cur) + len(bloc) <= n:
            cur += bloc
            continue
        if cur.strip():
            morceaux.append(cur.strip())
        cur = bloc
        while len(cur) > n:
            morceaux.append(cur[:n])
            cur = cur[n:]
    if cur.strip():
        morceaux.append(cur.strip())
    return morceaux or [""]
