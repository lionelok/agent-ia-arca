"""Centre FAQ (fiche Markdown « FAQ… ») et retours utile / pas utile."""
import logging

import pytest
from fastapi.testclient import TestClient

from app import faq, main
from app.knowledge import KnowledgeBase

http = TestClient(main.app)


@pytest.fixture(autouse=True)
def connecte():
    avant = main.app.dependency_overrides.get(main.utilisateur)
    main.app.dependency_overrides[main.utilisateur] = lambda: {"id": "u1", "email": "u@test.cd", "role": "public"}
    yield
    if avant is None:
        main.app.dependency_overrides.pop(main.utilisateur, None)
    else:
        main.app.dependency_overrides[main.utilisateur] = avant
FICHE = """# FAQ assurances RDC

Introduction ignorée.

## Assurance automobile
### ★ L'assurance RC auto est-elle obligatoire ?
Oui, pour tout véhicule terrestre à moteur.

### Que faire après un accident ?
Faire un **constat**.

## Réclamations
### Comment saisir l'ARCA ?
Par écrit.
"""


def test_parse():
    cats = faq.parse(FICHE)
    assert [c["nom"] for c in cats] == ["Assurance automobile", "Réclamations"]
    q = cats[0]["questions"]
    assert q[0] == {"question": "L'assurance RC auto est-elle obligatoire ?",
                    "reponse": "Oui, pour tout véhicule terrestre à moteur.", "populaire": True}
    assert q[1]["populaire"] is False and q[1]["reponse"] == "Faire un **constat**."


def test_api_faq_lit_les_fiches_faq(tmp_path, monkeypatch):
    fiches = [("06_x/FAQ_Assurances_RDC.md", FICHE), ("06_x/autre.md", "## Pas une FAQ\n### Q ?\nR")]
    monkeypatch.setattr(main, "kb", KnowledgeBase(tmp_path, markdown_loader=lambda: fiches))
    j = http.get("/api/faq").json()
    assert j["sources"] == ["06_x/FAQ_Assurances_RDC.md"] and len(j["categories"]) == 2


def test_avis_journalise(caplog):
    with caplog.at_level(logging.WARNING, logger="agent_arca"):
        assert http.post("/api/avis", json={"note": "utile", "question": "RC ?", "reponse": "Oui"}).status_code == 204
    assert http.post("/api/avis", json={"note": "bof"}).status_code == 422
    assert "avis utile de u1" in caplog.text
