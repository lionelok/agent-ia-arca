"""Agent Fiscal RDC — serveur web (FastAPI).

Lancer :  uvicorn app.main:app --reload   puis ouvrir http://localhost:8000
"""
from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path

import anthropic
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .invoice import ExtractionFacture, controles, load_rules, verdict
from .knowledge import KnowledgeBase
from .prompts import SYSTEM_CHAT, SYSTEM_FACTURE

log = logging.getLogger("agent_fiscal")
MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
EFFORT_CHAT = os.environ.get("EFFORT_CHAT", "medium")
EFFORT_FACTURE = os.environ.get("EFFORT_FACTURE", "high")
# Repli automatique côté serveur si le modèle décline une requête.
BETAS = ["server-side-fallback-2026-07-01"]
MAX_UPLOAD_MB = 20
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(title="Agent Fiscal RDC")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
kb = KnowledgeBase()
client = anthropic.Anthropic()  # lit ANTHROPIC_API_KEY


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _api_error(exc: Exception) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return "Clé API Anthropic invalide ou absente (variable ANTHROPIC_API_KEY)."
    if isinstance(exc, anthropic.RateLimitError):
        return "Limite de requêtes atteinte, réessayez dans un instant."
    if isinstance(exc, anthropic.BadRequestError):
        return f"Requête refusée par l'API : {exc.message}"
    if isinstance(exc, anthropic.APIStatusError):
        return f"Erreur de l'API ({exc.status_code}). Réessayez plus tard."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Impossible de joindre l'API Anthropic (réseau)."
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
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessage]


def _build_messages(history: list[ChatMessage]) -> list[dict]:
    msgs = [{"role": m.role, "content": m.content} for m in history if m.role in ("user", "assistant") and m.content]
    if not msgs or msgs[0]["role"] != "user":
        raise HTTPException(400, "La conversation doit commencer par un message utilisateur.")
    if kb.mode == "complet":
        # Base complète en tête de conversation : préfixe stable → mis en cache.
        target = 0
        docs = kb.document_blocks(citations=True)
    else:
        target = max(i for i, m in enumerate(msgs) if m["role"] == "user")
        docs = kb.document_blocks(query=msgs[target]["content"], citations=True)
    if docs:
        msgs[target]["content"] = docs + [{"type": "text", "text": msgs[target]["content"]}]
    else:
        msgs[target]["content"] = [{"type": "text", "text": "[Base de connaissances vide]\n\n" + msgs[target]["content"]}]
    return msgs


@app.post("/api/chat")
def chat(req: ChatRequest):
    messages = _build_messages(req.messages)

    def gen():
        try:
            with client.beta.messages.stream(
                model=MODEL,
                max_tokens=16000,
                betas=BETAS,
                fallbacks="default",
                system=SYSTEM_CHAT,
                thinking={"type": "adaptive"},
                output_config={"effort": EFFORT_CHAT},
                messages=messages,
            ) as stream:
                for text in stream.text_stream:
                    yield _sse("delta", text)
                final = stream.get_final_message()
            if final.stop_reason == "refusal":
                yield _sse("delta", "\n\n_La demande n'a pas pu être traitée. Reformulez la question._")
            sources = []
            for block in final.content:
                if block.type == "text" and getattr(block, "citations", None):
                    for c in block.citations:
                        page = getattr(c, "start_page_number", None)
                        sources.append({
                            "document": c.document_title,
                            "page": page,
                            "extrait": (c.cited_text or "")[:400],
                        })
            u = final.usage
            yield _sse("fin", {
                "sources": sources,
                "usage": {
                    "entree": u.input_tokens,
                    "cache_lu": u.cache_read_input_tokens,
                    "cache_ecrit": u.cache_creation_input_tokens,
                    "sortie": u.output_tokens,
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
        facture_block = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                         "data": base64.standard_b64encode(data).decode()}, "title": "Facture à vérifier"}
    elif ctype in IMAGE_TYPES:
        facture_block = {"type": "image", "source": {"type": "base64", "media_type": ctype,
                         "data": base64.standard_b64encode(data).decode()}}
    else:
        raise HTTPException(415, "Format accepté : PDF, PNG, JPEG, WEBP.")

    content = kb.document_blocks(query="facture normalisée mentions obligatoires TVA DEF MCF QR code sanctions",
                                 citations=False)
    content += [
        {"type": "text", "text": "Ci-dessus : base de connaissances réglementaire. Ci-dessous : la facture à contrôler."},
        facture_block,
        {"type": "text", "text": "Contrôle cette facture selon tes instructions."},
    ]
    try:
        resp = client.beta.messages.parse(
            model=MODEL,
            max_tokens=16000,
            betas=BETAS,
            fallbacks="default",
            system=SYSTEM_FACTURE,
            thinking={"type": "adaptive"},
            output_config={"effort": EFFORT_FACTURE},
            output_format=ExtractionFacture,
            messages=[{"role": "user", "content": content}],
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("facture")
        raise HTTPException(502, _api_error(exc))
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise HTTPException(422, "La facture n'a pas pu être analysée. Essayez un scan plus net.")

    ext = resp.parsed_output.model_dump()
    auto = controles(ext) if ext["est_une_facture"] else []
    ia = [{**p, "source": "analyse_ia"} for p in ext.pop("analyse")]
    tous = auto + ia
    return {"fichier": fichier.filename, "base_mode": kb.mode, **verdict(tous),
            "extraction": ext, "controles": tous}
