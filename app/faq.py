"""Centre FAQ : questions fréquentes lues dans une fiche Markdown de la base de connaissances.

Toute fiche dont le nom commence par « FAQ » (ex. 06_guides_communiques_faq/FAQ_Assurances_RDC.md,
chargée depuis l'onglet Base de connaissances) est lue avec ce format :

    ## Catégorie
    ### ★ Question populaire ?
    Réponse courte (Markdown).
    ### Autre question ?
    Réponse.

Le « ★ » (ou « * ») en tête de question la place dans les questions populaires.
"""
from __future__ import annotations

import re

from .knowledge import KnowledgeBase

POPULAIRE = re.compile(r"^[★⭐*]\s*")


def est_faq(chemin: str) -> bool:
    return chemin.rsplit("/", 1)[-1].lower().startswith("faq")


def parse(texte: str) -> list[dict]:
    categories: list[dict] = []
    question = None
    for ligne in texte.splitlines():
        if m := re.match(r"^##\s+(?!#)(.+?)\s*#*$", ligne):
            categories.append({"nom": m.group(1).strip(), "questions": []})
            question = None
        elif m := re.match(r"^###\s+(.+?)\s*#*$", ligne):
            if not categories:
                categories.append({"nom": "Général", "questions": []})
            titre = m.group(1).strip()
            question = {"question": POPULAIRE.sub("", titre), "reponse": "", "populaire": bool(POPULAIRE.match(titre))}
            categories[-1]["questions"].append(question)
        elif question is not None:
            question["reponse"] += ligne + "\n"
    for c in categories:
        for q in c["questions"]:
            q["reponse"] = q["reponse"].strip()
    return [c for c in categories if c["questions"]]


def charger(kb: KnowledgeBase) -> dict:
    fiches = [d for d in kb.docs if d.markdown and est_faq(d.rel)]
    categories: list[dict] = []
    for d in fiches:
        for c in parse(d.contenu):
            existante = next((x for x in categories if x["nom"] == c["nom"]), None)
            if existante:
                existante["questions"] += c["questions"]
            else:
                categories.append(c)
    return {"sources": [d.rel for d in fiches], "categories": categories}
