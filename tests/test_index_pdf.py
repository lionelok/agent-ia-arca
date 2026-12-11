"""Index pré-calculé des PDF : démarrage sans relire les PDF, et index livré à jour."""
import json

from reportlab.pdfgen import canvas

from app import knowledge
from app.knowledge import BASE_DIR, INDEX_PDF, KnowledgeBase, _sha256, construire_index_pdf, pdf_indexables


def _pdf(path, texte):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(path))
    c.drawString(72, 720, texte)
    c.save()


def test_index_evite_la_relecture(tmp_path, monkeypatch):
    _pdf(tmp_path / "01_lois/code.pdf", "assurance automobile obligatoire")
    (tmp_path / INDEX_PDF).write_text(json.dumps(construire_index_pdf(tmp_path)), encoding="utf-8")

    def interdit(path):
        raise AssertionError(f"relu malgré l'index : {path}")

    monkeypatch.setattr(knowledge, "extraire_pdf", interdit)
    kb = KnowledgeBase(tmp_path)
    assert [d.rel for d in kb.docs] == ["01_lois/code.pdf"]
    assert kb.search("automobile")[0].doc == "01_lois/code.pdf"


def test_pdf_modifie_ou_absent_de_l_index_est_relu(tmp_path):
    _pdf(tmp_path / "a.pdf", "ancien texte")
    (tmp_path / INDEX_PDF).write_text(json.dumps(construire_index_pdf(tmp_path)), encoding="utf-8")
    _pdf(tmp_path / "a.pdf", "nouveau texte maritime")
    _pdf(tmp_path / "b.pdf", "fichier ajout incendie")
    kb = KnowledgeBase(tmp_path)
    assert kb.search("maritime")[0].doc == "a.pdf"
    assert kb.search("incendie")[0].doc == "b.pdf"


def test_index_corrompu_ignore(tmp_path):
    _pdf(tmp_path / "a.pdf", "responsabilite civile")
    (tmp_path / INDEX_PDF).write_text("{pas du json", encoding="utf-8")
    assert KnowledgeBase(tmp_path).search("responsabilite")[0].doc == "a.pdf"


def test_index_livre_a_jour():
    """Échoue si un PDF a été ajouté ou modifié sans relancer scripts/indexer_pdf.py."""
    index = json.loads((BASE_DIR / INDEX_PDF).read_text(encoding="utf-8"))
    attendu = {rel: _sha256(path) for rel, path in pdf_indexables(BASE_DIR)}
    assert {rel: e["sha256"] for rel, e in index.items()} == attendu
