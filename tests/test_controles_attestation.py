"""Contrôles déterministes des certificats d'assurance (app/attestation.py)."""
from datetime import date

import pytest

from app.attestation import controles, load_rules, verdict

AUJOURDHUI = date(2026, 12, 10)


def certificat(**champs):
    ext = {
        "est_une_attestation": True, "type_document": "certificat d'assurance", "provisoire": False, "branche": "RC automobile",
        "assureur": {"nom": "SONAS SA", "adresse": "Kinshasa", "numero_agrement": "12007"},
        "intermediaire": {"nom": None, "adresse": None, "numero_agrement": None},
        "souscripteur": {"nom": "Kasongo", "adresse": "Kalamu", "profession": "commerçant"},
        "numero_contrat": "C-1", "numero_certificat": "V-1", "date_debut": "2026-01-01", "date_fin": "2026-12-31",
        "vehicule": {"nature": "voiture", "type": "berline", "marque": "Toyota", "immatriculation": "1234AB01", "chassis": "JT1"},
        "extension_territoriale": [], "prime": {"montant": 150, "devise": "USD"},
        "securite": {"qr_code_present": True, "hologramme_numero": "H-9", "cachet_signature": True, "autres_mentions": []},
    }
    for k, v in champs.items():
        if isinstance(v, dict):
            ext[k] = {**ext[k], **v}
        else:
            ext[k] = v
    return ext


def statuts(ext):
    return {c["point"]: c["statut"] for c in controles(ext, load_rules(), today=AUJOURDHUI)}


def test_certificat_complet_conforme():
    pts = controles(certificat(), load_rules(), today=AUJOURDHUI)
    assert verdict(pts)["verdict"] == "CONFORME", [p for p in pts if p["statut"] != "conforme"]
    assert any("SOCIETE NATIONALE D'ASSURANCES" in p["explication"] for p in pts)


def test_mentions_vehicule_exigees_seulement_pour_un_vehicule():
    s = statuts(certificat(vehicule={"chassis": None}))
    assert s["Mention : Numéro de châssis"] == "non_conforme"
    incendie = certificat(branche="Incendie", type_document="attestation",
                          vehicule={k: None for k in ("nature", "type", "marque", "immatriculation", "chassis")})
    assert "Mention : Numéro de châssis" not in statuts(incendie)


@pytest.mark.parametrize("debut,fin,attendu", [
    ("2025-03-01", "2026-02-28", "non_conforme"),   # expirée
    ("2027-01-01", "2027-12-31", "a_verifier"),     # pas encore en vigueur
    ("2026-06-01", "2027-05-31", "conforme"),
])
def test_validite(debut, fin, attendu):
    assert statuts(certificat(date_debut=debut, date_fin=fin))["Validité"] == attendu


def test_dates_incoherentes_et_provisoire_trop_long():
    assert statuts(certificat(date_debut="2026-12-31", date_fin="2026-01-01"))["Période de couverture"] == "non_conforme"
    s = statuts(certificat(provisoire=True, date_debut="2026-12-01", date_fin="2027-02-01"))
    assert s["Certificat provisoire"] == "non_conforme"
    assert "Certificat provisoire" not in statuts(certificat(provisoire=True, date_debut="2026-12-01", date_fin="2026-12-31"))


@pytest.mark.parametrize("assureur,attendu", [
    ({"nom": "SONAS", "numero_agrement": "12007"}, "conforme"),                          # sigle
    ({"nom": "Rawsur Life S.A.", "numero_agrement": "11001"}, "conforme"),              # pas confondu avec RAWSUR SA
    ({"nom": "SONAS SA", "numero_agrement": "12001"}, "non_conforme"),                  # n° d'un autre assureur
    ({"nom": "ACTIVA ASSURANCES RDC", "numero_agrement": "12099"}, "non_conforme"),     # mauvais n° pour un agréé
    ({"nom": "SUNU ASSURANCES IARD RDC", "numero_agrement": None}, "a_verifier"),       # agréé, n° absent
    ({"nom": "ASSURANCES DU FLEUVE SA", "numero_agrement": "12099"}, "a_verifier"),     # inconnu des listes
])
def test_agrement_assureur(assureur, attendu):
    assert statuts(certificat(assureur=assureur))["Agrément ARCA (assureur)"] == attendu


def test_agrement_intermediaire():
    s = statuts(certificat(intermediaire={"nom": "ASCOMA RDC SARL", "numero_agrement": "33004"}))
    assert s["Agrément ARCA (intermédiaire)"] == "conforme"
    s = statuts(certificat(intermediaire={"nom": "VENUS ASSURANCES", "numero_agrement": "12001-010003"}))
    assert s["Agrément ARCA (intermédiaire)"] == "conforme"
    assert "Agrément ARCA (intermédiaire)" not in statuts(certificat())  # pas d'intermédiaire mentionné


def test_format_agrement_et_devise():
    s = statuts(certificat(assureur={"numero_agrement": "AG-12"}, prime={"devise": "EUR"}))
    assert s["Format du numéro d'agrément"] == "a_verifier" and s["Devise de la prime"] == "a_verifier"
