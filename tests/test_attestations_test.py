"""Attestations de test gérées depuis l'onglet Administration (vérification QR, mode test)."""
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

    def add(a):
        if a["reference"] in rows:
            raise supa.SupabaseError(409, 'duplicate key value violates unique constraint "attestations_reference_pkey"')
        rows[a["reference"]] = a
        return a

    monkeypatch.setattr(supa, "list_test_attestations", lambda: list(rows.values()))
    monkeypatch.setattr(supa, "add_test_attestation", add)
    monkeypatch.setattr(supa, "delete_test_attestation", lambda ref: rows.pop(ref, None))
    yield rows
    main.app.dependency_overrides[main.utilisateur] = lambda: ADMIN


def test_ajout_liste_suppression(table):
    r = http.post("/api/admin/attestations-test", json={"reference": "RC-2026/000145", "assureur": "SONAS SA",
                                                         "numero_agrement": "12007", "date_debut": "2026-01-01",
                                                         "date_fin": "2026-12-31", "souscripteur": ""})
    assert r.status_code == 201
    assert table["RC-2026/000145"] == {"reference": "RC-2026/000145", "assureur": "SONAS SA", "numero_agrement": "12007",
                                       "date_debut": "2026-01-01", "date_fin": "2026-12-31"}  # champs vides non envoyés
    assert [a["reference"] for a in http.get("/api/admin/attestations-test").json()] == ["RC-2026/000145"]
    doublon = http.post("/api/admin/attestations-test", json={"reference": "RC-2026/000145"})
    assert doublon.status_code == 409 and doublon.json()["detail"] == "Cette référence existe déjà."
    assert http.delete("/api/admin/attestations-test/RC-2026%2F000145").status_code == 200
    assert table == {}


@pytest.mark.parametrize("champ", [
    {"reference": "x'; drop table"}, {"reference": "ab"}, {"reference": "A" * 70},
    {"reference": "REF-1", "image_url": "http://pas-https.cd/a.png"}, {"reference": "REF-1", "image_url": "javascript:alert(1)"},
    {"reference": "REF-1", "date_fin": "32/13/2026"}, {"reference": "REF-1", "date_debut": "2026-12-31", "date_fin": "2026-01-01"},
])
def test_validation(champ):
    assert http.post("/api/admin/attestations-test", json=champ).status_code == 422


def test_qr_telechargeable_et_scannable():
    r = http.get("/api/admin/attestations-test-qr/RC-2026%2F000145")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert 'filename="qr-RC-2026_000145.png"' in r.headers["content-disposition"]
    texte = zxingcpp.read_barcodes(Image.open(BytesIO(r.content)))[0].text
    assert qr.extract_reference(texte) == "RC-2026/000145"  # le scan retrouvera bien la référence
    assert http.get("/api/admin/attestations-test-qr/x';drop").status_code == 422


def test_reserve_aux_admins():
    main.app.dependency_overrides[main.utilisateur] = lambda: {**ADMIN, "role": "public"}
    assert http.get("/api/admin/attestations-test").status_code == 403
    assert http.post("/api/admin/attestations-test", json={"reference": "REF-1"}).status_code == 403
    assert http.delete("/api/admin/attestations-test/REF-1").status_code == 403
    assert http.get("/api/admin/attestations-test-qr/REF-1").status_code == 403


def test_requetes_supabase(monkeypatch):
    appels = []
    monkeypatch.undo()
    monkeypatch.setattr(supa, "_request", lambda m, path, **kw: appels.append((m, path, kw.get("prefer"))) or [{"reference": "R-1"}])
    supa.add_test_attestation({"reference": "R-1"})
    supa.delete_test_attestation("RC-2026/000145")
    supa.list_test_attestations()
    assert appels[0] == ("POST", "/rest/v1/attestations_reference", "return=representation")
    assert appels[1][:2] == ("DELETE", "/rest/v1/attestations_reference?reference=eq.RC-2026%2F000145")
    assert appels[2][1].startswith("/rest/v1/attestations_reference?select=*&order=created_at.desc")
