"""Editors for the structured and file-based note types."""

import asyncio
import json
from functools import partial
from pathlib import Path

import flet as ft

from Utils.note_types import budget_totals, encode, euro_input, parse_euros, safe_link
from Utils.store import MAX_ATTACHMENT_BYTES
from Utils.table import COLUMN_TYPES, cell_label, convert_column, parse_cell, table_columns


PEOPLE_FIELDS = (
    ("name", "Name", ()),
    ("status", "Zusage", ("Offen", "Zugesagt", "Abgesagt")),
    ("details", "Zusätzliche Angaben", ()),
)
LINK_FIELDS = (("title", "Titel", ()), ("url", "Webadresse", ()))
IDEA_FIELDS = (
    ("title", "Idee", ()),
    ("status", "Status", ("Neu", "Geplant", "In Arbeit", "Erledigt", "Verworfen")),
    ("rating", "Bewertung", ("Unbewertet", "1", "2", "3", "4", "5")),
    ("details", "Beschreibung", ()),
)
COST_FIELDS = (
    ("title", "Bezeichnung", ()),
    ("type", "Kategorie", ("Ausgabe", "Einnahme")),
    ("cents", "Betrag in Euro", ()),
)


def editor_list(controls):
    return ft.ListView(controls, expand=True, spacing=8)


