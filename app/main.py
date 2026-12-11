"""Assistant ARCA — serveur web (FastAPI).

Lancer :  uvicorn app.main:app --reload   puis ouvrir http://localhost:8000
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
from pathlib import Path

import openai
from openai.lib._pydantic import to_strict_json_schema
import uuid
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import UnidentifiedImageError
from pydantic import BaseModel, Field

from . import faq, parametres, supa, whatsapp
from .attestation import ExtractionAttestation, controles, parse_date, verdict
from .knowledge import KnowledgeBase
from . import qr

log = logging.getLogger("agent_arca")
MAX_UPLOAD_MB = 20
# Site officiel de l'ARCA, consultable par l'assistant (recherche web limitée à ce domaine).
ARCA_WEB_SEARCH = {"type": "web_search", "filters": {"allowed_domains": ["arca.cd"]}}
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}

def _strip_defaults(node):
    """Le mode strict d'OpenAI n'accepte pas le mot-clé `default` dans le schéma."""
    if isinstance(node, dict):
        return {k: _strip_defaults(v) for k, v in node.items() if k != "default"}
    if isinstance(node, list):
        return [_strip_defaults(v) for v in node]
    return node


ATTESTATION_SCHEMA = _strip_defaults(to_strict_json_schema(ExtractionAttestation))

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(title="Assistant ARCA")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


def _fiches_markdown() -> list[tuple[str, str]]:
    return supa.list_markdown() if supa.configured() else []


kb = KnowledgeBase(markdown_loader=_fiches_markdown)
client: openai.OpenAI | None = None


def get_client() -> openai.OpenAI:
    """Créé au premier appel : sans OPENAI_API_KEY, le site démarre quand même et l'erreur s'affiche dans la réponse."""
    global client
    if client is None:
        client = openai.OpenAI()  # lit OPENAI_API_KEY
    return client


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _api_error(exc: Exception) -> str:
    if isinstance(exc, openai.AuthenticationError):
        return "Clé API OpenAI invalide ou absente (variable OPENAI_API_KEY)."
    if isinstance(exc, openai.RateLimitError):
        return "Limite de requêtes atteinte, réessayez dans un instant."
    if isinstance(exc, openai.BadRequestError):
        return f"Requête refusée par l'API : {exc.message}"
    if isinstance(exc, openai.APIStatusError):
        return f"Erreur de l'API ({exc.status_code}). Réessayez plus tard."
    if isinstance(exc, openai.APIConnectionError):
        return "Impossible de joindre l'API OpenAI (réseau)."
    if isinstance(exc, openai.OpenAIError):  # client impossible à créer : clé absente
        return "Clé API OpenAI absente : définissez OPENAI_API_KEY (sur Vercel : Settings → Environment Variables)."
    return f"Erreur inattendue : {exc}"


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


# ------------------------------------------------------------ authentification
def utilisateur(authorization: str | None = Header(None)) -> dict:
    """Compte connecté (jeton Supabase). Sans Supabase configuré, tout est refusé : le site n'est jamais ouvert."""
    if not supa.configured():
        raise HTTPException(503, "Connexion non configurée : définissez SUPABASE_URL, SUPABASE_ANON_KEY "
                                 "et SUPABASE_SERVICE_ROLE_KEY.")
    token = authorization[7:].strip() if authorization and authorization[:7].lower() == "bearer " else ""
    if not token:
        raise HTTPException(401, "Connexion requise.")
    try:
        u = supa.get_user(token)
        profil = supa.get_profile(u["id"])
    except supa.SupabaseError as e:
        if e.status in (401, 403):
            raise HTTPException(401, "Session expirée, reconnectez-vous.")
        log.warning("vérification de session : %s", e.message)
        raise HTTPException(503, "Service de connexion indisponible, réessayez.")
    fin = _fin_blocage(profil["banned_until"]) or _fin_blocage(u.get("banned_until"))
    if fin:
        raise HTTPException(403, "Compte banni. Contactez votre administrateur." if fin.year > datetime.now().year + 50
                            else f"Compte bloqué jusqu'au {fin:%d/%m/%Y à %H:%M} (UTC). Contactez votre administrateur.")
    return {"id": u["id"], "email": u.get("email"), "role": profil["role"]}


