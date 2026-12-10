"""Vérification d'un certificat ou d'une attestation d'assurance par son QR code.

1. Lecture du QR code sur la photo (zxing-cpp).
2. Extraction du numéro de référence (expression réglable dans l'onglet Administration).
3. Recherche de la référence :
   - mode « test » : table Supabase `attestations_reference` (supabase/migration_004_attestations_reference.sql) ;
   - mode « live » : API de vérification, configurée par VERIFICATION_API_URL et VERIFICATION_API_KEY.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from io import BytesIO
from urllib.parse import parse_qs, quote, urlparse

import zxingcpp
from PIL import Image, ImageOps

from . import supa

# Une référence : lettres, chiffres et - / . _ (3 à 64 caractères). Tout le reste est refusé avant toute recherche.
REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-/._]{2,63}")
# Par défaut : « REF: X », « référence=X », « CERT:X », « attestation: X », « police=X », « numero: X », « code=X »…
REGEX_DEFAUT = r"(?i)\b(?:r[ée]f(?:[ée]rence)?|cert(?:ificat)?|attest(?:ation)?|police|contrat|num(?:[ée]ro)?|code)\s*[:=]\s*(?P<ref>[A-Za-z0-9][A-Za-z0-9\-/._]{2,63})"
PARAMS_URL = ("ref", "reference", "référence", "certificat", "attestation", "police", "numero", "code", "id")


class VerificationIndisponible(Exception):
    """La base ou l'API de vérification ne peut pas répondre (configuration ou panne)."""


def decode_qr(data: bytes) -> list[str]:
    """Textes des QR codes trouvés dans l'image (liste vide si aucun). Lève PIL.UnidentifiedImageError."""
    img = ImageOps.exif_transpose(Image.open(BytesIO(data)))  # photos de téléphone : respecte l'orientation
    return [b.text.strip() for b in zxingcpp.read_barcodes(img.convert("RGB"), formats=zxingcpp.BarcodeFormat.QRCode)]


def qr_png(texte: str) -> bytes:
    """Image PNG du QR code contenant le texte (attestations de test à scanner)."""
    m = memoryview(zxingcpp.write_barcode_to_image(zxingcpp.create_barcode(texte, zxingcpp.BarcodeFormat.QRCode), scale=10))
    out = BytesIO()
    Image.frombytes("L", (m.shape[1], m.shape[0]), m.tobytes()).save(out, "PNG")
    return out.getvalue()


def extract_reference(texte: str, motif: str | None = REGEX_DEFAUT) -> str | None:
    """Numéro de référence contenu dans le texte du QR code, ou None."""
    texte = texte.strip()
    candidats = []
    if motif:
        m = re.search(motif, texte)
        if m:
            candidats.append(m.groupdict().get("ref") or (m.group(1) if m.groups() else m.group(0)))
    url = urlparse(texte)
    if url.scheme in ("http", "https"):
        q = {k.lower(): v for k, v in parse_qs(url.query).items()}
        candidats += [q[p][0] for p in PARAMS_URL if p in q]
        candidats.append(url.path.rstrip("/").rsplit("/", 1)[-1])  # …/verification/REF-123
    candidats.append(texte)  # QR qui ne contient que la référence
    return next((c.strip() for c in candidats if c and REFERENCE.fullmatch(c.strip())), None)


def verifier_reference(reference: str, mode: str) -> dict | None:
    """Données de l'attestation si la référence existe, None sinon. Lève VerificationIndisponible."""
    if not REFERENCE.fullmatch(reference):
        return None
    return _verifier_test(reference) if mode == "test" else _verifier_api(reference)


def _verifier_test(reference: str) -> dict | None:
    if not supa.configured():
        raise VerificationIndisponible("Base de test indisponible : Supabase n'est pas configuré.")
    try:
        rows = supa._request("GET", f"/rest/v1/attestations_reference?reference=eq.{quote(reference, safe='')}&select=*",
                             service=True) or []
    except supa.SupabaseError as e:
        if e.status in (400, 404):
            raise VerificationIndisponible("Table attestations_reference absente : exécutez "
                                           "supabase/migration_004_attestations_reference.sql dans Supabase.") from None
        raise VerificationIndisponible("Base de test injoignable, réessayez.") from None
    return rows[0] if rows else None


def _verifier_api(reference: str) -> dict | None:
    # shortcut: format de réponse supposé (200 + JSON = référence trouvée, 404 = inconnue) ; à adapter dès que
    # la spécification de l'API de vérification sera fournie.
    modele = os.environ.get("VERIFICATION_API_URL", "").strip()
    if not modele:
        raise VerificationIndisponible("Vérification live non configurée : définissez VERIFICATION_API_URL.")
    ref = quote(reference, safe="")
    url = modele.replace("{reference}", ref) if "{reference}" in modele else f"{modele.rstrip('/')}/{ref}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    cle = os.environ.get("VERIFICATION_API_KEY", "").strip()
    if cle:
        req.add_header("Authorization", f"Bearer {cle}")
    try:
        with urllib.request.urlopen(req, timeout=float(os.environ.get("VERIFICATION_API_TIMEOUT", "15"))) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise VerificationIndisponible(f"Service de vérification indisponible (erreur {e.code}).") from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise VerificationIndisponible("Service de vérification injoignable, réessayez.") from None
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        raise VerificationIndisponible("Réponse illisible du service de vérification.") from None
    if not isinstance(data, dict):
        data = {"resultat": data}
    if any(data.get(k) is False for k in ("valide", "valid", "existe", "exists", "found", "trouvee")):
        return None
    return data
