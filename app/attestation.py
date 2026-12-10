"""Vérification des certificats et attestations d'assurance.

1. Le modèle (OpenAI) lit le document (PDF ou photo) avec la base de connaissances et renvoie
   une extraction structurée + une analyse de conformité (sortie JSON validée).
2. Des contrôles déterministes (Python) vérifient les mentions obligatoires (Règlement ARCA n° 002/19),
   la période de validité et l'agrément de l'assureur et de l'intermédiaire,
   d'après config/regles_attestation.json.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

RULES_PATH = Path(__file__).resolve().parent.parent / "config" / "regles_attestation.json"


def load_rules() -> dict:
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


# ------------------------------------------------------------ schéma de sortie
class Operateur(BaseModel):
    nom: Optional[str] = None
    adresse: Optional[str] = None
    numero_agrement: Optional[str] = Field(None, description="Numéro d'agrément ARCA, ex. 12001 ou 12001-010001")


class Souscripteur(BaseModel):
    nom: Optional[str] = None
    adresse: Optional[str] = None
    profession: Optional[str] = None


class Vehicule(BaseModel):
    nature: Optional[str] = None
    type: Optional[str] = None
    marque: Optional[str] = None
    immatriculation: Optional[str] = None
    chassis: Optional[str] = None


class Prime(BaseModel):
    montant: Optional[float] = None
    devise: Optional[str] = None


class Securite(BaseModel):
    qr_code_present: bool = False
    hologramme_numero: Optional[str] = None
    cachet_signature: bool = False
    autres_mentions: list[str] = []


class PointAnalyse(BaseModel):
    point: str
    statut: Literal["conforme", "non_conforme", "a_verifier"]
    explication: str
    reference: Optional[str] = Field(None, description="Document et page de la base de connaissances")


class ExtractionAttestation(BaseModel):
    est_une_attestation: bool
    type_document: Optional[str] = Field(None, description="Certificat d'assurance, certificat provisoire, vignette, "
                                                           "police, carte internationale, certificat à l'importation…")
    provisoire: bool = False
    branche: Optional[str] = Field(None, description="Ex. RC automobile, incendie, marchandises à l'importation")
    assureur: Operateur
    intermediaire: Operateur
    souscripteur: Souscripteur
    numero_contrat: Optional[str] = None
    numero_certificat: Optional[str] = None
    date_debut: Optional[str] = Field(None, description="AAAA-MM-JJ")
    date_fin: Optional[str] = Field(None, description="AAAA-MM-JJ")
    vehicule: Vehicule
    extension_territoriale: list[str] = []
    prime: Prime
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
    return v not in (None, "", []) and str(v).strip() != ""


def parse_date(v) -> date | None:
    """AAAA-MM-JJ (format demandé au modèle) ou JJ/MM/AAAA (saisie manuelle)."""
    if not v:
        return None
    s = str(v).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


_FORMES = set("SA SARL SARLU SAS SASU SAU SPRL ETS ETABLISSEMENTS EX D DE DU DES LA LE L ET POUR AGENT GENERAL".split())


def _tokens(nom: str) -> frozenset[str]:
    s = unicodedata.normalize("NFKD", nom.upper())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return frozenset(t for t in re.findall(r"[A-Z0-9&]+", s) if len(t) > 1 and t not in _FORMES)


def _alias(nom: str) -> list[frozenset[str]]:
    """Nom principal + noms entre parenthèses ou guillemets (sigles, anciens noms)."""
    parts = [re.sub(r"\(.*?\)|«.*?»", " ", nom)]
    for inner in re.findall(r"\((.*?)\)|«(.*?)»", nom):
        parts += [p for grp in inner for p in grp.split(",") if p]
    return [t for t in (_tokens(p) for p in parts) if t]


def _par_nom(nom: str, liste: list[dict]) -> dict | None:
    cible = _tokens(nom)
    if not cible:
        return None
    best, score = None, 0.0
    for op in liste:
        for a in _alias(op.get("nom") or ""):
            s = (3.0 if a == cible else 2 + len(a) / 100 if a <= cible
                 else 1 + len(cible) / 100 if len(cible) > 1 and cible <= a else 0)
            if s > score:
                best, score = op, s
    return best


def _controle_agrement(qui: str, op: dict, liste: list[dict], date_liste: str, add) -> None:
    nom, num = (op.get("nom") or "").strip(), (op.get("numero_agrement") or "").strip()
    if not nom and not num:
        return
    par_num = next((o for o in liste if num and o.get("agrement") == num), None)
    par_nom = _par_nom(nom, liste) if nom else None
    point = f"Agrément ARCA ({qui})"
    source = f"liste publiée par l'ARCA (relevée le {date_liste})"
    if par_num and (par_nom is par_num or not nom):
        add(point, "conforme", f"N° {num} : {par_num['nom']}, {par_num.get('categorie', '')} ({source}).")
    elif par_num:
        add(point, "non_conforme", f"Le n° {num} correspond à {par_num['nom']}, pas à « {nom} ».")
    elif par_nom and num:
        add(point, "non_conforme", f"{par_nom['nom']} est agréé sous le n° {par_nom['agrement']}, pas {num}.")
    elif par_nom:
        add(point, "a_verifier", f"{par_nom['nom']} figure dans la {source} (n° {par_nom['agrement']}), "
                                 "mais le numéro d'agrément n'est pas lisible sur le document.")
    else:
        add(point, "a_verifier", f"« {nom or num} » ne figure pas dans la {source}. Vérifiez sur https://arca.cd/ "
                                 "avant de vous fier au document : un opérateur non agréé ne peut pas délivrer d'assurance.")


def _est_vehicule(ext: dict) -> bool:
    if any(_filled(v) for v in (ext.get("vehicule") or {}).values()):
        return True
    texte = f"{ext.get('branche') or ''} {ext.get('type_document') or ''}"
    return bool(re.search(r"(?i)auto|v[ée]hicule|moto|circulation|vignette", texte))


def controles(ext: dict, rules: dict | None = None, today: date | None = None) -> list[dict]:
    rules = rules or load_rules()
    today = today or date.today()
    out: list[dict] = []

    def add(point, statut, explication):
        out.append({"point": point, "statut": statut, "explication": explication, "source": "controle_automatique"})

    obligatoires = dict(rules.get("champs_obligatoires", {}))
    if _est_vehicule(ext):
        obligatoires.update(rules.get("champs_obligatoires_vehicule", {}))
    for champ, libelle in obligatoires.items():
        v = _get(ext, champ)
        if _filled(v):
            add(f"Mention : {libelle}", "conforme", f"Présente ({v}).")
        else:
            add(f"Mention : {libelle}", "non_conforme", "Mention obligatoire absente ou illisible.")
    for champ, libelle in rules.get("champs_recommandes", {}).items():
        if not _filled(_get(ext, champ)):
            add(f"Mention : {libelle}", "a_verifier", "Mention non trouvée sur le document.")

    regex = rules.get("format_agrement_regex")
    num = _get(ext, "assureur.numero_agrement")
    if regex and num and not re.match(regex, str(num).strip()):
        add("Format du numéro d'agrément", "a_verifier", f"« {num} » ne correspond pas au format des agréments ARCA.")
    date_liste = rules.get("date_listes", "date inconnue")
    _controle_agrement("assureur", ext.get("assureur") or {}, rules.get("assureurs_agrees", []), date_liste, add)
    _controle_agrement("intermédiaire", ext.get("intermediaire") or {}, rules.get("intermediaires_agrees", []),
                       date_liste, add)

    debut, fin = parse_date(ext.get("date_debut")), parse_date(ext.get("date_fin"))
    if debut and fin and debut > fin:
        add("Période de couverture", "non_conforme", f"Début ({debut:%d/%m/%Y}) postérieur à la fin ({fin:%d/%m/%Y}).")
    elif fin and fin < today:
        add("Validité", "non_conforme", f"Couverture expirée depuis le {fin:%d/%m/%Y}.")
    elif debut and debut > today:
        add("Validité", "a_verifier", f"Couverture pas encore en vigueur (début le {debut:%d/%m/%Y}).")
    elif fin:
        add("Validité", "conforme", f"En cours de validité jusqu'au {fin:%d/%m/%Y}.")
    elif ext.get("date_fin"):
        add("Validité", "a_verifier", f"Date de fin illisible : « {ext.get('date_fin')} ».")

    max_jours = rules.get("duree_max_certificat_provisoire_jours")
    if ext.get("provisoire") and debut and fin and max_jours and (fin - debut).days > max_jours:
        add("Certificat provisoire", "non_conforme",
            f"Durée de {(fin - debut).days} jours : un certificat provisoire ne peut excéder un mois.")

    devise = _get(ext, "prime.devise")
    if devise and devise.upper() not in [d.upper() for d in rules.get("devises_acceptees", [])]:
        add("Devise de la prime", "a_verifier", f"Devise « {devise} » inhabituelle.")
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