def _fin_blocage(valeur: str | None) -> datetime | None:
    """Date de fin de blocage si elle est dans le futur, sinon None."""
    if not valeur:
        return None
    try:
        fin = datetime.fromisoformat(valeur.replace("Z", "+00:00"))
    except ValueError:
        return None
    return fin if fin > datetime.now(timezone.utc) else None


def administrateur(u: dict = Depends(utilisateur)) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Réservé aux administrateurs.")
    return u


CONNECTE = [Depends(utilisateur)]
ADMIN = [Depends(administrateur)]


@app.get("/api/config")
def config_publique():
    """URL et clé publique (anon) de Supabase, pour la connexion depuis le navigateur."""
    return {"auth_configuree": supa.configured(), **supa.public_config(),
            "base": {"documents": len(kb.docs), "pages": kb.total_pages}}  # chiffres affichés sur la page d'accueil


@app.get("/api/moi")
def moi(u: dict = Depends(utilisateur)):
    return u


# ------------------------------------------------------- base de connaissances
@app.get("/api/base", dependencies=CONNECTE)
def base_status():
    return kb.status()


@app.post("/api/base/recharger", dependencies=ADMIN)
def base_reload():
    kb.reload()
    return kb.status()


MAX_MARKDOWN_CHARS = 1_000_000
NOM_MARKDOWN = r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,120}\.(md|markdown)$"


class FicheMarkdown(BaseModel):
    dossier: str = Field(max_length=64)
    nom: str = Field(pattern=NOM_MARKDOWN, description="Nom du fichier, ex. 2026-12-11_fiche_rc-auto.md")
    contenu: str = Field(min_length=1, max_length=MAX_MARKDOWN_CHARS)


def _chemin_markdown(chemin: str) -> str:
    dossier, _, nom = chemin.partition("/")
    if dossier not in kb.dossiers() or not re.fullmatch(NOM_MARKDOWN, nom):
        raise HTTPException(422, "Chemin de fiche invalide.")
    return chemin


@app.post("/api/admin/base/markdown", status_code=201)
def base_ajouter_markdown(f: FicheMarkdown, u: dict = Depends(administrateur)):
    """Ajoute une fiche Markdown à la base (ou remplace celle du même nom dans le même dossier)."""
    if f.dossier not in kb.dossiers():
        raise HTTPException(422, "Dossier inconnu.")
    if "\x00" in f.contenu or not f.contenu.strip():
        raise HTTPException(422, "Fichier vide ou non textuel.")
    try:
        supa.save_markdown(f"{f.dossier}/{f.nom}", f.contenu, u["id"])
    except supa.SupabaseError as e:
        raise _supa_http(e)
    kb.reload_markdown()
    return kb.status()


@app.delete("/api/admin/base/markdown/{chemin:path}", dependencies=ADMIN)
def base_supprimer_markdown(chemin: str):
    try:
        supa.delete_markdown(_chemin_markdown(chemin))
    except supa.SupabaseError as e:
        raise _supa_http(e)
    kb.reload_markdown()
    return kb.status()


@app.get("/api/faq", dependencies=CONNECTE)
def questions_frequentes():
    return faq.charger(kb)


class Avis(BaseModel):
    note: Literal["utile", "pas_utile"]
    question: str = Field("", max_length=4000)
    reponse: str = Field("", max_length=20000)


@app.post("/api/avis", status_code=204)
def avis(a: Avis, u: dict = Depends(utilisateur)):
    """Retour 👍 / 👎 sur une réponse : journalisé côté serveur (pas encore stocké en base)."""
    log.warning("avis %s de %s | question : %s | réponse : %s", a.note, u["id"],
                a.question[:300].replace("\n", " "), a.reponse[:300].replace("\n", " "))


@app.get("/api/regles", dependencies=CONNECTE)
def regles():
    return parametres.current().regles_attestation


# ----------------------------------------------------------------- assistant
class ChatMessage(BaseModel):
    role: str
    content: str = ""
    images: list[str] = []  # photos jointes (data URL), réduites côté navigateur


class ChatRequest(BaseModel):
    messages: list[ChatMessage]


