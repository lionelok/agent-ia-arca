"""Paramètres de l'agent modifiables par les administrateurs.

Valeurs par défaut : variables d'environnement, app/prompts.py et config/regles_attestation.json.
Les valeurs enregistrées dans Supabase (table agent_settings) les remplacent.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from . import supa
from .attestation import load_rules
from .qr import REGEX_DEFAUT
from .prompts import SYSTEM_ATTESTATION, SYSTEM_CHAT

log = logging.getLogger("agent_arca")
Effort = Literal["none", "minimal", "low", "medium", "high"]  # « none » : gpt-5.1 et suivants ; « minimal » : gpt-5 seulement
CACHE_SECONDES = 30  # une modification est visible sur toutes les instances en 30 s au plus


class Parametres(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    effort_chat: Effort
    effort_attestation: Effort
    recherche_arca: bool
    instructions_chat: str = Field(min_length=20, max_length=30000)
    instructions_attestation: str = Field(min_length=20, max_length=30000)
    regles_attestation: dict
    verification_qr_mode: Literal["test", "live"]
    qr_reference_regex: str = Field(max_length=500)

    @field_validator("qr_reference_regex")
    @classmethod
    def _motif(cls, m: str) -> str:
        try:
            re.compile(m)
        except re.error:
            raise ValueError("expression régulière invalide.") from None
        return m

    @field_validator("regles_attestation")
    @classmethod
    def _regles(cls, r: dict) -> dict:
        if not (isinstance(r.get("devises_acceptees"), list) and all(isinstance(d, str) for d in r["devises_acceptees"])):
            raise ValueError("devises_acceptees doit être une liste de codes (ex. [\"CDF\", \"USD\"]).")
        for k in ("champs_obligatoires", "champs_obligatoires_vehicule", "champs_recommandes"):
            if not isinstance(r.get(k, {}), dict):
                raise ValueError(f"{k} doit être un objet {{\"champ\": \"libellé\"}}.")
        for k in ("assureurs_agrees", "intermediaires_agrees"):
            liste = r.get(k)
            if not (isinstance(liste, list) and all(isinstance(o, dict) and isinstance(o.get("nom"), str) for o in liste)):
                raise ValueError(f"{k} doit être une liste d'objets {{\"nom\": \"…\", \"agrement\": \"…\"}}.")
        jours = r.get("duree_max_certificat_provisoire_jours")
        if jours is not None and not (isinstance(jours, int) and not isinstance(jours, bool) and jours > 0):
            raise ValueError("duree_max_certificat_provisoire_jours doit être un nombre entier de jours.")
        if "format_agrement_regex" in r:
            try:
                re.compile(r["format_agrement_regex"])
            except (re.error, TypeError):
                raise ValueError("format_agrement_regex n'est pas une expression régulière valide.") from None
        return r


def defaults() -> dict:
    return {
        "model": os.environ.get("OPENAI_MODEL", "gpt-5.5"),
        "effort_chat": os.environ.get("EFFORT_CHAT", "low"),
        "effort_attestation": os.environ.get("EFFORT_ATTESTATION", "high"),
        "recherche_arca": True,
        "instructions_chat": SYSTEM_CHAT,
        "instructions_attestation": SYSTEM_ATTESTATION,
        "regles_attestation": load_rules(),
        "verification_qr_mode": "test",
        "qr_reference_regex": REGEX_DEFAUT,
    }


_cache: tuple[float, Parametres | None] = (0.0, None)


def current() -> Parametres:
    global _cache
    if _cache[1] is not None and time.monotonic() - _cache[0] < CACHE_SECONDES:
        return _cache[1]
    base = defaults()
    stored = {}
    if supa.configured():
        try:
            stored = supa.get_settings()
        except supa.SupabaseError as e:
            log.warning("paramètres Supabase indisponibles, valeurs par défaut : %s", e.message)
    if "regles_facture" in stored:  # enregistrés par l'ancienne version fiscale : instructions sans rapport
        log.warning("paramètres enregistrés par l'Agent Fiscal ignorés : enregistrez-les à nouveau dans Administration")
        stored = {}
    try:
        p = Parametres(**{**base, **{k: v for k, v in stored.items() if k in base}})
    except ValidationError:
        log.exception("paramètres enregistrés invalides, valeurs par défaut")
        p = Parametres(**base)
    _cache = (time.monotonic(), p)
    return p


def invalidate() -> None:
    global _cache
    _cache = (0.0, None)
