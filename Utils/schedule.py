"""Tasks and appointments stored in checklist and calendar note bodies."""

import json
from datetime import datetime


def parse_due(value):
    value = value.strip()
    if not value:
        return ""
    for pattern in ("%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, pattern).isoformat(timespec="minutes")
        except ValueError:
            continue
    raise ValueError("Gib ein Datum wie 15.06.2027 oder 15.06.2027 18:30 ein.")


def due_text(value):
    if not value:
        return ""
    return datetime.fromisoformat(value).strftime("%d.%m.%Y %H:%M")


def scheduled_groups(kind, body):
    if kind in ("checklist", "calendar"):
        yield None, kind, json.loads(body)
    elif kind == "combined":
        for index, block in enumerate(json.loads(body)):
            yield from ((index, group_kind, items)
                        for _, group_kind, items in scheduled_groups(block["kind"], block["body"]))


def scheduled_items(rows):
    for row in rows:
        for index, kind, items in scheduled_groups(row["kind"], row["body"]):
            for position, item in enumerate(items):
                yield row, index, kind, position, item


def reset_schedule(kind, body):
    """Keep the plan structure when using a template, ready for a new project."""
    if kind in ("checklist", "calendar"):
        items = json.loads(body)
        for item in items:
            item.pop("due", None)
            item.pop("remind", None)
            if kind == "checklist":
                item["done"] = False
        return json.dumps(items, ensure_ascii=False)
    if kind == "combined":
        blocks = json.loads(body)
        for block in blocks:
            block["body"] = reset_schedule(block["kind"], block["body"])
        return json.dumps(blocks, ensure_ascii=False)
    return body