MAX_CHAT_IMAGES = 4
DATA_URL = re.compile(r"data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+")
PHOTO_SEULE = "Analyse cette photo."


def _build_messages(history: list[ChatMessage]) -> list[dict]:
    hist = [m for m in history if m.role in ("user", "assistant") and (m.content or m.images)]
    if not hist or hist[0].role != "user":
        raise HTTPException(400, "La conversation doit commencer par un message utilisateur.")
    if kb.mode == "complet":
        # Base complète en tête de conversation : préfixe stable → mis en cache automatiquement.
        target = 0
        docs = kb.document_blocks()
    else:
        target = max(i for i, m in enumerate(hist) if m.role == "user")
        docs = kb.document_blocks(query=hist[target].content or PHOTO_SEULE)
    msgs = []
    for i, m in enumerate(hist):
        if m.role == "assistant":
            msgs.append({"role": "assistant", "content": m.content})
            continue
        if len(m.images) > MAX_CHAT_IMAGES:
            raise HTTPException(400, f"{MAX_CHAT_IMAGES} photos maximum par message.")
        parts = []
        if i == target:
            parts += docs or [{"type": "input_text", "text": "[Base de connaissances vide]"}]
        for url in m.images:
            if len(url) > MAX_UPLOAD_MB * 1_400_000 or not DATA_URL.fullmatch(url):
                raise HTTPException(400, "Photo invalide ou trop volumineuse (PNG, JPEG, WEBP).")
            parts.append({"type": "input_image", "image_url": url})
        parts.append({"type": "input_text", "text": m.content or PHOTO_SEULE})
        msgs.append({"role": "user", "content": parts})
    return msgs


def repondre(messages: list[dict], consignes_canal: str = "") -> str:
    """Réponse complète (sans streaming) pour les canaux de messagerie."""
    p = parametres.current()
    outils = {"tools": [ARCA_WEB_SEARCH]} if p.recherche_arca and p.effort_chat != "minimal" else {}
    resp = get_client().responses.create(model=p.model, max_output_tokens=16000,
                                         instructions=p.instructions_chat + consignes_canal,
                                         reasoning={"effort": p.effort_chat}, input=messages, **outils)
    return resp.output_text.strip() or "La demande n'a pas pu être traitée. Reformulez la question."


@app.post("/api/chat", dependencies=CONNECTE)
def chat(req: ChatRequest):
    messages = _build_messages(req.messages)
    p = parametres.current()
    # OpenAI refuse la recherche web avec l'effort « minimal ».
    outils = {"tools": [ARCA_WEB_SEARCH]} if p.recherche_arca and p.effort_chat != "minimal" else {}

    def gen():
        try:
            refus = False
            with get_client().responses.stream(
                model=p.model,
                max_output_tokens=16000,
                instructions=p.instructions_chat,
                reasoning={"effort": p.effort_chat},
                input=messages,
                **outils,
            ) as stream:
                for event in stream:
                    if event.type == "response.output_text.delta":
                        yield _sse("delta", event.delta)
                    elif event.type == "response.refusal.delta":
                        refus = True
                final = stream.get_final_response()
            if refus:
                yield _sse("delta", "\n\n_La demande n'a pas pu être traitée. Reformulez la question._")
            # Les PDF sont cités dans le texte (cf. SYSTEM_CHAT) ; les pages de arca.cd arrivent en annotations.
            sources = [
                {"document": a.title or a.url, "url": a.url, "page": None, "extrait": ""}
                for item in final.output if item.type == "message"
                for part in item.content if part.type == "output_text"
                for a in part.annotations if a.type == "url_citation"
            ]
            u = final.usage
            yield _sse("fin", {
                "sources": sources,
                "usage": {
                    "entree": u.input_tokens if u else 0,
                    "cache_lu": u.input_tokens_details.cached_tokens if u else 0,
                    "cache_ecrit": 0,
                    "sortie": u.output_tokens if u else 0,
                },
            })
        except Exception as exc:  # noqa: BLE001
            log.exception("chat")
            yield _sse("erreur", _api_error(exc))

    return StreamingResponse(gen(), media_type="text/event-stream")


