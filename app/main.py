"""Agent Fiscal RDC — serveur web (FastAPI).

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
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import UnidentifiedImageError
from pydantic import BaseModel

from .invoice import ExtractionFacture, controles, load_rules, verdict
from .knowledge import KnowledgeBase
from .qr import decode_qr, find_reference, load_references, ref_file_path
from .prompts import SYSTEM_CHAT, SYSTEM_FACTURE

log = logging.getLogger("agent_fiscal")
MODEL = os.environ.get("OPENAI_MODEL", "gpt-5")
EFFORT_CHAT = os.environ.get("EFFORT_CHAT", "medium")
EFFORT_FACTURE = os.environ.get("EFFORT_FACTURE", "high")
MAX_UPLOAD_MB = 20
# Site officiel de la DGI, consultable par l'assistant (recherche web limitée à ce domaine).
DGI_WEB_SEARCH = {"type": "web_search", "filters": {"allowed_domains": ["dgi.gouv.cd"]}}
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}

def _strip_defaults(node):
    """Le mode strict d'OpenAI n'accepte pas le mot-clé `default` dans le schéma."""
    if isinstance(node, dict):
        return {k: _strip_defaults(v) for k, v in node.items() if k != "default"}
    if isinstance(node, list):
        return [_strip_defaults(v) for v in node]
    return node


FACTURE_SCHEMA = _strip_defaults(to_strict_json_schema(ExtractionFacture))

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(title="Agent Fiscal RDC")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
kb = KnowledgeBase()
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


# ------------------------------------------------------- base de connaissances
@app.get("/api/base")
def base_status():
    return kb.status()


@app.post("/api/base/recharger")
def base_reload():
    kb.reload()
    return kb.status()


@app.get("/api/regles")
def regles():
    return load_rules()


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


@app.post("/api/chat")
def chat(req: ChatRequest):
    messages = _build_messages(req.messages)

    def gen():
        try:
            refus = False
            with get_client().responses.stream(
                model=MODEL,
                max_output_tokens=16000,
                instructions=SYSTEM_CHAT,
                reasoning={"effort": EFFORT_CHAT},
                tools=[DGI_WEB_SEARCH],
                input=messages,
            ) as stream:
                for event in stream:
                    if event.type == "response.output_text.delta":
                        yield _sse("delta", event.delta)
                    elif event.type == "response.refusal.delta":
                        refus = True
                final = stream.get_final_response()
            if refus:
                yield _sse("delta", "\n\n_La demande n'a pas pu être traitée. Reformulez la question._")
            # Les PDF sont cités dans le texte (cf. SYSTEM_CHAT) ; les pages de dgi.gouv.cd arrivent en annotations.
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


# ------------------------------------------------------ vérification facture
@app.post("/api/verifier-facture")
async def verifier_facture(fichier: UploadFile = File(...)):
    data = await fichier.read()
    if len(data) > MAX_UPLOAD_MB * 1_048_576:
        raise HTTPException(413, f"Fichier trop volumineux (max {MAX_UPLOAD_MB} Mo).")
    ctype = (fichier.content_type or "").lower()
    if ctype == "application/pdf" or fichier.filename.lower().endswith(".pdf"):
        facture_block = {"type": "input_file", "filename": "facture_a_verifier.pdf",
                         "file_data": "data:application/pdf;base64," + base64.standard_b64encode(data).decode()}
    elif ctype in IMAGE_TYPES:
        facture_block = {"type": "input_image",
                         "image_url": f"data:{ctype};base64," + base64.standard_b64encode(data).decode()}
    else:
        raise HTTPException(415, "Format accepté : PDF, PNG, JPEG, WEBP.")

    content = kb.document_blocks(query="facture normalisée mentions obligatoires TVA DEF MCF QR code sanctions")
    content += [
        {"type": "input_text", "text": "Ci-dessus : base de connaissances réglementaire. Ci-dessous : la facture à contrôler."},
        facture_block,
        {"type": "input_text", "text": "Contrôle cette facture selon tes instructions."},
    ]
    try:
        resp = get_client().responses.create(
            model=MODEL,
            max_output_tokens=16000,
            instructions=SYSTEM_FACTURE,
            reasoning={"effort": EFFORT_FACTURE},
            text={"format": {"type": "json_schema", "name": "extraction_facture",
                             "schema": FACTURE_SCHEMA, "strict": True}},
            input=[{"role": "user", "content": content}],
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("facture")
        raise HTTPException(502, _api_error(exc))
    try:
        parsed = ExtractionFacture.model_validate_json(resp.output_text)
    except ValueError:  # refus, réponse tronquée ou JSON invalide
        log.warning("facture : sortie non exploitable (status=%s)", resp.status)
        raise HTTPException(422, "La facture n'a pas pu être analysée. Essayez un scan plus net.")

    ext = parsed.model_dump()
    auto = controles(ext) if ext["est_une_facture"] else []
    ia = [{**p, "source": "analyse_ia"} for p in ext.pop("analyse")]
    tous = auto + ia
    return {"fichier": fichier.filename, "base_mode": kb.mode, **verdict(tous),
            "extraction": ext, "controles": tous}


# ------------------------------------------------ vérification par QR code
@app.post("/api/verifier-qr")
async def verifier_qr(fichier: UploadFile = File(...)):
    """SIMULATION : compare le QR code au registre local (l'API DGI n'est pas encore disponible)."""
    data = await fichier.read()
    if len(data) > MAX_UPLOAD_MB * 1_048_576:
        raise HTTPException(413, f"Fichier trop volumineux (max {MAX_UPLOAD_MB} Mo).")
    try:
        codes = decode_qr(data)
    except UnidentifiedImageError:
        raise HTTPException(415, "Format accepté : image PNG, JPEG ou WEBP du QR code.")
    base = {"mode": "simulation", "fichier": fichier.filename, "qr": codes[0] if codes else None}
    if not codes:
        return {**base, "statut": "illisible", "message": "Aucun QR code lisible sur l'image. Reprenez une photo nette et cadrée."}
    ref = find_reference(codes)
    if not ref:
        return {**base, "statut": "non_trouvee",
                "message": "Ce QR code ne figure pas dans le registre des factures certifiées (simulation)."}
    facture = {k: v for k, v in ref.items() if not k.startswith("_") and k not in ("qr", "qr_image", "facture_image")}
    image_url = f"/api/factures-certifiees/{ref['_id']}/image" if ref_file_path(ref.get("facture_image")) else None
    return {**base, "statut": "certifiee", "message": "Facture certifiée (registre de test).",
            "facture": facture, "image_url": image_url}


@app.get("/api/factures-certifiees/{ref_id}/image")
def facture_certifiee_image(ref_id: int):
    refs = load_references()
    path = ref_file_path(refs[ref_id].get("facture_image")) if 0 <= ref_id < len(refs) else None
    if not path:
        raise HTTPException(404, "Image introuvable.")
    return FileResponse(path)
