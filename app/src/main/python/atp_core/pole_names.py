"""Tolerance-aware Pole worksheet identity helpers.

Pole sheet names are not the same as their C2 display headers.  In the source
VBA, the sheet name supplies the numeric group while C2 is a descriptive
cluster/diameter header (for example ``POLE CLUSTER\\n7/2,5''``).  Keep these
concepts separate and never derive the pole number from the diameter header.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from dataclasses import dataclass


def _pole_token_span(value: str) -> tuple[int, int] | None:
    text = str(value or "").upper()
    # First accept exact token, then tolerate common one-character OCR/typing
    # substitutions while requiring a reasonably close token boundary.
    for match in re.finditer(r"[A-Z0-9]{3,6}", text):
        token = match.group(0).replace("0", "O").replace("1", "I")
        ratio = SequenceMatcher(None, token, "POLE").ratio()
        if token == "POLE" or ratio >= 0.75:
            return match.start(), match.end()
    return None



def normalize_pole_group(value: str) -> str:
    """Normalize user-entered Pole labels to POLE_<size> / POLE_EXT_<size>.

    Accepted examples: ``Pole 72``, ``POLE_72``, ``EXT Pole 94``,
    ``Pole EXT 94``, and ``POLE EXT-94``.
    """
    raw = re.sub(r"\s+", " ", str(value or "").strip().upper())
    if raw in {"POLE_UMUM", "POLE UMUM"}:
        return "POLE_UMUM"
    raw = raw.replace("-", " ").replace("_", " ")
    match = re.fullmatch(r"(?:(?:NEW|EXT)\s+)?POLE\s+(?:NEW\s+|EXT\s+)?(\d{1,4})", raw)
    if not match:
        raise ValueError(f"Format tipe Pole tidak dikenali: {value!r}. Contoh: 'Pole 72' atau 'EXT Pole 94'.")
    digits = match.group(1)
    is_ext = bool(re.search(r"\bEXT\b", raw))
    return f"POLE_{'EXT_' if is_ext else ''}{digits}"


def extract_pole_group(sheet_name: str, header: str | None = None, caption_hint: str | None = None) -> str | None:
    """Mirror VBA ExtractPoleGroup: identity comes from worksheet tab only.

    C2 is a physical Pole type header, not a group identifier. Captions are
    outputs, not identity sources. The optional parameters remain accepted for
    API compatibility but are deliberately ignored.
    """
    name = str(sheet_name or "").strip()
    upper = name.upper()
    is_ext = "EXT" in upper
    span = _pole_token_span(name)
    if span is None:
        return None
    tail = name[span[1]:]
    match = re.search(r"\D*(\d+)", tail)
    if match:
        number = match.group(1)
        return f"POLE_{'EXT_' if is_ext else ''}{number}"
    return "POLE_EXT" if is_ext else "POLE_UMUM"


def pole_base_sheet_name(group_code: str) -> str:
    match = re.fullmatch(r"POLE_(EXT_)?(\d+)", str(group_code).upper())
    if match:
        return f"{'EXT POLE ' if match.group(1) else 'POLE '}{match.group(2)}"
    return str(group_code).replace("_", " ")


def normalized_sheet_key(name: str) -> str:
    """Case/spacing-insensitive key, including ``POLE 73(2)`` variants."""
    value = re.sub(r"\s+", " ", str(name or "").strip()).casefold()
    value = re.sub(r"\s*\((\d+)\)$", r"(\1)", value)
    return value


@dataclass(frozen=True)
class PoleIdentity:
    """Canonical identity shared by Pole grouping, worksheet naming and C2."""
    group_code: str
    number: str
    category: str
    physical_size: str
    sheet_name: str
    c2: str

    @property
    def caption_prefix(self) -> str:
        return "EXT " if self.category == "EXT" else ""


def derive_pole_size(group_code: str) -> str:
    """Derive the default physical size from a two-digit Pole number.

    Pole 75 -> 7/5. Numbers of any other length are ambiguous and require
    an explicit physical_size override.
    """
    code = normalize_pole_group(group_code)
    match = re.fullmatch(r"POLE_(EXT_)?(\d+)", code)
    if not match:
        raise ValueError(f"Identitas Pole tidak valid: {group_code!r}")
    number = match.group(2)
    if len(number) != 2:
        raise ValueError(
            f"Ukuran Pole {number} tidak dapat diturunkan otomatis. "
            "Isi ukuran fisik secara manual, misalnya 9/3 atau 12/5."
        )
    return f"{number[0]}/{number[1]}"


def resolve_pole_identity(
    group_code: str, physical_size: str | None = None,
    physical_header: str | None = None,
) -> PoleIdentity:
    """Resolve all Pole-derived fields once, preventing identity drift."""
    code = normalize_pole_group(group_code)
    if code == "POLE_UMUM":
        if not (physical_header and str(physical_header).strip()):
            raise ValueError("POLE UMUM memerlukan physical_header eksplisit.")
        return PoleIdentity(code, "", "NEW", str(physical_size or ""), "POLE UMUM", str(physical_header).strip())
    match = re.fullmatch(r"POLE_(EXT_)?(\d+)", code)
    if not match:
        raise ValueError(f"Kode Pole tidak dapat dipetakan ke identitas fisik: {group_code}")
    ext, number = match.groups()
    size = str(physical_size or "").strip()
    if not size:
        size = derive_pole_size(code)
    size = re.sub(r"\s+", "", size).replace('’', "'").replace('′', "'")
    size = size.replace('"', '').replace("''", "'")
    if not re.fullmatch(r"\d+(?:[,.]\d+)?/\d+(?:[,.]\d+)?", size):
        raise ValueError(f"Ukuran fisik Pole tidak valid: {physical_size!r}")
    category = "EXT" if ext else "NEW"
    sheet_name = f"{'EXT POLE ' if ext else 'POLE '}{number}"
    c2 = str(physical_header).strip() if physical_header and str(physical_header).strip() else f'POLE CLUSTER {category} {size}\"'
    return PoleIdentity(code, number, category, size, sheet_name, c2)


def pole_physical_header(group_code: str, physical_size: str | None = None, physical_header: str | None = None) -> str:
    """Compatibility wrapper; size defaults to the Pole-number derivation."""
    return resolve_pole_identity(group_code, physical_size, physical_header).c2
