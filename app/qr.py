"""Vérification d'une facture par son QR code — SIMULATION.

En attendant l'API de vérification de la DGI, le QR code envoyé est lu puis
comparé au registre local `factures_certifiees/references.json`.
shortcut: registre local saisi à la main, remplacer `find_reference` par l'appel à l'API DGI dès qu'elle est ouverte.
"""
from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import zxingcpp
from PIL import Image, ImageOps

REF_DIR = Path(__file__).resolve().parent.parent / "factures_certifiees"
REF_FILE = REF_DIR / "references.json"


def decode_qr(data: bytes) -> list[str]:
    """Textes des QR codes trouvés dans l'image (liste vide si aucun). Lève PIL.UnidentifiedImageError."""
    img = ImageOps.exif_transpose(Image.open(BytesIO(data)))  # photos de téléphone : respecte l'orientation
    return [b.text.strip() for b in zxingcpp.read_barcodes(img.convert("RGB"), formats=zxingcpp.BarcodeFormat.QRCode)]


def ref_file_path(name: str | None) -> Path | None:
    """Chemin d'un fichier du registre, refusé s'il sort du dossier."""
    if not name:
        return None
    p = (REF_DIR / name).resolve()
    return p if p.is_file() and p.is_relative_to(REF_DIR.resolve()) else None


def load_references() -> list[dict]:
    """Relu à chaque appel : une facture ajoutée au registre est prise en compte sans redémarrer."""
    if not REF_FILE.exists():
        return []
    refs = json.loads(REF_FILE.read_text(encoding="utf-8")).get("factures", [])
    for i, ref in enumerate(refs):
        codes = {ref["qr"].strip()} if ref.get("qr") else set()
        img = ref_file_path(ref.get("qr_image"))
        if img:
            codes.update(decode_qr(img.read_bytes()))
        ref["_id"], ref["_codes"] = i, codes
    return refs


def find_reference(codes: list[str]) -> dict | None:
    for ref in load_references():
        if ref["_codes"].intersection(codes):
            return ref
    return None
