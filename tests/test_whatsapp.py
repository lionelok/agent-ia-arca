"""Canal WhatsApp : webhook Meta, traitement des messages (Supabase, Graph et OpenAI remplacés par des doubles)."""
import hashlib
import hmac
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main, supa, whatsapp

http = TestClient(main.app)
SECRET = "secret-app"
EXEMPLES = Path(__file__).resolve().parent.parent / "exemples"


@pytest.fixture
def wa(monkeypatch):
    """Variables WhatsApp, Supabase en mémoire, envois et réponses de l'IA capturés."""
    for k, v in {"WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "123", "WHATSAPP_VERIFY_TOKEN": "verif",
                 "WHATSAPP_APP_SECRET": SECRET, "WHATSAPP_NUMEROS_AUTORISES": "", "WHATSAPP_QUOTA_JOUR": "3"}.items():
        monkeypatch.setenv(k, v)
    etat = {"rows": [], "envois": [], "prompts": [], "medias": {}}

    def enregistrer(numero, role, contenu, message_id=None):
        if message_id and any(r["message_id"] == message_id for r in etat["rows"]):
            return False
        etat["rows"].append({"numero": numero, "role": role, "contenu": contenu, "message_id": message_id})
        return True

    monkeypatch.setattr(supa, "wa_enregistrer", enregistrer)
    monkeypatch.setattr(supa, "wa_historique", lambda numero, n: [
        {"role": r["role"], "contenu": r["contenu"]} for r in etat["rows"] if r["numero"] == numero][-n:])
    monkeypatch.setattr(supa, "wa_compter_depuis", lambda numero, depuis: sum(
        r["numero"] == numero and r["role"] == "user" for r in etat["rows"]))
    monkeypatch.setattr(whatsapp, "marquer_lu", lambda mid: None)
    monkeypatch.setattr(whatsapp, "envoyer_texte", lambda numero, texte: etat["envois"].append((numero, texte)))
    monkeypatch.setattr(whatsapp, "telecharger_media", lambda mid: etat["medias"][mid])

    def repondre(messages, consignes=""):
        etat["prompts"].append(messages)
        return "## Réponse\n**Oui**, voir [ARCA](https://arca.cd)."

    monkeypatch.setattr(main, "repondre", repondre)
    return etat


def notification(*messages):
    return {"object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {"messages": list(messages)}}]}]}


def texte(mid, corps, de="243810000001"):
    return {"id": mid, "from": de, "type": "text", "text": {"body": corps}}


def poster(payload, secret=SECRET):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return http.post("/webhook/whatsapp", content=body,
                     headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig})


def test_verification_webhook(wa):
    ok = http.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "verif",
                                               "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    assert http.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "faux",
                                                 "hub.challenge": "42"}).status_code == 403


def test_signature_obligatoire(wa):
    assert poster(notification(texte("m1", "Bonjour")), secret="autre").status_code == 403
    assert http.post("/webhook/whatsapp", json=notification(texte("m1", "Bonjour"))).status_code == 403
    assert wa["envois"] == []


def test_question_reponse_avec_historique(wa):
    assert poster(notification(texte("m1", "L'assurance auto est-elle obligatoire ?"))).status_code == 200
    assert wa["envois"] == [("243810000001", "*Réponse*\n*Oui*, voir ARCA (https://arca.cd).")]
    poster(notification(texte("m2", "Et pour une moto ?")))
    dernier = wa["prompts"][-1]
    assert [m["role"] for m in dernier] == ["user", "assistant", "user"]
    assert dernier[-1]["content"][-1]["text"] == "Et pour une moto ?"
    assert [r["role"] for r in wa["rows"]] == ["user", "assistant", "user", "assistant"]


def test_notification_rejouee_traitee_une_fois(wa):
    poster(notification(texte("m1", "Bonjour")))
    poster(notification(texte("m1", "Bonjour")))
    assert len(wa["envois"]) == 1


def test_quota_et_liste_blanche(wa, monkeypatch):
    for i in range(3):
        poster(notification(texte(f"q{i}", "Question")))
    poster(notification(texte("q3", "Encore une")))
    assert wa["envois"][-1][1].startswith("Limite quotidienne")
    assert len(wa["prompts"]) == 3
    monkeypatch.setenv("WHATSAPP_NUMEROS_AUTORISES", "+243899999999")
    poster(notification(texte("x1", "Bonjour", de="243810000002")))
    assert all(n != "243810000002" for n, _ in wa["envois"])


def test_photo_qr_verifiee(wa, monkeypatch):
    monkeypatch.setattr(main.qr, "verifier_reference", lambda ref, mode: {"reference": ref, "assureur": "SONAS",
                                                                          "date_fin": "2099-12-31"})
    wa["medias"]["img1"] = ((EXEMPLES / "qr_attestation_test.png").read_bytes(), "image/png")
    poster(notification({"id": "p1", "from": "243810000001", "type": "image",
                         "image": {"id": "img1", "mime_type": "image/png"}}))
    msg = wa["envois"][-1][1]
    assert msg.startswith("Attestation vérifiée") and "Assureur : SONAS" in msg
    assert wa["prompts"] == []  # pas d'appel à l'IA


def test_photo_sans_qr_passe_au_chat(wa):
    wa["medias"]["img2"] = ((EXEMPLES / "image_sans_qr.png").read_bytes(), "image/png")
    poster(notification({"id": "p2", "from": "243810000001", "type": "image",
                         "image": {"id": "img2", "mime_type": "image/png", "caption": "C'est couvert ?"}}))
    parts = wa["prompts"][-1][-1]["content"]
    assert parts[-2]["type"] == "input_image" and parts[-1]["text"] == "C'est couvert ?"


def test_type_non_gere_et_panne(wa, monkeypatch):
    poster(notification({"id": "a1", "from": "243810000001", "type": "audio", "audio": {"id": "x"}}))
    assert wa["envois"][-1][1].startswith("Je traite les messages écrits")

    def panne(*a, **k):
        raise RuntimeError("OpenAI indisponible")

    monkeypatch.setattr(main, "repondre", panne)
    poster(notification(texte("e1", "Bonjour")))
    assert wa["envois"][-1][1].startswith("Un problème technique")


def test_mise_en_forme_et_decoupage():
    md = "# Titre\n\n- **point** un\n- [lien](https://arca.cd/x)\n\n| a | b |\n|---|---|\n| 1 | 2 |"
    assert whatsapp.format_whatsapp(md) == "*Titre*\n\n• *point* un\n• lien (https://arca.cd/x)\n\n| a | b |\n| 1 | 2 |"
    long = "\n\n".join(["x" * 3000] * 3) + "\n" + "y" * 9000
    parts = whatsapp.decouper(long)
    assert all(len(p) <= whatsapp.MAX_TEXTE for p in parts)
    assert "".join(parts).replace("\n", "") == long.replace("\n", "")