# ------------------------------------------------------------------ WhatsApp
CONSIGNES_WHATSAPP = """

Canal : WhatsApp. Réponds en 1 500 caractères au plus, sans tableau ni titre, en paragraphes courts \
ou listes à puces. Cite les textes par leur nom et article. Pour un contrôle d'attestation, invite \
l'utilisateur à envoyer le PDF ou une photo nette du QR code."""
AIDE_WHATSAPP = ("Je suis l'assistant de l'ARCA. Posez votre question sur l'assurance en RDC, "
                 "envoyez la photo du QR code d'une attestation pour la vérifier, ou le PDF de l'attestation "
                 "pour un contrôle complet.")


@app.get("/webhook/whatsapp")
def whatsapp_verification(request: Request):
    """Abonnement du webhook : Meta renvoie le jeton choisi et attend le challenge en retour."""
    q = request.query_params
    if q.get("hub.mode") != "subscribe" or not whatsapp.verify_token_ok(q.get("hub.verify_token")):
        raise HTTPException(403, "Jeton de vérification invalide.")
    return PlainTextResponse(q.get("hub.challenge", ""))


@app.post("/webhook/whatsapp")
async def whatsapp_notification(request: Request, taches: BackgroundTasks):
    body = await request.body()
    if not whatsapp.signature_ok(body, request.headers.get("x-hub-signature-256")):
        raise HTTPException(403, "Signature invalide.")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400, "JSON invalide.")
    # Réponse 200 immédiate : sans elle, Meta renvoie la notification. Le traitement suit en tâche de fond.
    for msg in whatsapp.messages_entrants(payload):
        taches.add_task(traiter_whatsapp, msg)
    return {"ok": True}


def traiter_whatsapp(msg: dict) -> None:
    numero = msg["de"]
    if not whatsapp.autorise(numero):
        log.info("whatsapp : numéro non autorisé %s", numero)
        return
    try:
        debut_jour = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        if supa.wa_compter_depuis(numero, debut_jour) >= whatsapp.quota_jour():
            if supa.wa_enregistrer(numero, "user", msg["texte"] or f"[{msg['type']}]", msg["id"]):
                whatsapp.envoyer_texte(numero, "Limite quotidienne de questions atteinte. Réessayez demain.")
            return
        if not supa.wa_enregistrer(numero, "user", msg["texte"] or f"[{msg['type']}]", msg["id"]):
            return  # notification déjà traitée
        try:
            whatsapp.marquer_lu(msg["id"])
        except whatsapp.WhatsAppError as e:
            log.warning("whatsapp : accusé de lecture : %s", e)
        reponse = _reponse_whatsapp(msg)
    except Exception:  # noqa: BLE001
        log.exception("whatsapp : traitement")
        reponse = "Un problème technique empêche de répondre pour l'instant. Réessayez dans quelques minutes."
    try:
        whatsapp.envoyer_texte(numero, reponse)
        supa.wa_enregistrer(numero, "assistant", reponse)
    except (whatsapp.WhatsAppError, supa.SupabaseError):
        log.exception("whatsapp : envoi de la réponse")


def _reponse_whatsapp(msg: dict) -> str:
    if msg["type"] not in ("text", "image", "document"):
        return "Je traite les messages écrits, les photos et les PDF. " + AIDE_WHATSAPP
    images = []
    if msg["media"]:
        data, ctype = whatsapp.telecharger_media(msg["media"]["id"])
        ctype = (msg["media"]["mime"] or ctype).split(";")[0].lower()
        if ctype == "application/pdf":
            return _texte_attestation(analyser_attestation(data, ctype, msg["media"]["nom"]))
        if ctype not in IMAGE_TYPES:
            return "Format non pris en charge : envoyez un PDF ou une photo (JPEG, PNG)."
        res = verifier_qr_image(data, msg["media"]["nom"])
        if res["statut"] != "illisible":  # un QR code a été trouvé : c'est une vérification
            return res["message"] + _details_qr(res)
        images = [f"data:{ctype};base64," + base64.standard_b64encode(data).decode()]
    hist = [ChatMessage(role=r["role"], content=r["contenu"])
            for r in supa.wa_historique(msg["de"], whatsapp.taille_historique() + 1)[:-1]]
    while hist and hist[0].role != "user":
        hist.pop(0)
    hist.append(ChatMessage(role="user", content=msg["texte"], images=images))
    return whatsapp.format_whatsapp(repondre(_build_messages(hist), CONSIGNES_WHATSAPP))


