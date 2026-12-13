"""Types and values shared by the note store and editors."""

import json
import re
from decimal import Decimal
from urllib.parse import urlsplit


NOTE_TYPES = {
    "folder": "Ordner",
    "text": "Textnotiz",
    "checklist": "Checkliste",
    "table": "Tabelle",
    "budget": "Kostenplanung",
    "people": "Personenliste",
    "links": "Linksammlung",
    "files": "Dateisammlung",
    "technical": "Technische Notiz",
    "ideas": "Ideensammlung",
    "calendar": "Terminplanung",
    "combined": "Kombinierte Notiz",
}

STRUCTURED_DEFAULTS = {
    "checklist": [],
    "table": {"columns": ["Spalte 1"], "rows": []},
    "budget": {"budget": 0, "people": 0, "items": []},
    "people": [],
    "links": [],
    "ideas": [],
    "calendar": [],
    "combined": [],
}


def initial_body(kind):
    if kind not in NOTE_TYPES:
        raise ValueError("Unbekannter Notiztyp.")
    return encode(STRUCTURED_DEFAULTS[kind]) if kind in STRUCTURED_DEFAULTS else ""


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def parse_euros(value):
    value = value.strip()
    if not value:
        return 0
    if not re.fullmatch(r"(?:[0-9]{1,10}|[0-9]{1,3}(?:\.[0-9]{3}){1,3})(?:,[0-9]{1,2})?", value):
        raise ValueError("Gib einen Eurobetrag ein, z. B. 1.250,50.")
    return int(Decimal(value.replace(".", "").replace(",", ".")) * 100)


def euro_input(cents):
    return f"{Decimal(cents) / 100:,.2f}".translate(str.maketrans(",.", ".,"))


def safe_link(value):
    value = value.strip()
    try:
        parts = urlsplit(value)
        if (parts.scheme in ("https", "http") and parts.hostname and not parts.username
                and not parts.password and not any(ch.isspace() or ord(ch) < 32 for ch in value)):
            return value
    except ValueError:
        pass
    raise ValueError("Gib eine vollständige http://- oder https://-Adresse ein.")


def budget_totals(data):
    expenses = sum(item["cents"] for item in data["items"] if item["type"] == "Ausgabe")
    income = sum(item["cents"] for item in data["items"] if item["type"] == "Einnahme")
    net = expenses - income
    people = data["people"]
    per_person = ((2 * abs(net) + people) // (2 * people)) * (-1 if net < 0 else 1) if people else None
    return expenses, income, net, per_person
