"""Read label lists from CSV or plain text files."""
from __future__ import annotations

import csv
from pathlib import Path

from .protocol import SERIAL_MARK, Label, ProtocolError

_INT = {"repeat", "length_mm", "text_size", "serial_start", "serial_end"}


def _letter_or_int(v: str) -> int:
    v = v.strip()
    return ord(v) if len(v) == 1 and not v.isdigit() else int(v)


def load_labels(path: str | Path, defaults: dict | None = None) -> list[Label]:
    """Read labels. `defaults` are Label fields for values that the file does not set."""
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    if p.suffix.lower() == ".csv":
        return _from_csv(text, defaults or {})
    return _from_text(text, defaults or {})


def _from_text(text: str, defaults: dict) -> list[Label]:
    """One label per line. Use '|' to split line 1 from line 2. '#' starts a comment."""
    out = []
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        l1, _, l2 = raw.partition("|")
        out.append(Label(line1=l1.strip(), line2=l2.strip(), **defaults))
    return out


def _from_csv(text: str, defaults: dict) -> list[Label]:
    rows = csv.DictReader(text.splitlines())
    if not rows.fieldnames or "line1" not in rows.fieldnames:
        raise ProtocolError("CSV needs a header row with a 'line1' column")
    out = []
    for n, row in enumerate(rows, start=2):
        kw = dict(defaults)
        for k, v in row.items():
            if k is None or v is None or v.strip() == "" or k == "line1":
                continue
            v = v.strip()
            if k in ("serial_start", "serial_end"):
                kw[k] = _letter_or_int(v)
            elif k in _INT:
                kw[k] = int(v)
            else:
                kw[k] = v
        try:
            out.append(Label(line1=(row["line1"] or "").strip(), **kw))
        except TypeError as e:
            raise ProtocolError(f"line {n}: {e}") from e
    return out


__all__ = ["load_labels", "SERIAL_MARK"]
