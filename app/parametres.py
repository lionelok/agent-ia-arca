"""Paramètres de l'agent modifiables par les administrateurs.

Valeurs par défaut : variables d'environnement, app/prompts.py et config/regles_facture.json.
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
from .invoice import load_rules
from .qr import REGEX_DEFAUT
from .prompts import SYSTEM_CHAT, SYSTEM_FACTURE

log = logging.getLogger("agent_fiscal")
Effort = Literal["minimal", "low", "medium", "high"]
CACHE_SECONDES = 30  # une modification est visible sur toutes les instances en 30 s au plus


class Parametres(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    effort_chat: Effort
    effort_facture: Effort
    recherche_dgi: bool
    instructions_chat: str = Field(min_length=20, max_length=30000)
    instructions_facture: str = Field(min_length=20, max_length=30000)
    regles_facture: dict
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

    @field_validator("regles_facture")
    @classmethod
    def _regles(cls, r: dict) -> dict:
        def num(v):
            return isinstance(v, (int, float)) and not isinstance(v, bool)
        if not (isinstance(r.get("devises_acceptees"), list) and all(isinstance(d, str) for d in r["devises_acceptees"])):
            raise ValueError("devises_acceptees doit être une liste de codes (ex. [\"CDF\", \"USD\"]).")
        if not (isinstance(r.get("taux_tva_autorises"), list) and all(num(t) for t in r["taux_tva_autorises"])):
            raise ValueError("taux_tva_autorises doit être une liste de nombres (ex. [16, 8, 0]).")
        if not num(r.get("tolerance_arrondi")) or r["tolerance_arrondi"] < 0:
            raise ValueError("tolerance_arrondi doit être un nombre positif.")
        for k in ("champs_obligatoires", "champs_recommandes"):
            if not isinstance(r.get(k), dict):
                raise ValueError(f"{k} doit être un objet {{\"champ\": \"libellé\"}}.")
        if "format_nif_regex" in r:
            try:
                re.compile(r["format_nif_regex"])
            except (re.error, TypeError):
                raise ValueError("format_nif_regex n'est pas une expression régulière valide.") from None
        return r


def defaults() -> dict:
    return {
        "model": os.environ.get("OPENAI_MODEL", "gpt-5"),
        "effort_chat": os.environ.get("EFFORT_CHAT", "medium"),
        "effort_facture": os.environ.get("EFFORT_FACTURE", "high"),
        "recherche_dgi": True,
        "instructions_chat": SYSTEM_CHAT,
        "instructions_facture": SYSTEM_FACTURE,
        "regles_facture": load_rules(),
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
