# export.py — F-TAGGER-POT (carril utilidades): exportación a CSV
"""Helper puro de exportación (testeable sin GUI)."""
import csv
import io
from typing import Iterable, Sequence

__all__ = ["to_csv_text"]


def to_csv_text(headers: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    """CSV como texto (comillas y comas escapadas por el módulo csv). Se
    escribe con utf-8-sig para que Excel abra los acentos sin ceremonia."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(list(headers))
    for row in rows:
        writer.writerow(["" if value is None else str(value) for value in row])
    return buffer.getvalue()
