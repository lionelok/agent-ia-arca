"""Base de connaissances PDF de l'agent.

Tous les PDF placés sous `base_connaissances/` (sauf les dossiers commençant
par `_` ou `.`) sont indexés au démarrage et à chaque appel de /api/base/recharger.

Deux modes :
- "complet"   : la base est petite (< MAX_FULL_MB et < MAX_FULL_PAGES). Les PDF
                sont envoyés tels quels à Claude (lecture native, y compris des
                PDF scannés) et mis en cache (prompt caching) : chaque question
                profite de toute la base pour un coût réduit.
- "recherche" : la base est trop grosse. Le texte de chaque page est extrait
                et seules les pages les plus pertinentes pour la question sont
                envoyées.
"""
from __future__ import annotations

import base64
import math
import os
import re
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

BASE_DIR = Path(os.environ.get("KB_DIR", Path(__file__).resolve().parent.parent / "base_connaissances"))
MAX_FULL_MB = float(os.environ.get("KB_MAX_FULL_MB", "20"))
MAX_FULL_PAGES = int(os.environ.get("KB_MAX_FULL_PAGES", "450"))
TOP_PAGES = int(os.environ.get("KB_TOP_PAGES", "25"))

_STOP = set(
    "le la les de des du un une et ou en au aux a à est sont pour par sur dans que qui quoi "
    "ce cet cette ces se sa son ses leur leurs il elle ils elles on nous vous je tu ne pas "
    "plus avec sans être avoir fait faire comme mais donc car si quel quelle quels quelles".split()
)


def _norm(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return [t for t in re.findall(r"[a-z0-9]{2,}", text) if t not in _STOP]


@dataclass
class Page:
    doc: str
    number: int
    text: str
    tokens: Counter = field(repr=False, default_factory=Counter)


@dataclass
class Doc:
    path: Path
    rel: str
    size: int
    pages: int
    has_text: bool


class KnowledgeBase:
    def __init__(self, base_dir: Path = BASE_DIR):
        self.base_dir = base_dir
        self.docs: list[Doc] = []
        self.pages: list[Page] = []
        self.errors: list[str] = []
        self._df: Counter = Counter()
        self._lock = threading.Lock()
        self.reload()

    # ------------------------------------------------------------------ index
    def reload(self) -> None:
        docs, pages, errors = [], [], []
        for path in sorted(self.base_dir.rglob("*.pdf")):
            rel_parts = path.relative_to(self.base_dir).parts
            if any(p.startswith(("_", ".")) for p in rel_parts):
                continue  # _modeles/, fichiers cachés : non indexés
            rel = "/".join(rel_parts)
            try:
                reader = PdfReader(str(path))
                texts = [(p.extract_text() or "") for p in reader.pages]
            except Exception as exc:  # PDF corrompu ou chiffré
                errors.append(f"{rel} : illisible ({exc})")
                continue
            has_text = sum(len(t.strip()) for t in texts) / max(1, len(texts)) > 30
            docs.append(Doc(path, rel, path.stat().st_size, len(texts), has_text))
            for i, t in enumerate(texts, start=1):
                if t.strip():
                    pages.append(Page(rel, i, t, Counter(_norm(t))))
        df = Counter()
        for p in pages:
            df.update(set(p.tokens))
        with self._lock:
            self.docs, self.pages, self.errors, self._df = docs, pages, errors, df

    @property
    def total_mb(self) -> float:
        return sum(d.size for d in self.docs) / 1_048_576

    @property
    def total_pages(self) -> int:
        return sum(d.pages for d in self.docs)

    @property
    def mode(self) -> str:
        if not self.docs:
            return "vide"
        if self.total_mb <= MAX_FULL_MB and self.total_pages <= MAX_FULL_PAGES:
            return "complet"
        return "recherche"

    def status(self) -> dict:
        return {
            "dossier": str(self.base_dir),
            "mode": self.mode,
            "nb_documents": len(self.docs),
            "nb_pages": self.total_pages,
            "taille_mo": round(self.total_mb, 2),
            "documents": [
                {
                    "fichier": d.rel,
                    "pages": d.pages,
                    "taille_ko": round(d.size / 1024),
                    "texte_extractible": d.has_text,
                }
                for d in self.docs
            ],
            "erreurs": self.errors,
        }

    # -------------------------------------------------------------- retrieval
    def search(self, query: str, k: int = TOP_PAGES) -> list[Page]:
        q = _norm(query)
        if not q:
            return []
        n = max(1, len(self.pages))
        scored = []
        for p in self.pages:
            length = sum(p.tokens.values()) or 1
            s = 0.0
            for t in set(q):
                tf = p.tokens.get(t, 0)
                if tf:
                    idf = math.log(1 + n / (1 + self._df[t]))
                    s += idf * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * length / 400))
            if s > 0:
                scored.append((s, p))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [p for _, p in scored[:k]]

    # ---------------------------------------------------------- API payloads
    def document_blocks(self, query: str = "", citations: bool = True) -> list[dict]:
        """Blocs `document` à placer dans un message utilisateur."""
        blocks: list[dict] = []
        if self.mode == "complet":
            for d in self.docs:
                data = base64.standard_b64encode(d.path.read_bytes()).decode()
                block = {
                    "type": "document",
                    "source": {"type": "base64", "media_type": "application/pdf", "data": data},
                    "title": d.rel,
                }
                if citations:
                    block["citations"] = {"enabled": True}
                blocks.append(block)
        elif self.mode == "recherche":
            for p in self.search(query):
                block = {
                    "type": "document",
                    "source": {"type": "text", "media_type": "text/plain", "data": p.text},
                    "title": f"{p.doc} — page {p.number}",
                }
                if citations:
                    block["citations"] = {"enabled": True}
                blocks.append(block)
        if blocks:
            blocks[-1]["cache_control"] = {"type": "ephemeral"}
        return blocks
