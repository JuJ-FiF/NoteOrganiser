"""Editors for the structured and file-based note types."""

import asyncio
import json
from functools import partial
from pathlib import Path

import flet as ft

from Utils.note_types import budget_totals, encode, euro_input, parse_euros, safe_link
from Utils.store import MAX_ATTACHMENT_BYTES
from Utils.table import COLUMN_TYPES, cell_label, convert_column, parse_cell, sorted_table_rows, table_columns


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
        page = self.app.page
        compact = (page.platform is not None and page.platform.is_mobile()) or (
            page.width is not None and page.width <= 560
        )
        widths = {"checkbox": 78, "date": 88, "number": 84, "choice": 104, "text": 104}
        border = "#42464d" if self.app.dark else "#c4ccd7"

        def column_width(column):
            return column.get("width", widths[column["type"]] if compact else 132)

        async def check_cell(row, index, event):
            row[index] = event.control.value
            await self.save()

        def inline_field(row, index, column):
            kind = column["type"]
            field = ft.TextField(
                value=cell_label(row[index], kind), dense=True, border=ft.NoInputBorder(),
                content_padding=ft.Padding.symmetric(horizontal=4, vertical=4),
                text_size=12 if compact else None,
                text_align=ft.TextAlign.RIGHT if kind == "number" else ft.TextAlign.LEFT,
                multiline=kind == "text", max_lines=2 if kind == "text" else 1,
                shift_enter=kind == "text", hint_text="TT.MM.JJJJ" if kind == "date" else None,
                tooltip=column["title"],
            )

            def validate():
                try:
                    value = row[index] if field.value == cell_label(row[index], kind) else parse_cell(
                        field.value or "", column
                    )
                except ValueError as error:
                    field.bgcolor = "#632b32" if self.app.dark else "#fbe0e3"
                    return str(error)
                field.bgcolor = None
                if row[index] != value:
                    row[index] = value
                    self.queue()
                return None

            async def change(_):
                validate()

            async def finish(_):
                error = validate()
                field.value = cell_label(row[index], kind)
                field.bgcolor = None
                if error:
                    self.app.notify(f"{column['title']}: {error}")
                page.update()
                return error is None

            async def submit(event):
                if not await finish(event):
                    return
                fields = [cell.content for line in table.rows for cell in line.cells
                          if isinstance(cell.content, ft.TextField)]
                position = next((index + 1 for index, cell in enumerate(fields) if cell is field), len(fields))
                if position < len(fields):
                    await fields[position].focus()

            field.on_change = change
            field.on_blur = finish
            field.on_submit = submit
            return field

        def inline_choice(row, index, column):
            options = column["options"]
            value = row[index]

            async def select(event):
                key = event.control.value
                row[index] = None if key in (None, "-1") else options[int(key)]
                await self.save()

            return ft.Dropdown(
                value=str(options.index(value)) if value in options else "-1",
                options=[ft.DropdownOption(key="-1", text="–"),
                         *(ft.DropdownOption(key=str(i), text=option) for i, option in enumerate(options))],
                dense=True, border=ft.NoInputBorder(), tooltip=column["title"],
                content_padding=ft.Padding.symmetric(horizontal=4),
                width=column_width(column), menu_width=max(column_width(column), 160),
                text_size=12 if compact else None, on_select=select,
            )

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
                if "width" in original:
                    column["width"] = original["width"]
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
                redo_columns()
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
                sort = self.data.get("sort")
                if sort and sort["column"] == index:
                    self.data.pop("sort")
                elif sort and sort["column"] > index:
                    sort["column"] -= 1
                self.app.page.pop_dialog()
                await self.save()
                redo_columns()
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
                                visual_density=ft.VisualDensity.COMPACT if compact else None,
                                on_change=partial(check_cell, row, index)),
                    alignment=ft.Alignment.CENTER, width=column_width(column),
                ))
            if kind == "choice":
                return ft.DataCell(inline_choice(row, index, column))
            field = inline_field(row, index, column)
            field.width = column_width(column)
            return ft.DataCell(field)

        async def sort_column(index, _):
            current = self.data.get("sort", {})
            descending = current.get("column") == index and not current["descending"]
            self.data["sort"] = {"column": index, "descending": descending}
            redraw()
            await self.save()
            page.update()

        async def clear_sort(_):
            self.data.pop("sort", None)
            redraw()
            await self.save()
            page.update()

        async def refresh_sort(_):
            redraw()
            page.update()

        reset = ft.IconButton(icon=ft.Icons.SORT, tooltip="Sortierung aufheben",
                              on_click=clear_sort, visible=False)
        refresh = ft.IconButton(icon=ft.Icons.REFRESH, tooltip="Sortierung aktualisieren",
                                on_click=refresh_sort, visible=False)

        def resize_handle(index, column):
            drag = None

            def preview_width(width):
                header = table.columns[index + 1].label
                if header.width == width:
                    return
                header.width = width
                for row in table.rows:
                    cell = row.cells[index + 1].content
                    cell.width = width
                    if isinstance(cell, ft.Dropdown):
                        cell.menu_width = max(width, 160)
                page.update(table)

            async def begin(event):
                nonlocal drag
                drag = (event.global_position.x, column_width(column))

            def drag_width(event):
                start_x, start_width = drag
                return max(78, min(480, round(start_width + event.global_position.x - start_x)))

            async def move(event):
                if drag is not None:
                    preview_width(drag_width(event))

            async def end(event):
                nonlocal drag
                if drag is None:
                    return
                width = drag_width(event)
                drag = None
                preview_width(width)
                if width != column_width(column):
                    column["width"] = width
                    await self.save()

            async def cancel(_):
                nonlocal drag
                if drag is not None:
                    drag = None
                    preview_width(column_width(column))

            return ft.GestureDetector(
                mouse_cursor=ft.MouseCursor.RESIZE_COLUMN, drag_interval=32,
                on_horizontal_drag_start=begin, on_horizontal_drag_update=move,
                on_horizontal_drag_end=end, on_horizontal_drag_cancel=cancel,
                content=ft.Container(
                    ft.Icon(ft.Icons.DRAG_INDICATOR, size=15, color=self.app.muted,
                            offset=ft.Offset(0.5, 0, transform_hit_tests=False)),
                    width=20, height=36, alignment=ft.Alignment.CENTER_RIGHT,
                    bgcolor=ft.Colors.TRANSPARENT,
                    tooltip=f"Breite von {column['title']} ziehen",
                ),
            )

        sort_indicators = []

        def table_headings():
            sort_indicators.clear()
            headings = [ft.DataColumn(ft.Text("#", width=28, text_align=ft.TextAlign.CENTER))]
            for index, column in enumerate(columns):
                arrow = ft.Icon(ft.Icons.UNFOLD_MORE, size=12, color=self.app.muted)
                sort_indicators.append(arrow)
                sort_target = ft.Container(
                    ft.Column([
                        ft.Text(column["title"], weight=ft.FontWeight.BOLD, max_lines=1,
                                size=12 if compact else None, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Row([
                            ft.Text(COLUMN_TYPES[column["type"]], size=10, color=self.app.muted,
                                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                            arrow,
                        ], spacing=1),
                    ], spacing=2, tight=True),
                    expand=True, height=36, alignment=ft.Alignment.CENTER_LEFT,
                    padding=ft.Padding.only(left=8), ink=True, tooltip=f"{column['title']} sortieren",
                    on_click=partial(sort_column, index),
                )
                headings.append(ft.DataColumn(ft.Row([
                    sort_target,
                    ft.PopupMenuButton(tooltip="Spaltenoptionen", padding=0, content=ft.Container(
                        ft.Icon(ft.Icons.MORE_VERT, size=17), width=20, height=36,
                        alignment=ft.Alignment.CENTER,
                    ), items=[
                        ft.PopupMenuItem(content="Name und Typ bearbeiten", on_click=partial(change_column, index)),
                        ft.PopupMenuItem(content="Spalte entfernen", on_click=partial(remove_column, index)),
                    ]),
                    resize_handle(index, column),
                ], width=column_width(column), spacing=0)))
            headings.append(ft.DataColumn(ft.Text("")))
            return headings

        def redo_columns():
            table.columns = table_headings()
            redraw()

        def redraw():
            sort = self.data.get("sort")
            indexes = range(len(rows))
            reset.visible = bool(sort)
            refresh.visible = bool(sort)
            if sort:
                index, descending = sort["column"], sort["descending"]
                indexes = sorted_table_rows(rows, columns[index], index, descending)
            for index, arrow in enumerate(sort_indicators):
                if sort and sort["column"] == index:
                    arrow.icon = ft.Icons.ARROW_DOWNWARD if sort["descending"] else ft.Icons.ARROW_UPWARD
                    arrow.color = self.app.accent
                    arrow.semantics_label = "Absteigend" if sort["descending"] else "Aufsteigend"
                else:
                    arrow.icon = ft.Icons.UNFOLD_MORE
                    arrow.color = self.app.muted
                    arrow.semantics_label = None
            grid = []
            for position, row_index in enumerate(indexes):
                row = rows[row_index]
                cells = [ft.DataCell(ft.Text(str(row_index + 1), color=self.app.muted,
                                            width=28, text_align=ft.TextAlign.CENTER))]
                cells.extend(table_cell(row, index, column) for index, column in enumerate(columns))
                cells.append(ft.DataCell(self.app.icon(
                    ft.Icons.CLOSE, "Zeile entfernen", partial(self.remove_item, rows, row_index, redraw),
                )))
                grid.append(ft.DataRow(cells=cells, color=self.app.card if position % 2 == 0 else None))
            table.rows = grid

        table = ft.DataTable(
            columns=table_headings(), border=ft.Border.all(1, border),
            horizontal_lines=ft.BorderSide(1, border), vertical_lines=ft.BorderSide(1, border),
            heading_row_color="#252b32" if self.app.dark else "#dce6f3",
            heading_row_height=40 if compact else 50,
            data_row_min_height=38 if compact else 44, data_row_max_height=44 if compact else 54,
            column_spacing=0, horizontal_margin=0,
        )
        redraw()
        # Keep the same scrolling control and table mounted while changing their contents.
        self.view.controls = [
            ft.Row([
                ft.TextButton("Spalte +" if compact else "Spalte hinzufügen",
                              on_click=partial(change_column, None)),
                ft.TextButton("Zeile +" if compact else "Zeile hinzufügen", on_click=add_row),
                reset,
                refresh,
            ], wrap=True, spacing=2),
            ft.Row([table], scroll=ft.ScrollMode.AUTO),
        ]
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
