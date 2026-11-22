"""Vérification des factures normalisées.

1. Le modèle (OpenAI) lit la facture (PDF ou image) avec la base de connaissances et renvoie
   une extraction structurée + une analyse de conformité (sortie JSON validée).
2. Des contrôles déterministes (Python) recalculent les montants et vérifient
   les mentions obligatoires définies dans config/regles_facture.json.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

RULES_PATH = Path(__file__).resolve().parent.parent / "config" / "regles_facture.json"


def load_rules() -> dict:
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


# ------------------------------------------------------------ schéma de sortie
class Partie(BaseModel):
    nom: Optional[str] = None
    nif: Optional[str] = None
    rccm: Optional[str] = None
    adresse: Optional[str] = None


class Securite(BaseModel):
    code_def_mcf: Optional[str] = Field(None, description="Code/signature du dispositif électronique fiscal (DEF/MCF)")
    qr_code_present: bool = False
    compteur: Optional[str] = None
    date_heure_signature: Optional[str] = None
    autres_mentions: list[str] = []


class Ligne(BaseModel):
    designation: str
    quantite: Optional[float] = None
    prix_unitaire_ht: Optional[float] = None
    taux_tva: Optional[float] = Field(None, description="Taux en pourcentage, ex. 16")
    montant_ht: Optional[float] = None


class PointAnalyse(BaseModel):
    point: str
    statut: Literal["conforme", "non_conforme", "a_verifier"]
    explication: str
    reference: Optional[str] = Field(None, description="Document et page de la base de connaissances")


class ExtractionFacture(BaseModel):
    est_une_facture: bool
    type_document: Optional[str] = None
    emetteur: Partie
    client: Partie
    numero_facture: Optional[str] = None
    date_emission: Optional[str] = None
    devise: Optional[str] = None
    lignes: list[Ligne] = []
    total_ht: Optional[float] = None
    total_tva: Optional[float] = None
    total_ttc: Optional[float] = None
    securite: Securite
    analyse: list[PointAnalyse] = []
    synthese: str


# ------------------------------------------------- contrôles déterministes
def _get(obj: dict, dotted: str):
    cur = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _filled(v) -> bool:
    if isinstance(v, bool):
        return v
    return v not in (None, "", [], 0) and str(v).strip() != ""


def controles(ext: dict, rules: dict | None = None) -> list[dict]:
    rules = rules or load_rules()
    tol = float(rules.get("tolerance_arrondi", 1.0))
    out: list[dict] = []

    def add(point, statut, explication):
        out.append({"point": point, "statut": statut, "explication": explication, "source": "controle_automatique"})

    for champ, libelle in rules.get("champs_obligatoires", {}).items():
        v = _get(ext, champ)
        if _filled(v):
            add(f"Mention : {libelle}", "conforme", f"Présente ({v if not isinstance(v, bool) else 'oui'}).")
        else:
            add(f"Mention : {libelle}", "non_conforme", "Mention obligatoire absente ou illisible.")
    for champ, libelle in rules.get("champs_recommandes", {}).items():
        if not _filled(_get(ext, champ)):
            add(f"Mention : {libelle}", "a_verifier", "Mention non trouvée sur la facture.")

    regex = rules.get("format_nif_regex")
    for qui in ("emetteur", "client"):
        nif = _get(ext, f"{qui}.nif")
        if regex and nif and not re.match(regex, str(nif).strip().upper()):
            add(f"Format du NIF ({qui})", "a_verifier", f"« {nif} » ne correspond pas au format attendu.")

    devise = ext.get("devise")
    if devise and devise.upper() not in [d.upper() for d in rules.get("devises_acceptees", [])]:
        add("Devise", "a_verifier", f"Devise « {devise} » inhabituelle.")

    taux_ok = [float(t) for t in rules.get("taux_tva_autorises", [])]
    lignes = ext.get("lignes") or []
    somme_ht, tva_calc, calcul_possible = 0.0, 0.0, True
    for i, l in enumerate(lignes, start=1):
        q, pu, ht, t = l.get("quantite"), l.get("prix_unitaire_ht"), l.get("montant_ht"), l.get("taux_tva")
        if q is not None and pu is not None and ht is not None and abs(q * pu - ht) > tol:
            add(f"Ligne {i} : calcul", "non_conforme", f"{q} × {pu} = {q * pu:,.2f} ≠ {ht:,.2f} ({l.get('designation')}).")
        if t is not None and taux_ok and float(t) not in taux_ok:
            add(f"Ligne {i} : taux de TVA", "non_conforme", f"Taux {t} % non prévu (autorisés : {taux_ok}).")
        if ht is None:
            calcul_possible = False
            continue
        somme_ht += ht
        if t is None:
            calcul_possible = False
        else:
            tva_calc += ht * float(t) / 100

    tht, ttva, tttc = ext.get("total_ht"), ext.get("total_tva"), ext.get("total_ttc")
    if lignes and tht is not None and calcul_possible:
        if abs(somme_ht - tht) > tol:
            add("Total HT", "non_conforme", f"Somme des lignes {somme_ht:,.2f} ≠ total HT {tht:,.2f}.")
        else:
            add("Total HT", "conforme", "Cohérent avec les lignes.")
        if ttva is not None:
            if abs(tva_calc - ttva) > tol * max(1, len(lignes)):
                add("Total TVA", "non_conforme", f"TVA recalculée {tva_calc:,.2f} ≠ TVA facturée {ttva:,.2f}.")
            else:
                add("Total TVA", "conforme", "Cohérente avec les taux appliqués.")
    if tht is not None and ttva is not None and tttc is not None:
        if abs(tht + ttva - tttc) > tol:
            add("Total TTC", "non_conforme", f"HT + TVA = {tht + ttva:,.2f} ≠ TTC {tttc:,.2f}.")
        else:
            add("Total TTC", "conforme", "HT + TVA = TTC.")
    return out


def verdict(points: list[dict]) -> dict:
    n = {"conforme": 0, "non_conforme": 0, "a_verifier": 0}
    for p in points:
        n[p["statut"]] = n.get(p["statut"], 0) + 1
    total = sum(n.values()) or 1
    if n["non_conforme"]:
        label = "NON CONFORME"
    elif n["a_verifier"]:
        label = "À VÉRIFIER"
    else:
        label = "CONFORME"
    return {"verdict": label, "score": round(100 * n["conforme"] / total), **n}
