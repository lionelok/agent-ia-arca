"""Génère :
- le modèle de fiche de synthèse (base_connaissances/_modeles/) ;
- la liste des opérateurs agréés (base_connaissances/05_operateurs_agrees/), à partir de config/regles_attestation.json ;
- un certificat d'assurance de test, volontairement imparfait (exemples/attestation_test.pdf) ;
- le QR code de l'attestation d'exemple de la table attestations_reference (exemples/qr_attestation_test.png)."""
import json
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.qr import qr_png  # noqa: E402

st = getSampleStyleSheet()
GRILLE = [("GRID", (0, 0), (-1, -1), .5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
          ("VALIGN", (0, 0), (-1, -1), "TOP")]


def P(t, s="BodyText"):
    return Paragraph(t, st[s])


def fiche():
    out = ROOT / "base_connaissances/_modeles/fiche_synthese_modele.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, title="Fiche de synthèse réglementaire — modèle")
    rows = [["Rubrique", "À compléter"]] + [[r, ""] for r in [
        "Sujet", "Texte(s) de référence (intitulé, numéro, date)", "Article(s)", "Date d'entrée en vigueur",
        "Personnes concernées (assurés, assureurs, intermédiaires)", "Règle / montant / tarif / délai",
        "Obligations envers l'ARCA", "Sanctions", "Exemple", "Source (URL arca.cd)", "Validé par / date de validation"]]
    t = Table(rows, colWidths=[200, 300], rowHeights=[20] + [38] * (len(rows) - 1))
    t.setStyle(TableStyle(GRILLE))
    doc.build([P("Fiche de synthèse réglementaire — assurances RDC", "Title"),
               P("Modèle à remplir pour chaque règle validée, puis à enregistrer en PDF dans "
                 "<b>base_connaissances/06_guides_communiques_faq/</b>. Ne citer que des textes officiels vérifiés."),
               Spacer(1, 12), t])
    return out


def operateurs():
    regles = json.loads((ROOT / "config/regles_attestation.json").read_text(encoding="utf-8"))
    date_listes = regles.get("date_listes", "")
    out = ROOT / f"base_connaissances/05_operateurs_agrees/{date_listes}_liste-operateurs-agrees-arca.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, title="Opérateurs agréés par l'ARCA")
    story = [P("Opérateurs agréés par l'ARCA", "Title"),
             P(f"Listes publiées sur https://arca.cd/ (pages « Sociétés d'assurances », « Sociétés réassurances » et "
               f"« Intermédiaires »), relevées le {date_listes}. En cas de doute, la page du site fait foi.")]
    for titre, cle in (("Sociétés d'assurances", "assureurs_agrees"), ("Sociétés de réassurance", "reassureurs_agrees"),
                       ("Intermédiaires d'assurances", "intermediaires_agrees")):
        rows = [["Opérateur", "N° d'agrément", "Catégorie"]] + [
            [P(o["nom"] + (f" (rattaché à {o['rattachement']})" if o.get("rattachement") else "")),
             o.get("agrement") or "—", P(o.get("categorie", ""))] for o in regles.get(cle, [])]
        t = Table(rows, colWidths=[290, 90, 120], repeatRows=1)
        t.setStyle(TableStyle(GRILLE))
        story += [Spacer(1, 12), P(titre, "Heading2"), t]
    doc.build(story)
    return out


def attestation():
    out = ROOT / "exemples/attestation_test.pdf"
    out.parent.mkdir(exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, title="Certificat d'assurance test")
    rows = [["Rubrique", "Renseignement"],
            ["Assureur", "ASSURANCES DU FLEUVE SA — Av. de la Justice 40, Gombe, Kinshasa"],  # absent des listes ARCA
            ["N° d'agrément ARCA", "12099"],
            ["Souscripteur", "KASONGO MBUYI Jean — Av. Kasa-Vubu 210, Kalamu, Kinshasa"],
            ["Profession", "Commerçant"],
            ["N° du contrat", "AUTO-2025-00731"],
            ["Période de couverture", "du 01/03/2025 au 28/02/2026"],  # expirée
            ["Véhicule", "Voiture particulière — Toyota — Immatriculation 1234AB01"],  # type et châssis absents
            ["Prime payée", "185 USD"]]
    t = Table(rows, colWidths=[150, 350])
    t.setStyle(TableStyle(GRILLE))
    doc.build([P("CERTIFICAT D'ASSURANCE", "Title"),
               P("Responsabilité civile automobile — Loi n° 15/005 du 17 mars 2015 portant Code des assurances"),
               Spacer(1, 10), t, Spacer(1, 10),
               P("<i>Document de test : assureur fictif, couverture expirée, type de véhicule et numéro de châssis "
                 "absents, ni QR code ni hologramme.</i>")])
    return out


def qr_exemple():
    out = ROOT / "exemples/qr_attestation_test.png"
    out.write_bytes(qr_png("ARCA-TEST|CERT:EX-RC-2026-0001|IMMAT:TEST-0001"))
    return out


if __name__ == "__main__":
    for f in (fiche, operateurs, attestation, qr_exemple):
        print(f())
