"""Vérification par QR code : extraction de la référence, mode test (Supabase) et mode live (API)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from app import main, parametres, qr, supa

http = TestClient(main.app)
FACTURE = {"reference": "EX-2026-0001", "emetteur": "Société Exemple SARL", "total_ttc": 1160000,
           "image_url": "https://exemple.cd/f.png", "created_at": "2026-11-23T10:00:00Z", "client": None}


@pytest.fixture(autouse=True)
def connecte_admin(monkeypatch):
    main.app.dependency_overrides[main.utilisateur] = lambda: {"id": "a", "email": "a@test.cd", "role": "admin"}
    parametres.invalidate()
    yield
    parametres.invalidate()


def mode(monkeypatch, m, regex=qr.REGEX_DEFAUT):
    p = parametres.Parametres(**{**parametres.defaults(), "verification_qr_mode": m, "qr_reference_regex": regex})
    monkeypatch.setattr(parametres, "current", lambda: p)


def scan(path):
    with open(path, "rb") as f:
        return http.post("/api/verifier-qr", files={"fichier": (path.rsplit("/", 1)[-1], f, "image/png")}).json()


@pytest.mark.parametrize("texte,attendu", [
    ("DGI-TEST|NIF:A0000000T|FACT:EX-2026-0001|TTC:1160000 CDF", "EX-2026-0001"),
    ("https://verif.dgi.gouv.cd/facture?ref=ABC-123&x=1", "ABC-123"),
    ("https://verif.exemple.cd/verification/REF2026-77", "REF2026-77"),
    ("Référence : FN-2026/000145", "FN-2026/000145"),
    ("ABC123456", "ABC123456"),
    ("bonjour le monde ceci est une phrase", None),
    ("ref=abc'; drop table x;--", "abc"),
])
def test_extraction_reference(texte, attendu):
    assert qr.extract_reference(texte) == attendu


def test_motif_personnalise():
    assert qr.extract_reference("N°FACTURE#XY-9|...", r"FACTURE#(?P<ref>[A-Z0-9-]+)") == "XY-9"


def test_mode_test_trouvee(monkeypatch):
    mode(monkeypatch, "test")
    vus = []
    monkeypatch.setattr(qr, "_verifier_test", lambda ref: vus.append(ref) or dict(FACTURE))
    j = scan("exemples/qr_facture_test.png")
    assert vus == ["EX-2026-0001"] and j["statut"] == "certifiee" and j["mode"] == "test"
    assert j["reference"] == "EX-2026-0001" and j["image_url"] == "https://exemple.cd/f.png"
    assert "created_at" not in j["facture"] and "client" not in j["facture"] and "image_url" not in j["facture"]


def test_mode_test_inconnue_illisible_sans_reference(monkeypatch):
    mode(monkeypatch, "test")
    monkeypatch.setattr(qr, "_verifier_test", lambda ref: None)
    assert scan("exemples/qr_facture_test.png")["statut"] == "non_trouvee"
    assert scan("exemples/image_sans_qr.png")["statut"] == "illisible"
    j = scan("exemples/qr_inconnu.png")  # QR « QR-INCONNU-0002 » : référence lisible mais absente
    assert j["statut"] == "non_trouvee" and j["reference"] == "QR-INCONNU-0002"
    mode(monkeypatch, "test", regex=r"JAMAIS(?P<ref>X)")  # motif admin qui ne trouve rien : repli sur le texte entier
    assert scan("exemples/qr_inconnu.png")["reference"] == "QR-INCONNU-0002"
    assert http.post("/api/verifier-qr", files={"fichier": ("x.png", b"pas une image", "image/png")}).status_code == 415


def test_mode_test_requete_supabase_encodee(monkeypatch):
    for k, v in {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_ANON_KEY": "a", "SUPABASE_SERVICE_ROLE_KEY": "s"}.items():
        monkeypatch.setenv(k, v)
    appels = []
    monkeypatch.setattr(supa, "_request", lambda m, path, **kw: appels.append(path) or [])
    assert qr.verifier_reference("FN-2026/000145", "test") is None
    assert appels == ["/rest/v1/factures_reference?reference=eq.FN-2026%2F000145&select=*"]
    assert qr.verifier_reference("x'; drop", "test") is None and len(appels) == 1  # refusé avant toute requête

    def absente(*a, **k):
        raise supa.SupabaseError(404, "relation does not exist")
    monkeypatch.setattr(supa, "_request", absente)
    with pytest.raises(qr.VerificationIndisponible, match="migration_003"):
        qr.verifier_reference("EX-2026-0001", "test")


def test_mode_live_non_configure(monkeypatch):
    mode(monkeypatch, "live")
    monkeypatch.delenv("VERIFICATION_API_URL", raising=False)
    j = scan("exemples/qr_facture_test.png")
    assert j["statut"] == "indisponible" and "VERIFICATION_API_URL" in j["message"] and j["mode"] == "live"


class FausseAPI(BaseHTTPRequestHandler):
    vus = []

    def do_GET(self):
        FausseAPI.vus.append((self.path, self.headers.get("Authorization")))
        code, body = {"/factures/EX-2026-0001": (200, {"valide": True, "emetteur": "Société Exemple SARL"}),
                      "/factures/ANNULEE-1": (200, {"valide": False}),
                      "/factures/PANNE-1": (500, {"error": "x"})}.get(self.path, (404, {"error": "inconnue"}))
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


def test_mode_live_api(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), FausseAPI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("VERIFICATION_API_URL", f"http://127.0.0.1:{srv.server_port}/factures/{{reference}}")
    monkeypatch.setenv("VERIFICATION_API_KEY", "cle-test")
    try:
        assert qr.verifier_reference("EX-2026-0001", "live")["emetteur"] == "Société Exemple SARL"
        assert FausseAPI.vus[-1] == ("/factures/EX-2026-0001", "Bearer cle-test")
        assert qr.verifier_reference("INCONNUE-1", "live") is None      # 404
        assert qr.verifier_reference("ANNULEE-1", "live") is None       # 200 mais valide=false
        with pytest.raises(qr.VerificationIndisponible, match="500"):
            qr.verifier_reference("PANNE-1", "live")
        mode(monkeypatch, "live")
        assert scan("exemples/qr_facture_test.png")["statut"] == "certifiee"
    finally:
        srv.shutdown()


def test_parametres_qr_valides():
    v = parametres.defaults()
    with pytest.raises(Exception):
        parametres.Parametres(**{**v, "verification_qr_mode": "prod"})
    with pytest.raises(Exception):
        parametres.Parametres(**{**v, "qr_reference_regex": "(["})
