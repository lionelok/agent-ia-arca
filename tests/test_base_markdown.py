"""Fiches Markdown ajoutées à la base de connaissances depuis l'interface (stockées dans Supabase)."""
import pytest
from fastapi.testclient import TestClient

from app import main, supa
from app.knowledge import KnowledgeBase, sections_markdown

http = TestClient(main.app)
ADMIN = {"id": "a", "email": "a@test.cd", "role": "admin"}
FICHE = "# Délais de déclaration\n\nUn sinistre automobile se déclare sous cinq jours ouvrables.\n"


@pytest.fixture
def base(tmp_path, monkeypatch):
    """Base isolée : un dossier vide, les fiches dans un dict à la place de Supabase."""
    (tmp_path / "06_guides_communiques_faq").mkdir()
    (tmp_path / "_modeles").mkdir()
    fiches = {}
    monkeypatch.setattr(supa, "save_markdown", lambda chemin, contenu, uid: fiches.__setitem__(chemin, contenu))
    monkeypatch.setattr(supa, "delete_markdown", lambda chemin: fiches.pop(chemin, None))
    monkeypatch.setattr(main, "kb", KnowledgeBase(tmp_path, markdown_loader=lambda: list(fiches.items())))
    avant = main.app.dependency_overrides.get(main.utilisateur)
    main.app.dependency_overrides[main.utilisateur] = lambda: ADMIN
    yield fiches
    if avant is None:  # rendre la main aux autres fichiers de tests telle qu'on l'a trouvée
        main.app.dependency_overrides.pop(main.utilisateur, None)
    else:
        main.app.dependency_overrides[main.utilisateur] = avant


def test_ajout_indexation_suppression(base):
    r = http.post("/api/admin/base/markdown", json={"dossier": "06_guides_communiques_faq", "nom": "fiche sinistre.md",
                                                     "contenu": FICHE})
    assert r.status_code == 201
    j = r.json()
    assert j["dossiers"] == ["06_guides_communiques_faq"]  # _modeles non proposé
    assert j["mode"] == "complet" and j["documents"][0]["fichier"] == "06_guides_communiques_faq/fiche sinistre.md"
    assert j["documents"][0]["markdown"] is True
    bloc = main.kb.document_blocks()[0]
    assert bloc["type"] == "input_text" and "cinq jours ouvrables" in bloc["text"]
    assert main.kb.search("delai declaration sinistre")[0].doc == "06_guides_communiques_faq/fiche sinistre.md"

    # même nom : remplacée, pas dupliquée
    http.post("/api/admin/base/markdown", json={"dossier": "06_guides_communiques_faq", "nom": "fiche sinistre.md",
                                                "contenu": "# Nouvelle version\n\nTexte."})
    assert len(main.kb.docs) == 1 and "Nouvelle version" in main.kb.docs[0].contenu

    r = http.delete("/api/admin/base/markdown/06_guides_communiques_faq/fiche%20sinistre.md")
    assert r.status_code == 200 and r.json()["nb_documents"] == 0 and base == {}


@pytest.mark.parametrize("fiche", [
    {"dossier": "_modeles", "nom": "a.md", "contenu": FICHE},
    {"dossier": "../app", "nom": "a.md", "contenu": FICHE},
    {"dossier": "06_guides_communiques_faq", "nom": "a.pdf", "contenu": FICHE},
    {"dossier": "06_guides_communiques_faq", "nom": "../a.md", "contenu": FICHE},
    {"dossier": "06_guides_communiques_faq", "nom": "a.md", "contenu": ""},
    {"dossier": "06_guides_communiques_faq", "nom": "a.md", "contenu": "  \n"},
    {"dossier": "06_guides_communiques_faq", "nom": "a.md", "contenu": "x\x00y"},
    {"dossier": "06_guides_communiques_faq", "nom": "a.md", "contenu": "x" * 1_000_001},
])
def test_validation(base, fiche):
    assert http.post("/api/admin/base/markdown", json=fiche).status_code == 422
    assert base == {}


def test_suppression_chemin_invalide(base):
    assert http.delete("/api/admin/base/markdown/_modeles/a.md").status_code == 422


def test_reserve_aux_administrateurs(base):
    main.app.dependency_overrides[main.utilisateur] = lambda: {**ADMIN, "role": "public"}
    r = http.post("/api/admin/base/markdown", json={"dossier": "06_guides_communiques_faq", "nom": "a.md", "contenu": FICHE})
    assert r.status_code == 403 and base == {}


def test_supabase_indisponible_garde_les_pdf(tmp_path):
    def panne():
        raise supa.SupabaseError(503, "Supabase injoignable.")
    kb = KnowledgeBase(tmp_path, markdown_loader=panne)
    assert kb.docs == [] and "Fiches Markdown indisponibles" in kb.errors[0]


def test_mode_recherche_cite_des_sections(tmp_path, monkeypatch):
    monkeypatch.setattr("app.knowledge.MAX_FULL_PAGES", 1)
    longue = "\n\n".join(f"## Article {i}\n\n" + "Texte du contrat d'assurance. " * 60 for i in range(6))
    kb = KnowledgeBase(tmp_path, markdown_loader=lambda: [("06_x/longue.md", longue + "\n\n## Fin\n\nla franchise maritime")])
    assert kb.mode == "recherche" and kb.docs[0].pages > 1
    bloc = kb.document_blocks("franchise maritime")[0]
    assert bloc["text"].startswith("[Document : 06_x/longue.md — section ")


def test_sections_coupees_aux_titres():
    texte = "# A\n\n" + "a " * 900 + "\n\n# B\n\n" + "b " * 900
    s = sections_markdown(texte)
    assert len(s) == 2 and s[1].startswith("# B")
    assert all(len(x) <= 3000 for x in sections_markdown("z" * 7000))
