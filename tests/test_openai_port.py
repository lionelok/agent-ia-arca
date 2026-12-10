"""Tests hors ligne du portage OpenAI : le client est remplacé par un faux."""
import json
import os
from types import SimpleNamespace as NS

os.environ.setdefault("OPENAI_API_KEY", "sk-test")
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402

ATTESTATION = {
    "est_une_attestation": True, "type_document": "certificat d'assurance", "provisoire": False, "branche": "RC automobile",
    "assureur": {"nom": "SONAS", "adresse": "Kinshasa", "numero_agrement": "12001"},  # n° d'ACTIVA : incohérent
    "intermediaire": {"nom": None, "adresse": None, "numero_agrement": None},
    "souscripteur": {"nom": "B", "adresse": "Gombe", "profession": "commerçant"},
    "numero_contrat": "C1", "numero_certificat": None, "date_debut": "2026-01-01", "date_fin": "2099-12-31",
    "vehicule": {"nature": "voiture", "type": "berline", "marque": "Toyota", "immatriculation": "1234AB01", "chassis": None},
    "extension_territoriale": [], "prime": {"montant": 150, "devise": "USD"},
    "securite": {"qr_code_present": True, "hologramme_numero": None, "cachet_signature": True, "autres_mentions": []},
    "analyse": [{"point": "Hologramme", "statut": "a_verifier", "explication": "absent", "reference": None}],
    "synthese": "ok",
}


class FakeStream:
    def __init__(self, **kw):
        self.kw = kw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        yield NS(type="response.output_text.delta", delta="Bon")
        yield NS(type="response.output_text.delta", delta="jour")

    def get_final_response(self):
        cite = NS(type="url_citation", url="https://arca.cd/intermediaires/", title="Intermédiaires - ARCA")
        msg = NS(type="message", content=[NS(type="output_text", annotations=[cite])])
        return NS(output=[NS(type="web_search_call"), msg],
                  usage=NS(input_tokens=10, output_tokens=2, input_tokens_details=NS(cached_tokens=4)))


calls = {}


def fake_stream(**kw):
    calls["stream"] = kw
    return FakeStream(**kw)


def fake_create(**kw):
    calls["create"] = kw
    return NS(output_text=json.dumps(ATTESTATION), status="completed")


main.client = NS(responses=NS(stream=fake_stream, create=fake_create))
http = TestClient(main.app)
ADMIN_TEST = {"id": "00000000-0000-0000-0000-000000000001", "email": "admin@test.cd", "role": "admin"}
main.app.dependency_overrides[main.utilisateur] = lambda: ADMIN_TEST  # authentification testée dans test_auth_admin.py


def _parametres(monkeypatch, **kw):
    p = main.parametres.Parametres(**{**main.parametres.defaults(), **kw})
    monkeypatch.setattr(main.parametres, "current", lambda: p)


def test_chat_streams_text_and_usage(monkeypatch):
    _parametres(monkeypatch, effort_chat="low", recherche_arca=True)
    r = http.post("/api/chat", json={"messages": [{"role": "user", "content": "Courtiers agréés ?"}]})
    assert "event: delta" in r.text and "Bon" in r.text and '"cache_lu": 4' in r.text
    assert '"url": "https://arca.cd/intermediaires/"' in r.text
    assert calls["stream"]["tools"][0]["filters"]["allowed_domains"] == ["arca.cd"]
    parts = calls["stream"]["input"][0]["content"]
    assert parts[-1] == {"type": "input_text", "text": parts[-1]["text"]}
    assert all(p["type"] in ("input_text", "input_file") for p in parts)


def test_chat_effort_minimal_sans_recherche_web(monkeypatch):
    _parametres(monkeypatch, effort_chat="minimal", recherche_arca=True)
    http.post("/api/chat", json={"messages": [{"role": "user", "content": "Courtiers agréés ?"}]})
    assert "tools" not in calls["stream"]


def test_attestation_parsee_et_controlee():
    r = http.post("/api/verifier-attestation", files={"fichier": ("a.png", b"\x89PNG", "image/png")})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["verdict"] == "NON CONFORME"
    points = {c["point"]: c for c in j["controles"]}
    assert points["Mention : Numéro de châssis"]["statut"] == "non_conforme"
    assert points["Agrément ARCA (assureur)"]["statut"] == "non_conforme"  # 12001 = ACTIVA, pas SONAS
    assert points["Validité"]["statut"] == "conforme"
    assert points["Hologramme"]["source"] == "analyse_ia"
    fmt = calls["create"]["text"]["format"]
    assert fmt["strict"] and '"default"' not in json.dumps(fmt["schema"])


def test_attestation_bad_json_is_422():
    main.client.responses.create = lambda **kw: NS(output_text="", status="incomplete")
    r = http.post("/api/verifier-attestation", files={"fichier": ("a.png", b"\x89PNG", "image/png")})
    assert r.status_code == 422
    assert http.post("/api/verifier-attestation", files={"fichier": ("a.txt", b"x", "text/plain")}).status_code == 415


PNG = "data:image/png;base64,iVBORw0KGgo="


def test_chat_photo_becomes_input_image():
    r = http.post("/api/chat", json={"messages": [{"role": "user", "content": "", "images": [PNG]}]})
    assert r.status_code == 200
    parts = calls["stream"]["input"][0]["content"]
    assert {"type": "input_image", "image_url": PNG} in parts
    assert parts[-1]["text"] == "Analyse cette photo."


def test_chat_rejects_bad_or_too_many_photos():
    bad = http.post("/api/chat", json={"messages": [{"role": "user", "content": "x", "images": ["data:text/html;base64,AA=="]}]})
    many = http.post("/api/chat", json={"messages": [{"role": "user", "content": "x", "images": [PNG] * 5}]})
    assert bad.status_code == 400 and many.status_code == 400


def test_app_starts_without_key_and_explains():
    saved, main.client = main.client, None
    try:
        os.environ.pop("OPENAI_API_KEY", None)
        r = http.post("/api/chat", json={"messages": [{"role": "user", "content": "RC auto ?"}]})
        assert "event: erreur" in r.text and "OPENAI_API_KEY" in r.text
        assert http.get("/").status_code == 200
    finally:
        main.client = saved
        os.environ["OPENAI_API_KEY"] = "sk-test"
