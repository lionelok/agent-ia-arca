"""Factures de test gérées depuis l'onglet Administration (vérification QR, mode test)."""
from io import BytesIO

import pytest
import zxingcpp
from fastapi.testclient import TestClient
from PIL import Image

from app import main, qr, supa

http = TestClient(main.app)
ADMIN = {"id": "a", "email": "a@test.cd", "role": "admin"}


@pytest.fixture(autouse=True)
def table(monkeypatch):
    main.app.dependency_overrides[main.utilisateur] = lambda: ADMIN
    rows = {}

    def add(f):
        if f["reference"] in rows:
            raise supa.SupabaseError(409, 'duplicate key value violates unique constraint "factures_reference_pkey"')
        rows[f["reference"]] = f
        return f

    monkeypatch.setattr(supa, "list_test_invoices", lambda: list(rows.values()))
    monkeypatch.setattr(supa, "add_test_invoice", add)
    monkeypatch.setattr(supa, "delete_test_invoice", lambda ref: rows.pop(ref, None))
    yield rows
    main.app.dependency_overrides[main.utilisateur] = lambda: ADMIN


def test_ajout_liste_suppression(table):
    r = http.post("/api/admin/factures-test", json={"reference": "FN-2026/000145", "emetteur": "Société X",
                                                     "total_ttc": 250000, "devise": "CDF", "date_emission": "2026-11-20",
                                                     "client": ""})
    assert r.status_code == 201
    assert table["FN-2026/000145"] == {"reference": "FN-2026/000145", "emetteur": "Société X", "total_ttc": 250000.0,
                                       "devise": "CDF", "date_emission": "2026-11-20"}  # champs vides non envoyés
    assert [f["reference"] for f in http.get("/api/admin/factures-test").json()] == ["FN-2026/000145"]
    doublon = http.post("/api/admin/factures-test", json={"reference": "FN-2026/000145"})
    assert doublon.status_code == 409 and doublon.json()["detail"] == "Cette référence existe déjà."
    assert http.delete("/api/admin/factures-test/FN-2026%2F000145").status_code == 200
    assert table == {}


@pytest.mark.parametrize("champ", [
    {"reference": "x'; drop table"}, {"reference": "ab"}, {"reference": "A" * 70},
    {"reference": "REF-1", "image_url": "http://pas-https.cd/f.png"}, {"reference": "REF-1", "image_url": "javascript:alert(1)"},
    {"reference": "REF-1", "total_ttc": -5}, {"reference": "REF-1", "date_emission": "32/13/2026"},
])
def test_validation(champ):
    assert http.post("/api/admin/factures-test", json=champ).status_code == 422


def test_qr_telechargeable_et_scannable():
    r = http.get("/api/admin/factures-test-qr/FN-2026%2F000145")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert 'filename="qr-FN-2026_000145.png"' in r.headers["content-disposition"]
    texte = zxingcpp.read_barcodes(Image.open(BytesIO(r.content)))[0].text
    assert qr.extract_reference(texte) == "FN-2026/000145"  # le scan retrouvera bien la référence
    assert http.get("/api/admin/factures-test-qr/x';drop").status_code == 422


def test_reserve_aux_admins():
    main.app.dependency_overrides[main.utilisateur] = lambda: {**ADMIN, "role": "public"}
    assert http.get("/api/admin/factures-test").status_code == 403
    assert http.post("/api/admin/factures-test", json={"reference": "REF-1"}).status_code == 403
    assert http.delete("/api/admin/factures-test/REF-1").status_code == 403
    assert http.get("/api/admin/factures-test-qr/REF-1").status_code == 403


def test_requetes_supabase(monkeypatch):
    appels = []
    monkeypatch.undo()
    monkeypatch.setattr(supa, "_request", lambda m, path, **kw: appels.append((m, path, kw.get("prefer"))) or [{"reference": "R-1"}])
    supa.add_test_invoice({"reference": "R-1"})
    supa.delete_test_invoice("FN-2026/000145")
    supa.list_test_invoices()
    assert appels[0] == ("POST", "/rest/v1/factures_reference", "return=representation")
    assert appels[1][:2] == ("DELETE", "/rest/v1/factures_reference?reference=eq.FN-2026%2F000145")
    assert appels[2][1].startswith("/rest/v1/factures_reference?select=*&order=created_at.desc")
