"""Régénère base_connaissances/_index_pdf.json (texte extrait des PDF) après l'ajout, la modification
ou la suppression d'un PDF ; à committer avec les PDF. Sans cet index à jour, le démarrage relit
les PDF concernés (plus d'une minute pour toute la base : au-delà du délai d'une fonction Vercel)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.knowledge import BASE_DIR, INDEX_PDF, construire_index_pdf, pdf_indexables  # noqa: E402

index = construire_index_pdf(BASE_DIR)
(BASE_DIR / INDEX_PDF).write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
illisibles = sorted({rel for rel, _ in pdf_indexables(BASE_DIR)} - set(index))
print(f"{len(index)} PDF, {sum(len(e['pages']) for e in index.values())} pages → {BASE_DIR / INDEX_PDF}")
for rel in illisibles:
    print(f"illisible (non indexé) : {rel}")
