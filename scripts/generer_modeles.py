"""Génère le modèle de fiche de synthèse (base_connaissances/_modeles/) et une
facture de test (exemples/facture_test.pdf, volontairement imparfaite)."""
from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
st = getSampleStyleSheet()

def fiche():
    out = ROOT / "base_connaissances/_modeles/fiche_synthese_modele.pdf"
    doc = SimpleDocTemplate(str(out), pagesize=A4, title="Fiche de synthèse fiscale — modèle")
    P = lambda t, s="BodyText": Paragraph(t, st[s])
    rows = [["Rubrique", "À compléter"]] + [[r, ""] for r in [
        "Sujet", "Texte(s) de référence (intitulé, numéro, date)", "Article(s)", "Date d'entrée en vigueur",
        "Contribuables concernés", "Règle / seuil / taux", "Obligations déclaratives et échéances",
        "Sanctions", "Exemple chiffré", "Source (URL dgi.gouv.cd)", "Validé par / date de validation"]]
    t = Table(rows, colWidths=[200, 300], rowHeights=[20] + [38] * (len(rows) - 1))
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .5, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    doc.build([P("Fiche de synthèse fiscale — RDC", "Title"),
               P("Modèle à remplir pour chaque règle validée, puis à enregistrer en PDF dans "
                 "<b>base_connaissances/06_circulaires_notes_faq/</b>. Ne citer que des textes officiels vérifiés."),
               Spacer(1, 12), t])
    return out

def facture():
    out = ROOT / "exemples/facture_test.pdf"; out.parent.mkdir(exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, title="Facture test")
    P = lambda t, s="BodyText": Paragraph(t, st[s])
    lignes = [["Désignation", "Qté", "PU HT (CDF)", "TVA %", "Montant HT"],
              ["Ciment 50 kg", "100", "28 000", "16", "2 800 000"],
              ["Fer à béton 12 mm", "50", "45 000", "16", "2 300 000"],   # erreur : 50×45 000 = 2 250 000
              ["Transport", "1", "350 000", "16", "350 000"]]
    t = Table(lignes); t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .5, colors.grey)]))
    doc.build([P("FACTURE N° FV-2026-00418", "Title"),
               P("<b>BATIMAT CONGO SARL</b> — Av. du Commerce 12, Gombe, Kinshasa<br/>NIF : A1234567B — RCCM : CD/KIN/RCCM/22-B-01234"),
               P("Date : 14/11/2026<br/>Client : <b>ENTREPRISE KASAI BTP SA</b> — NIF : A7654321C"), Spacer(1, 10), t, Spacer(1, 10),
               P("Total HT : 5 450 000 CDF<br/>TVA 16 % : 872 000 CDF<br/>Total TTC : 6 322 000 CDF"), Spacer(1, 10),
               P("<i>Facture émise sans code DEF/MCF ni QR code (document de test).</i>")])
    return out

if __name__ == "__main__":
    print(fiche()); print(facture())
