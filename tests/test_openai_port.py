"""Tests hors ligne du portage OpenAI : le client est remplacé par un faux."""
import json
import os
from types import SimpleNamespace as NS

os.environ.setdefault("OPENAI_API_KEY", "sk-test")
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app import qr  # noqa: E402

qr.REF_FILE = qr.REF_DIR / "references.exemple.json"  # le registre réel est local et non versionné

FACTURE = {
    "est_une_facture": True, "type_document": "facture", "numero_facture": "F1", "date_emission": "2026-11-01",
    "devise": "CDF", "emetteur": {"nom": "A", "nif": None, "rccm": None, "adresse": None},
    "client": {"nom": "B", "nif": None, "rccm": None, "adresse": None},
    "lignes": [{"designation": "x", "quantite": 2, "prix_unitaire_ht": 10, "taux_tva": 16, "montant_ht": 25}],
    "total_ht": 25, "total_tva": 4, "total_ttc": 29,
    "securite": {"code_def_mcf": None, "qr_code_present": False, "compteur": None,
                 "date_heure_signature": None, "autres_mentions": []},
    "analyse": [{"point": "DEF", "statut": "non_conforme", "explication": "absent", "reference": None}],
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
        cite = NS(type="url_citation", url="https://dgi.gouv.cd/tva", title="TVA - DGI")
        msg = NS(type="message", content=[NS(type="output_text", annotations=[cite])])
        return NS(output=[NS(type="web_search_call"), msg],
                  usage=NS(input_tokens=10, output_tokens=2, input_tokens_details=NS(cached_tokens=4)))


calls = {}


def fake_stream(**kw):
    calls["stream"] = kw
    return FakeStream(**kw)


def fake_create(**kw):
    calls["create"] = kw
    return NS(output_text=json.dumps(FACTURE), status="completed")


main.client = NS(responses=NS(stream=fake_stream, create=fake_create))
http = TestClient(main.app)
ADMIN_TEST = {"id": "00000000-0000-0000-0000-000000000001", "email": "admin@test.cd", "role": "admin"}
main.app.dependency_overrides[main.utilisateur] = lambda: ADMIN_TEST  # authentification testée dans test_auth_admin.py


def test_chat_streams_text_and_usage():
    r = http.post("/api/chat", json={"messages": [{"role": "user", "content": "TVA ?"}]})
    assert "event: delta" in r.text and "Bon" in r.text and '"cache_lu": 4' in r.text
    assert '"url": "https://dgi.gouv.cd/tva"' in r.text
    assert calls["stream"]["tools"][0]["filters"]["allowed_domains"] == ["dgi.gouv.cd"]
    parts = calls["stream"]["input"][0]["content"]
    assert parts[-1] == {"type": "input_text", "text": parts[-1]["text"]}
    assert all(p["type"] in ("input_text", "input_file") for p in parts)


def test_facture_parses_and_recomputes():
    r = http.post("/api/verifier-facture", files={"fichier": ("f.png", b"\x89PNG", "image/png")})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["verdict"] == "NON CONFORME"
    assert any(c["point"] == "Ligne 1 : calcul" for c in j["controles"])  # 2 × 10 ≠ 25
    fmt = calls["create"]["text"]["format"]
    assert fmt["strict"] and '"default"' not in json.dumps(fmt["schema"])


def test_facture_bad_json_is_422():
    main.client.responses.create = lambda **kw: NS(output_text="", status="incomplete")
    r = http.post("/api/verifier-facture", files={"fichier": ("f.png", b"\x89PNG", "image/png")})
    assert r.status_code == 422


def _upload_qr(path):
    with open(path, "rb") as f:
        return http.post("/api/verifier-qr", files={"fichier": (path.split("/")[-1], f, "image/png")})


def test_qr_known_is_certified_with_image():
    j = _upload_qr("factures_certifiees/exemple_qr.png").json()
    assert j["statut"] == "certifiee" and j["mode"] == "simulation"
    assert j["facture"]["numero_facture"] == "EX-2026-0001" and "qr_image" not in j["facture"]
    assert http.get(j["image_url"]).status_code == 200


def test_qr_unknown_and_unreadable():
    assert _upload_qr("exemples/qr_inconnu.png").json()["statut"] == "non_trouvee"
    assert _upload_qr("factures_certifiees/exemple_facture.png").json()["statut"] == "illisible"
    assert http.post("/api/verifier-qr", files={"fichier": ("x.png", b"not an image", "image/png")}).status_code == 415
    assert http.get("/api/factures-certifiees/99/image").status_code == 404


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
        r = http.post("/api/chat", json={"messages": [{"role": "user", "content": "TVA ?"}]})
        assert "event: erreur" in r.text and "OPENAI_API_KEY" in r.text
        assert http.get("/").status_code == 200
    finally:
        main.client = saved
        os.environ["OPENAI_API_KEY"] = "sk-test"
