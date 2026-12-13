"""Stored table columns and lossless conversion between supported cell types."""

import re
from datetime import date, datetime
from decimal import Decimal


COLUMN_TYPES = {
    "text": "Text",
    "number": "Zahl",
    "date": "Datum",
    "checkbox": "Checkbox",
    "choice": "Auswahl",
}


def table_columns(columns):
    return [{"title": column, "type": "text"} if isinstance(column, str) else column
            for column in columns]


def cell_label(value, kind):
    if value is None:
        return ""
    if kind == "checkbox":
        return "Ja" if value else "Nein"
    if kind == "date" and value:
        return date.fromisoformat(value).strftime("%d.%m.%Y")
    if kind == "number":
        return str(value).replace(".", ",")
    return str(value)


def parse_cell(value, column):
    kind = column["type"]
    if value is None:
        return None
    if isinstance(value, bool):
        value = cell_label(value, "checkbox")
    if kind == "text":
        return value
    value = value.strip()
    if not value:
        return None
    if kind == "number":
        if re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", value):
            return value.replace(",", ".")
        raise ValueError("Gib eine Zahl ein, zum Beispiel -12,50.")
    if kind == "date":
        for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                return datetime.strptime(value, pattern).date().isoformat()
            except ValueError:
                continue
        raise ValueError("Gib ein Datum ein, zum Beispiel 15.06.2027.")
    if kind == "checkbox":
        if value.casefold() in {"ja", "true", "1", "x", "✓"}:
            return True
        if value.casefold() in {"nein", "false", "0"}:
            return False
        raise ValueError("Für eine Checkbox sind zum Beispiel Ja, Nein, 1 oder 0 möglich.")
    if value in column["options"]:
        return value
    raise ValueError(f'„{value}“ steht nicht in den Auswahloptionen.')


def convert_column(rows, index, column, previous_type):
    """Validate every cell before replacing a column definition."""
    converted = []
    for position, row in enumerate(rows, start=1):
        try:
            value = row[index]
            if column["type"] in ("text", "choice") and previous_type != "text":
                value = cell_label(value, previous_type)
            converted.append(parse_cell(value, column))
        except ValueError as error:
            raise ValueError(f"Zeile {position}: {error}") from error
    return converted


def sorted_table_rows(rows, column, index, descending=False):
    """Return original row indices in sorted order. Empty cells always come last."""
    kind = column["type"]
    filled = []
    empty = []
    for row_index, row in enumerate(rows):
        value = row[index]
        if value is None or value == "":
            empty.append(row_index)
            continue
        if kind == "number":
            key = Decimal(value)
        elif kind == "checkbox":
            key = value
        else:
            key = value.casefold()
        filled.append((row_index, key))
    filled.sort(key=lambda pair: pair[1], reverse=descending)
    return [row_index for row_index, _ in filled] + empty