class StructuredEditor:
    def __init__(self, app, row, on_body=None):
        self.app = app
        self.row = row
        self.data = json.loads(row["body"])
        self.view = editor_list([])
        self.on_body = on_body or partial(app.queue, row)

    async def save(self):
        self.queue()
        return await self.app.flush()

    def queue(self):
        self.on_body(encode(self.data))

    def item_dialog(self, items, index, fields, title, redraw, validation=None):
        current = items[index] if index is not None else {}
        inputs = {}
        for key, label, options in fields:
            value = current.get(key, options[0] if options else "")
            if key == "cents" and value != "":
                value = euro_input(value)
            if options:
                inputs[key] = ft.Dropdown(
                    label=label, value=value,
                    options=[ft.DropdownOption(key=option) for option in options],
                )
            else:
                inputs[key] = ft.TextField(
                    label=label, value=value, max_length=2000 if key in ("details", "url") else 160,
                    multiline=key == "details", min_lines=2 if key == "details" else None,
                    max_lines=4 if key == "details" else 1,
                )

        async def accept(_):
            values = {key: (control.value or "").strip() for key, control in inputs.items()}
            first = fields[0][0]
            if not values[first]:
                inputs[first].error_text = "Bitte fülle dieses Feld aus."
                inputs[first].update()
                return
            if validation:
                key, transform = validation
                try:
                    values[key] = transform(values[key])
                except ValueError as error:
                    inputs[key].error_text = str(error)
                    inputs[key].update()
                    return
            if index is None:
                items.append(values)
            else:
                items[index] = values
            self.app.page.pop_dialog()
            await self.save()
            redraw()

        self.app.dialog(title, ft.Container(
            ft.Column(list(inputs.values()), tight=True, scroll=ft.ScrollMode.AUTO), width=360,
        ), accept)

    async def remove_item(self, items, index, redraw, _):
        async def confirm(_):
            items.pop(index)
            self.app.page.pop_dialog()
            await self.save()
            redraw()
            self.app.page.update()
        self.app.dialog("Eintrag entfernen?", ft.Text("Der Eintrag wird aus dieser Notiz gelöscht."),
                        confirm, "Entfernen")

    def record_list(self, fields, kind, add_label, subtitle, validation=None, link=False):
        items = self.data

        async def edit(index, _):
            self.item_dialog(items, index, fields, kind, redraw, validation)

        async def open_link(item, _):
            try:
                await self.app.launcher.launch_url(safe_link(item["url"]))
            except Exception as error:
                self.app.notify(f"Der Link konnte nicht geöffnet werden: {error}")

        def redraw():
            self.view.controls = []
            for index, item in enumerate(items):
                buttons = [
                    self.app.icon(ft.Icons.EDIT_OUTLINED, "Bearbeiten", partial(edit, index)),
                    self.app.icon(ft.Icons.CLOSE, "Entfernen", partial(self.remove_item, items, index, redraw)),
                ]
                if link:
                    buttons.insert(0, self.app.icon(ft.Icons.OPEN_IN_NEW, "Link öffnen", partial(open_link, item)))
                self.view.controls.append(ft.Container(ft.Column([
                    ft.Text(item[fields[0][0]], weight=ft.FontWeight.BOLD),
                    ft.Text(subtitle(item), color=self.app.muted, selectable=True),
                    ft.Row(buttons, spacing=0, alignment=ft.MainAxisAlignment.END),
                ], spacing=5), bgcolor=self.app.card, border_radius=8, padding=12))
            self.view.controls.append(ft.TextButton(add_label, icon=ft.Icons.ADD,
                                                    on_click=partial(edit, None)))
        redraw()
        return self.view

    def budget(self):
        model = self.data
        items = model["items"]

        async def edit(index, _):
            self.item_dialog(items, index, COST_FIELDS, "Position", redraw, ("cents", parse_euros))

        async def settings(_):
            budget = ft.TextField(label="Budget in Euro", value=euro_input(model["budget"]))
            people = ft.TextField(label="Teilnehmer", value=str(model["people"]),
                                  keyboard_type=ft.KeyboardType.NUMBER)

            async def accept(_):
                try:
                    cents = parse_euros(budget.value)
                except ValueError as error:
                    budget.error_text = str(error)
                    budget.update()
                    return
                count = people.value.strip()
                if not count.isascii() or not count.isdecimal() or len(count) > 7:
                    people.error_text = "Gib eine ganze Teilnehmerzahl ab 0 ein."
                    people.update()
                    return
                model.update(budget=cents, people=int(count))
                self.app.page.pop_dialog()
                await self.save()
                redraw()

            self.app.dialog("Budget und Teilnehmer", ft.Column([budget, people], tight=True), accept)

        def redraw():
            expenses, income, net, per_person = budget_totals(model)
            summary = [
                self.app.section("Gesamtkosten"),
                ft.Text(f"{euro_input(expenses)} €", size=30, weight=ft.FontWeight.BOLD),
            ]
            if income:
                summary.append(ft.Text(f"Einnahmen {euro_input(income)} € · Netto {euro_input(net)} €",
                                       color=self.app.muted))
            if per_person is not None:
                summary.append(ft.Text(f"{euro_input(per_person)} € pro Person", color=self.app.accent))
            if model["budget"]:
                remaining = model["budget"] - net
                summary.append(ft.Text(f"Budget {euro_input(model['budget'])} € · Verbleibend {euro_input(remaining)} €",
                                       color=self.app.muted))
            self.view.controls = [
                ft.Container(ft.Column(summary, spacing=5), bgcolor=self.app.card, border_radius=8, padding=12),
                self.app.section("Positionen"),
            ]
            for index, item in enumerate(items):
                amount = f"{euro_input(item['cents'])} €"
                self.view.controls.append(ft.Container(ft.Row([
                    ft.Column([ft.Text(item["title"]), ft.Text(item["type"], color=self.app.muted, size=12)],
                              spacing=2, expand=True),
                    ft.Text(amount, color=self.app.accent if item["type"] == "Einnahme" else None),
                    self.app.icon(ft.Icons.EDIT_OUTLINED, "Position bearbeiten", partial(edit, index)),
                    self.app.icon(ft.Icons.CLOSE, "Position entfernen",
                                  partial(self.remove_item, items, index, redraw)),
                ], spacing=2), bgcolor=self.app.card, border_radius=8, padding=8))
            self.view.controls.extend([
                ft.TextButton("Position hinzufügen", icon=ft.Icons.ADD, on_click=partial(edit, None)),
                ft.TextButton(f"Teilnehmer: {model['people']} · Budget bearbeiten",
                              icon=ft.Icons.TUNE, on_click=settings),
            ])

        redraw()
        return self.view

    def table(self):
        rows = self.data["rows"]
        columns = table_columns(self.data["columns"])
        self.data["columns"] = columns

        async def check_cell(row, index, event):
            row[index] = event.control.value
            await self.save()

        async def edit_cell(row, index, _):
            column = columns[index]
            kind = column["type"]
            options = column.get("options", [])
            value = row[index]
            if kind == "choice":
                field = ft.Dropdown(
                    label=column["title"],
                    value=str(options.index(value)) if value in options else "-1",
                    options=[ft.DropdownOption(key="-1", text="Leer"),
                             *(ft.DropdownOption(key=str(i), text=option) for i, option in enumerate(options))],
                )
            else:
                field = ft.TextField(
                    label=column["title"], value=cell_label(value, kind), autofocus=True,
                    multiline=kind == "text", max_lines=5 if kind == "text" else 1,
                    hint_text="TT.MM.JJJJ" if kind == "date" else None,
                )

            async def accept(_):
                try:
                    entered = field.value or ""
                    if kind == "choice":
                        entered = "" if field.value in (None, "-1") else options[int(field.value)]
                    row[index] = parse_cell(entered, column)
                except ValueError as error:
                    field.error_text = str(error)
                    field.update()
                    return
                self.app.page.pop_dialog()
                await self.save()
                redraw()
                self.app.page.update()

            if isinstance(field, ft.TextField) and kind != "text":
                field.on_submit = accept
            self.app.dialog("Zelle bearbeiten", ft.Container(field, width=320), accept)

        async def change_column(index, _):
            original = columns[index] if index is not None else {"title": "", "type": "text"}
            field = ft.TextField(label="Spaltenname",
                                 value=original["title"],
                                 autofocus=True, max_length=100)
            kind = ft.Dropdown(label="Spaltentyp", value=original["type"], options=[
                ft.DropdownOption(key=key, text=label) for key, label in COLUMN_TYPES.items()
            ])
            options = ft.TextField(label="Auswahlwerte", hint_text="Ein Wert pro Zeile",
                                   value="\n".join(original.get("options", [])), multiline=True,
                                   min_lines=2, max_lines=5, visible=kind.value == "choice")
            error_text = ft.Text(color=ft.Colors.ERROR, visible=False)

            async def select_type(_):
                options.visible = kind.value == "choice"
                error_text.visible = False

            kind.on_select = select_type

            async def accept(_):
                title = field.value.strip()
                if not title:
                    field.error_text = "Gib einen Spaltennamen ein."
                    field.update()
                    return
                column = {"title": title, "type": kind.value}
                if kind.value == "choice":
                    choices = list(dict.fromkeys(value.strip() for value in options.value.splitlines()
                                                 if value.strip()))
                    if not choices:
                        options.error_text = "Gib mindestens einen Auswahlwert ein."
                        options.update()
                        return
                    column["options"] = choices
                if index is None:
                    columns.append(column)
                    for row in rows:
                        row.append(None)
                else:
                    if column["type"] != original["type"] or column.get("options") != original.get("options"):
                        try:
                            converted = convert_column(rows, index, column, original["type"])
                        except ValueError as error:
                            error_text.value = str(error)
                            error_text.visible = True
                            error_text.update()
                            return
                        for row, value in zip(rows, converted):
                            row[index] = value
                    columns[index] = column
                self.app.page.pop_dialog()
                await self.save()
                redraw()
                self.app.page.update()

            self.app.dialog("Spalte bearbeiten" if index is not None else "Neue Spalte",
                            ft.Container(ft.Column([field, kind, options, error_text], tight=True,
                                                   scroll=ft.ScrollMode.AUTO), width=360), accept)

        async def remove_column(index, _):
            if len(columns) == 1:
                self.app.notify("Die Tabelle braucht mindestens eine Spalte.")
                return

            async def accept(_):
                columns.pop(index)
                for row in rows:
                    row.pop(index)
                self.app.page.pop_dialog()
                await self.save()
                redraw()
                self.app.page.update()

            self.app.dialog("Spalte entfernen?", ft.Text("Alle Zellen dieser Spalte werden gelöscht."),
                            accept, "Entfernen")

        async def add_row(_):
            rows.append([None] * len(columns))
            await self.save()
            redraw()
            self.app.page.update()

        def table_cell(row, index, column):
            kind = column["type"]
            if kind == "checkbox":
                return ft.DataCell(ft.Container(
                    ft.Checkbox(value=bool(row[index]), tooltip=column["title"],
                                on_change=partial(check_cell, row, index)),
                    alignment=ft.Alignment.CENTER,
                ))
            return ft.DataCell(
                ft.Container(ft.Text(cell_label(row[index], kind), max_lines=2,
                                     overflow=ft.TextOverflow.ELLIPSIS),
                             width=148, alignment=ft.Alignment.CENTER_RIGHT if kind == "number"
                             else ft.Alignment.CENTER_LEFT),
                on_tap=partial(edit_cell, row, index),
            )

        def redraw():
            headings = [ft.DataColumn(ft.Text("#"))]
            for index, column in enumerate(columns):
                headings.append(ft.DataColumn(ft.Row([
                    ft.Column([
                        ft.Text(column["title"], weight=ft.FontWeight.BOLD, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(COLUMN_TYPES[column["type"]], size=11, color=self.app.muted),
                    ], spacing=2, tight=True, expand=True),
                    ft.PopupMenuButton(tooltip="Spaltenoptionen", items=[
                        ft.PopupMenuItem(content="Name und Typ bearbeiten", on_click=partial(change_column, index)),
                        ft.PopupMenuItem(content="Spalte entfernen", on_click=partial(remove_column, index)),
                    ]),
                ], width=148, spacing=0)))
            headings.append(ft.DataColumn(ft.Text("")))
            border = "#42464d" if self.app.dark else "#c4ccd7"
            grid = []
            for row_index, row in enumerate(rows):
                cells = [ft.DataCell(ft.Text(str(row_index + 1), color=self.app.muted))]
                cells.extend(table_cell(row, index, column) for index, column in enumerate(columns))
                cells.append(ft.DataCell(self.app.icon(
                    ft.Icons.CLOSE, "Zeile entfernen", partial(self.remove_item, rows, row_index, redraw),
                )))
                grid.append(ft.DataRow(cells=cells, color=self.app.card if row_index % 2 == 0 else None))
            table = ft.DataTable(
                columns=headings, rows=grid, border=ft.Border.all(1, border),
                horizontal_lines=ft.BorderSide(1, border), vertical_lines=ft.BorderSide(1, border),
                heading_row_color="#252b32" if self.app.dark else "#dce6f3",
                heading_row_height=54, data_row_min_height=44, data_row_max_height=54,
                column_spacing=16, horizontal_margin=10,
            )
            self.view.controls = [
                ft.Row([
                    ft.TextButton("Spalte hinzufügen", icon=ft.Icons.ADD,
                                  on_click=partial(change_column, None)),
                    ft.TextButton("Zeile hinzufügen", icon=ft.Icons.ADD, on_click=add_row),
                ], wrap=True, spacing=4),
                ft.Row([table], scroll=ft.ScrollMode.AUTO),
            ]

        redraw()
        return self.view


def person_details(item):
    return " · ".join(filter(None, (item["status"], item["details"])))


def idea_details(item):
    rating = item["rating"] if item["rating"] == "Unbewertet" else f'{item["rating"]}/5'
    return " · ".join(filter(None, (item["status"], rating, item["details"])))


def people_editor(editor):
    return editor.record_list(PEOPLE_FIELDS, "Person", "Person hinzufügen", person_details)


def links_editor(editor):
    return editor.record_list(LINK_FIELDS, "Link", "Link hinzufügen", lambda item: item["url"],
                              validation=("url", safe_link), link=True)


def ideas_editor(editor):
    return editor.record_list(IDEA_FIELDS, "Idee", "Idee hinzufügen", idea_details)


STRUCTURED_EDITORS = {
    "table": StructuredEditor.table,
    "budget": StructuredEditor.budget,
    "people": people_editor,
    "links": links_editor,
    "ideas": ideas_editor,
}


def file_editor(app, entry, preview_images=False):
    view = editor_list([])

    def store_file(file):
        if file.size > MAX_ATTACHMENT_BYTES:
            raise ValueError(f"{file.name} ist größer als 10 MB.")
        if file.path:
            with Path(file.path).open("rb") as source:
                data = source.read(MAX_ATTACHMENT_BYTES + 1)
        elif file.bytes is not None:
            data = file.bytes
        else:
            raise ValueError(f"{file.name} konnte nicht gelesen werden.")
        app.store.save_attachment(entry, file.name, data)

    async def pick(event):
        event.control.disabled = True
        event.control.update()
        try:
            files = await app.picker.pick_files(allow_multiple=True, with_data=app.page.web)
            failures = []
            added = 0
            for file in files:
                try:
                    await asyncio.to_thread(store_file, file)
                    added += 1
                except (OSError, ValueError) as error:
                    failures.append(f"{file.name}: {error}")
            if app.note == entry:
                redraw()
            if failures:
                app.notify(f"{added} hinzugefügt. " + " · ".join(failures))
        except Exception as error:
            app.notify(f"Dateiauswahl fehlgeschlagen: {error}")
        finally:
            event.control.disabled = False
            app.page.update()

    async def export(attachment, _):
        try:
            name, data = await asyncio.to_thread(app.store.read_attachment, entry, attachment)
            result = await app.picker.save_file(file_name=name, src_bytes=data)
            if result:
                app.notify("Datei gespeichert")
        except Exception as error:
            app.notify(f"Datei konnte nicht gespeichert werden: {error}")

    async def preview(attachment, _):
        try:
            name, data = await asyncio.to_thread(app.store.read_attachment, entry, attachment)
            app.page.show_dialog(ft.AlertDialog(
                title=ft.Text(name),
                content=ft.Container(ft.Image(src=data, fit=ft.BoxFit.CONTAIN,
                                              error_content=ft.Text("Das Bild konnte nicht angezeigt werden.")),
                                     width=520, height=360),
                actions=[ft.TextButton("Schließen", on_click=lambda _: app.page.pop_dialog()),
                         ft.TextButton("Speichern", on_click=partial(export, attachment))],
            ))
        except Exception as error:
            app.notify(f"Bild konnte nicht geöffnet werden: {error}")

    async def remove(attachment, _):
        async def accept(_):
            app.page.pop_dialog()
            await asyncio.to_thread(app.store.remove_attachment, entry, attachment)
            redraw()
        app.dialog("Datei entfernen?", ft.Text("Der Anhang wird aus der Dateisammlung gelöscht."),
                   accept, "Entfernen")

    def redraw():
        view.controls = [
            app.tile(row["name"], ft.Icons.ATTACH_FILE,
                     partial(preview if preview_images and Path(row["name"]).suffix.lower()
                             in (".png", ".jpeg", ".jpg", ".gif", ".webp", ".bmp") else export, row["id"]),
                     f'{max(1, (row["size"] + 1023) // 1024)} KB',
                     trailing=ft.Row([
                         app.icon(ft.Icons.DOWNLOAD, "Datei speichern", partial(export, row["id"])),
                         app.icon(ft.Icons.CLOSE, "Datei entfernen", partial(remove, row["id"])),
                     ], tight=True, spacing=0))
            for row in app.store.attachments(entry)
        ]
        view.controls.append(ft.TextButton("Datei hinzufügen", icon=ft.Icons.ADD, on_click=pick))

    redraw()
    return view
