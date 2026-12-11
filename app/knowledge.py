"""Base de connaissances de l'agent : PDF et fiches Markdown.

Tous les PDF placés sous `base_connaissances/` (sauf les dossiers commençant
par `_` ou `.`) sont indexés au démarrage et à chaque appel de /api/base/recharger.
Les fiches Markdown (.md) sont chargées depuis l'interface (onglet Base de connaissances)
et stockées dans Supabase : `markdown_loader` les fournit, `reload_markdown()` les réindexe
sans relire les PDF.

Extraire le texte des PDF prend plus d'une minute : `_index_pdf.json` (généré par
`scripts/indexer_pdf.py` et livré avec le code) le garde par fichier ; un PDF absent
de l'index ou modifié depuis est relu au démarrage.

Deux modes :
- "complet"   : la base est petite (< MAX_FULL_MB et < MAX_FULL_PAGES). Les PDF
                sont envoyés tels quels au modèle (lecture native, y compris des
                PDF scannés) ; OpenAI met le préfixe en cache automatiquement : chaque question
                profite de toute la base pour un coût réduit.
- "recherche" : la base est trop grosse. Le texte de chaque page est extrait
                et seules les pages les plus pertinentes pour la question sont
                envoyées.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from pypdf import PdfReader

BASE_DIR = Path(os.environ.get("KB_DIR", Path(__file__).resolve().parent.parent / "base_connaissances"))
INDEX_PDF = "_index_pdf.json"  # dans base_dir
# Au-delà de ~60 pages, envoyer toute la base à chaque question coûte 30 à 40 s : on passe en mode « recherche ».
MAX_FULL_MB = float(os.environ.get("KB_MAX_FULL_MB", "2"))
MAX_FULL_PAGES = int(os.environ.get("KB_MAX_FULL_PAGES", "60"))
TOP_PAGES = int(os.environ.get("KB_TOP_PAGES", "25"))
# Une fiche Markdown est découpée en sections d'environ cette taille (≈ une page de PDF).
MD_SECTION_CHARS = 3000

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
    path: Path | None
    rel: str
    size: int
    pages: int
    has_text: bool
    contenu: str | None = field(default=None, repr=False)  # fiches Markdown : texte stocké dans Supabase

    @property
    def markdown(self) -> bool:
        return self.contenu is not None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pdf_indexables(base_dir: Path) -> list[tuple[str, Path]]:
    """PDF à indexer, hors dossiers `_…` et fichiers cachés : [(chemin relatif, chemin)]."""
    out = []
    for path in sorted(base_dir.rglob("*.pdf")):
        rel_parts = path.relative_to(base_dir).parts
        if not any(p.startswith(("_", ".")) for p in rel_parts):
            out.append(("/".join(rel_parts), path))
    return out


def extraire_pdf(path: Path) -> list[str]:
    return [(p.extract_text() or "") for p in PdfReader(str(path)).pages]


def lire_index_pdf(base_dir: Path) -> dict:
    try:
        return json.loads((base_dir / INDEX_PDF).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def construire_index_pdf(base_dir: Path) -> dict:
    """{chemin relatif: {sha256, pages: [texte]}} ; les PDF illisibles sont omis (erreur au démarrage)."""
    ancien, index = lire_index_pdf(base_dir), {}
    for rel, path in pdf_indexables(base_dir):
        sha = _sha256(path)
        if ancien.get(rel, {}).get("sha256") == sha:
            index[rel] = ancien[rel]
            continue
        try:
            index[rel] = {"sha256": sha, "pages": extraire_pdf(path)}
        except Exception:
            pass
    return index


def sections_markdown(text: str, max_chars: int = MD_SECTION_CHARS) -> list[str]:
    """Découpe une fiche en sections : à chaque titre si possible, sinon entre paragraphes."""
    blocs, courant = [], ""
    for para in re.split(r"\n\s*\n", text.strip()):
        titre = para.lstrip().startswith("#")
        if courant and (len(courant) + len(para) > max_chars or (titre and len(courant) > max_chars // 3)):
            blocs.append(courant)
            courant = ""
        while len(para) > max_chars:  # paragraphe géant : coupé net
            blocs.append((courant + "\n\n" + para[:max_chars]).strip())
            courant, para = "", para[max_chars:]
        courant = (courant + "\n\n" + para).strip()
    if courant:
        blocs.append(courant)
    return blocs


class KnowledgeBase:
    def __init__(self, base_dir: Path = BASE_DIR,
                 markdown_loader: Callable[[], list[tuple[str, str]]] | None = None):
        self.base_dir = base_dir
        self.markdown_loader = markdown_loader  # -> [(chemin, contenu)], ex. depuis Supabase
        self.docs: list[Doc] = []
        self.pages: list[Page] = []
        self.errors: list[str] = []
        self._df: Counter = Counter()
        self._lock = threading.Lock()
        self._pdf: tuple[list[Doc], list[Page], list[str]] = ([], [], [])
        self._md: tuple[list[Doc], list[Page], list[str]] = ([], [], [])
        self.reload()

    # ------------------------------------------------------------------ index
    def reload(self) -> None:
        self._pdf = self._load_pdf()
        self._md = self._load_markdown()
        self._publish()

    def reload_markdown(self) -> None:
        """Après l'ajout ou la suppression d'une fiche : les PDF (longs à relire) ne sont pas réindexés."""
        self._md = self._load_markdown()
        self._publish()

    def dossiers(self) -> list[str]:
        """Sous-dossiers indexés, proposés pour ranger une fiche Markdown."""
        return sorted(d.name for d in self.base_dir.iterdir()
                      if d.is_dir() and not d.name.startswith(("_", "."))) if self.base_dir.is_dir() else []

    def _load_markdown(self) -> tuple[list[Doc], list[Page], list[str]]:
        if self.markdown_loader is None:
            return [], [], []
        try:
            fiches = self.markdown_loader()
        except Exception as exc:  # Supabase injoignable : les PDF restent disponibles
            return [], [], [f"Fiches Markdown indisponibles ({exc})"]
        docs, pages = [], []
        for rel, contenu in sorted(fiches):
            sections = sections_markdown(contenu)
            docs.append(Doc(None, rel, len(contenu.encode()), len(sections), True, contenu))
            pages += [Page(rel, i, t, Counter(_norm(t))) for i, t in enumerate(sections, start=1)]
        return docs, pages, []

    def _publish(self) -> None:
        docs, pages, errors = (a + b for a, b in zip(self._pdf, self._md))
        df = Counter()
        for p in pages:
            df.update(set(p.tokens))
        with self._lock:
            self.docs, self.pages, self.errors, self._df = docs, pages, errors, df

    def _load_pdf(self) -> tuple[list[Doc], list[Page], list[str]]:
        docs, pages, errors = [], [], []
        index = lire_index_pdf(self.base_dir)
        for rel, path in pdf_indexables(self.base_dir):  # _modeles/, fichiers cachés : non indexés
            entree = index.get(rel)
            try:
                if entree and entree.get("sha256") == _sha256(path):
                    texts = entree["pages"]
                else:
                    texts = extraire_pdf(path)
            except Exception as exc:  # PDF corrompu ou chiffré
                errors.append(f"{rel} : illisible ({exc})")
                continue
            has_text = sum(len(t.strip()) for t in texts) / max(1, len(texts)) > 30
            docs.append(Doc(path, rel, path.stat().st_size, len(texts), has_text))
            for i, t in enumerate(texts, start=1):
                if t.strip():
                    pages.append(Page(rel, i, t, Counter(_norm(t))))
        return docs, pages, errors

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
            "dossiers": self.dossiers(),
            "nb_documents": len(self.docs),
            "nb_pages": self.total_pages,
            "taille_mo": round(self.total_mb, 2),
            "documents": [
                {
                    "fichier": d.rel,
                    "pages": d.pages,
                    "taille_ko": round(d.size / 1024),
                    "texte_extractible": d.has_text,
                    "markdown": d.markdown,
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
    def document_blocks(self, query: str = "") -> list[dict]:
        """Parties `input_file` / `input_text` (API Responses d'OpenAI) à placer dans un message utilisateur."""
        blocks: list[dict] = []
        if self.mode == "complet":
            for d in self.docs:
                if d.markdown:
                    blocks.append({"type": "input_text", "text": f"[Document : {d.rel}]\n{d.contenu}"})
                    continue
                data = base64.standard_b64encode(d.path.read_bytes()).decode()
                blocks.append({
                    "type": "input_file",
                    "filename": d.rel.replace("/", "__"),
                    "file_data": "data:application/pdf;base64," + data,
                })
        elif self.mode == "recherche":
            md = {d.rel for d in self.docs if d.markdown}
            for p in self.search(query):
                unite = "section" if p.doc in md else "page"
                blocks.append({"type": "input_text", "text": f"[Document : {p.doc} — {unite} {p.number}]\n{p.text}"})
        return blocks