def _details_qr(res: dict) -> str:
    a = res.get("attestation") or {}
    lignes = [f"{k.replace('_', ' ').capitalize()} : {v}" for k, v in a.items() if k != "reference"][:8]
    return ("\n\n" + "\n".join(lignes)) if lignes else ""


def _texte_attestation(r: dict) -> str:
    ext = r["extraction"]
    if not ext["est_une_attestation"]:
        return "Ce document ne semble pas être une attestation d'assurance. " + ext.get("synthese", "")
    t = f"*Contrôle de l'attestation : {r['verdict']}* ({r['score']} % des points conformes)\n\n{ext['synthese']}"
    problemes = [c for c in r["controles"] if c["statut"] != "conforme"]
    if problemes:
        t += "\n\n*Points à revoir :*\n" + "\n".join(
            f"• {c['point']} : {c['explication']}"
            for c in problemes[:8])
    return t + "\n\n_Analyse indicative : en cas de doute, contactez l'assureur ou l'ARCA._"


# -------------------------------------------------- vérification d'attestation
@app.post("/api/verifier-attestation", dependencies=CONNECTE)
async def verifier_attestation(fichier: UploadFile = File(...)):
    return analyser_attestation(await fichier.read(), fichier.content_type, fichier.filename)


def analyser_attestation(data: bytes, content_type: str | None, filename: str) -> dict:
    """Contrôle d'un certificat (PDF ou photo) : extraction par l'IA puis contrôles déterministes."""
    if len(data) > MAX_UPLOAD_MB * 1_048_576:
        raise HTTPException(413, f"Fichier trop volumineux (max {MAX_UPLOAD_MB} Mo).")
    ctype = (content_type or "").lower()
    if ctype == "application/pdf" or filename.lower().endswith(".pdf"):
        doc_block = {"type": "input_file", "filename": "attestation_a_verifier.pdf",
                     "file_data": "data:application/pdf;base64," + base64.standard_b64encode(data).decode()}
    elif ctype in IMAGE_TYPES:
        doc_block = {"type": "input_image",
                     "image_url": f"data:{ctype};base64," + base64.standard_b64encode(data).decode()}
    else:
        raise HTTPException(415, "Format accepté : PDF, PNG, JPEG, WEBP.")

    content = kb.document_blocks(query="certificat d'assurance mentions obligatoires véhicule responsabilité civile "
                                       "agrément assureur garantie minimum vignette")
    content += [
        {"type": "input_text", "text": "Ci-dessus : base de connaissances réglementaire. Ci-dessous : le document à contrôler."},
        doc_block,
        {"type": "input_text", "text": f"Date du jour : {date.today().isoformat()}. Contrôle ce document selon tes instructions."},
    ]
    p = parametres.current()
    try:
        resp = get_client().responses.create(
            model=p.model,
            max_output_tokens=16000,
            instructions=p.instructions_attestation,
            reasoning={"effort": p.effort_attestation},
            text={"format": {"type": "json_schema", "name": "extraction_attestation",
                             "schema": ATTESTATION_SCHEMA, "strict": True}},
            input=[{"role": "user", "content": content}],
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("attestation")
        raise HTTPException(502, _api_error(exc))
    try:
        parsed = ExtractionAttestation.model_validate_json(resp.output_text)
    except ValueError:  # refus, réponse tronquée ou JSON invalide
        log.warning("attestation : sortie non exploitable (status=%s)", resp.status)
        raise HTTPException(422, "Le document n'a pas pu être analysé. Essayez un scan ou une photo plus nette.")

    ext = parsed.model_dump()
    auto = controles(ext, p.regles_attestation) if ext["est_une_attestation"] else []
    ia = [{**p, "source": "analyse_ia"} for p in ext.pop("analyse")]
    tous = auto + ia
    return {"fichier": filename, "base_mode": kb.mode, **verdict(tous),
            "extraction": ext, "controles": tous}


# ------------------------------------------------ vérification par QR code
@app.post("/api/verifier-qr", dependencies=CONNECTE)
async def verifier_qr(fichier: UploadFile = File(...)):
    return verifier_qr_image(await fichier.read(), fichier.filename)


def verifier_qr_image(data: bytes, filename: str) -> dict:
    """QR code → numéro de référence → recherche (table Supabase en mode test, API en mode live) → validité."""
    if len(data) > MAX_UPLOAD_MB * 1_048_576:
        raise HTTPException(413, f"Fichier trop volumineux (max {MAX_UPLOAD_MB} Mo).")
    try:
        codes = qr.decode_qr(data)
    except UnidentifiedImageError:
        raise HTTPException(415, "Format accepté : photo ou image PNG, JPEG, WEBP du QR code.")
    p = parametres.current()
    base = {"mode": p.verification_qr_mode, "fichier": filename, "qr": codes[0] if codes else None, "reference": None}
    if not codes:
        return {**base, "statut": "illisible",
                "message": "Aucun QR code lisible sur l'image. Reprenez une photo nette, bien cadrée et éclairée."}
    ref = next((r for r in (qr.extract_reference(c, p.qr_reference_regex) for c in codes) if r), None)
    if not ref:
        return {**base, "statut": "reference_absente",
                "message": "Le QR code a été lu, mais il ne contient pas de numéro de référence reconnu."}
    base["reference"] = ref
    try:
        attestation = qr.verifier_reference(ref, p.verification_qr_mode)
    except qr.VerificationIndisponible as e:
        return {**base, "statut": "indisponible", "message": str(e)}
    ou = "la base de test" if p.verification_qr_mode == "test" else "la base de vérification"
    if not attestation:
        return {**base, "statut": "non_trouvee", "message": f"La référence {ref} n'existe pas dans {ou}."}
    image = attestation.pop("image_url", None)
    details = {k: v for k, v in attestation.items() if k != "created_at" and v not in (None, "")}
    fin = parse_date(attestation.get("date_fin"))
    if fin and fin < date.today():
        statut, message = "expiree", f"La référence {ref} existe dans {ou}, mais la couverture a expiré le {fin:%d/%m/%Y}."
    else:
        statut = "valide"
        message = f"Attestation vérifiée : la référence {ref} existe dans {ou}" + (
            f" et la couverture est valable jusqu'au {fin:%d/%m/%Y}." if fin else ".")
    return {**base, "statut": statut, "message": message, "attestation": details,
            "image_url": image if isinstance(image, str) and image.startswith("https://") else None}


# ------------------------------------------------------------ administration
TRADUCTIONS = {  # messages Supabase les plus courants, affichés aux administrateurs
    "already been registered": "Un compte existe déjà avec cette adresse e-mail.",
    "User not found": "Compte introuvable.",
    "Password should be": "Mot de passe trop faible.",
    "duplicate key": "Cette référence existe déjà.",
    "attestations_reference": "Table attestations_reference absente : exécutez supabase/migration_004_attestations_reference.sql.",
}


def _supa_http(e: supa.SupabaseError) -> HTTPException:
    msg = next((fr for en, fr in TRADUCTIONS.items() if en in e.message), e.message)
    return HTTPException(e.status if 400 <= e.status < 500 else 502, msg)


@app.get("/api/admin/parametres", dependencies=ADMIN)
def admin_parametres():
    return {"valeurs": parametres.current().model_dump(), "defauts": parametres.defaults()}


@app.put("/api/admin/parametres")
def admin_parametres_enregistrer(p: parametres.Parametres, u: dict = Depends(administrateur)):
    try:
        supa.save_settings(p.model_dump(), u["id"])
    except supa.SupabaseError as e:
        raise _supa_http(e)
    parametres.invalidate()
    return parametres.current().model_dump()


Role = Literal["public", "admin"]
Blocage = Literal["24h", "7j", "30j", "banni", "aucun"]
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class NouvelUtilisateur(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=254)
    password: str = Field(min_length=8, max_length=72)
    role: Role = "public"


class ModifUtilisateur(BaseModel):
    role: Role | None = None
    password: str | None = Field(None, min_length=8, max_length=72)
    blocage: Blocage | None = None


@app.get("/api/admin/utilisateurs", dependencies=ADMIN)
def admin_utilisateurs():
    try:
        return supa.list_users()
    except supa.SupabaseError as e:
        raise _supa_http(e)


@app.post("/api/admin/utilisateurs", dependencies=ADMIN, status_code=201)
def admin_creer_utilisateur(n: NouvelUtilisateur):
    try:
        return supa.create_user(n.email.strip().lower(), n.password, n.role)
    except supa.SupabaseError as e:
        raise _supa_http(e)


@app.patch("/api/admin/utilisateurs/{user_id}")
def admin_modifier_utilisateur(user_id: uuid.UUID, m: ModifUtilisateur, u: dict = Depends(administrateur)):
    if str(user_id) == u["id"] and m.role == "public":
        raise HTTPException(400, "Vous ne pouvez pas retirer votre propre rôle d'administrateur.")
    if str(user_id) == u["id"] and m.blocage not in (None, "aucun"):
        raise HTTPException(400, "Vous ne pouvez pas bloquer votre propre compte.")
    try:
        supa.update_user(str(user_id), role=m.role, password=m.password, blocage=m.blocage)
    except supa.SupabaseError as e:
        raise _supa_http(e)
    return {"ok": True}


@app.delete("/api/admin/utilisateurs/{user_id}")
def admin_supprimer_utilisateur(user_id: uuid.UUID, u: dict = Depends(administrateur)):
    if str(user_id) == u["id"]:
        raise HTTPException(400, "Vous ne pouvez pas supprimer votre propre compte.")
    try:
        supa.delete_user(str(user_id))
    except supa.SupabaseError as e:
        raise _supa_http(e)
    return {"ok": True}


# --------------------------------- attestations de test (vérification QR, mode test)
class AttestationTest(BaseModel):
    reference: str = Field(pattern="^" + qr.REFERENCE.pattern + "$", description="Numéro lu dans le QR code")
    numero_contrat: str | None = Field(None, max_length=100)
    assureur: str | None = Field(None, max_length=200)
    numero_agrement: str | None = Field(None, max_length=50)
    souscripteur: str | None = Field(None, max_length=200)
    branche: str | None = Field(None, max_length=100)
    immatriculation: str | None = Field(None, max_length=50)
    date_debut: date | None = None
    date_fin: date | None = None
    image_url: str | None = Field(None, pattern=r"^https://\S+$", max_length=500)


def _reference(reference: str) -> str:
    if not qr.REFERENCE.fullmatch(reference):
        raise HTTPException(422, "Référence invalide.")
    return reference


@app.get("/api/admin/attestations-test", dependencies=ADMIN)
def admin_attestations_test():
    try:
        return supa.list_test_attestations()
    except supa.SupabaseError as e:
        raise _supa_http(e)


@app.post("/api/admin/attestations-test", dependencies=ADMIN, status_code=201)
def admin_ajouter_attestation_test(a: AttestationTest):
    if a.date_debut and a.date_fin and a.date_debut > a.date_fin:
        raise HTTPException(422, "La date de début doit précéder la date de fin.")
    data = {k: v for k, v in a.model_dump(mode="json").items() if v not in (None, "")}
    try:
        return supa.add_test_attestation(data)
    except supa.SupabaseError as e:
        raise _supa_http(e)


@app.delete("/api/admin/attestations-test/{reference:path}", dependencies=ADMIN)
def admin_supprimer_attestation_test(reference: str):
    try:
        supa.delete_test_attestation(_reference(reference))
    except supa.SupabaseError as e:
        raise _supa_http(e)
    return {"ok": True}


@app.get("/api/admin/attestations-test-qr/{reference:path}", dependencies=ADMIN)
def admin_qr_attestation_test(reference: str):
    """QR code à afficher ou imprimer, puis scanner pour tester la vérification."""
    ref = _reference(reference)
    return Response(qr.qr_png(f"CERT:{ref}"), media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="qr-{re.sub(r"[^A-Za-z0-9._-]", "_", ref)}.png"'})
