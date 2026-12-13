"""Project overviews, reminders, reusable folders and combined notes."""

import asyncio
import hashlib
import json
import logging
from datetime import datetime
from functools import partial

import flet as ft

from Screens.specialized import StructuredEditor, editor_list, file_editor
from Utils.note_types import NOTE_TYPES, budget_totals, encode, euro_input, initial_body
from Utils.schedule import due_text, parse_due, scheduled_items


BLOCK_TYPES = ("text", "checklist", "table", "budget", "people", "links", "technical", "ideas", "calendar")
LOGGER = logging.getLogger(__name__)


def schedule_fields(item):
    return (
        ft.TextField(label="Datum und Uhrzeit", hint_text="15.06.2027 18:30",
                     value=due_text(item.get("due"))),
        ft.Switch(label="Erinnern, wenn fällig", value=item.get("remind", False)),
    )


def apply_schedule(item, due, reminder):
    try:
        when = parse_due(due.value)
    except ValueError as error:
        due.error_text = str(error)
        due.update()
        return False
    item.update(due=when, remind=bool(when and reminder.value))
    return True


def calendar_editor(app, row, on_body):
    editor = StructuredEditor(app, row, on_body)
    events = editor.data

    async def edit(index, _):
        original = events[index] if index is not None else {}
        title = ft.TextField(label="Termin", value=original.get("title", ""), max_length=160)
        details = ft.TextField(label="Ort und Details", value=original.get("details", ""),
                               multiline=True, max_length=2000)
        due, reminder = schedule_fields(original)

        async def accept(_):
            if not title.value.strip():
                title.error_text = "Gib einen Titel ein."
                title.update()
                return
            item = {"title": title.value.strip(), "details": details.value.strip()}
            if not apply_schedule(item, due, reminder):
                return
            if index is None:
                events.append(item)
            else:
                events[index] = item
            app.page.pop_dialog()
            await editor.save()
            redraw()
            app.page.update()

        app.dialog("Termin bearbeiten" if index is not None else "Neuer Termin",
                   ft.Container(ft.Column([title, due, reminder, details], tight=True,
                                          scroll=ft.ScrollMode.AUTO), width=360), accept)

    def redraw():
        ordered = sorted(enumerate(events), key=lambda pair: pair[1].get("due") or "9999")
        editor.view.controls = [
            app.tile(event["title"], ft.Icons.EVENT_OUTLINED, partial(edit, index),
                     " · ".join(filter(None, (due_text(event.get("due")) or "Ohne Datum",
                                              event.get("details"), "Erinnerung" if event.get("remind") else ""))),
                     trailing=app.icon(ft.Icons.CLOSE, "Termin entfernen",
                                       partial(editor.remove_item, events, index, redraw)))
            for index, event in ordered
        ]
        editor.view.controls.append(ft.TextButton("Termin hinzufügen", icon=ft.Icons.ADD,
                                                 on_click=partial(edit, None)))

    redraw()
    return editor.view


def combined_editor(app, row):
    blocks = json.loads(row["body"])
    selected = 0 if blocks else -1
    selector = ft.Dropdown(label="Abschnitt", expand=True)
    workspace = ft.Column(expand=True)
    bar = ft.Row(spacing=0)

    def queue():
        app.queue(row, encode(blocks))

    def show():
        selector.options = [
            ft.DropdownOption(key=str(index), text=f"{index + 1}. {NOTE_TYPES[block['kind']]}")
            for index, block in enumerate(blocks)
        ] + [ft.DropdownOption(key="files", text="Anhänge")]
        selector.value = "files" if selected == -2 else str(selected) if selected >= 0 else None
        bar.controls = [selector, app.icon(ft.Icons.ADD, "Abschnitt hinzufügen", add)]
        if selected == -2:
            workspace.controls = [file_editor(app, row["id"], preview_images=True)]
        elif selected == -1:
            workspace.controls = [ft.Text("Füge einen Abschnitt hinzu.", color=app.muted)]
        else:
            block = blocks[selected]
            def on_body(body):
                block["body"] = body
                queue()
            workspace.controls = [
                ft.Row([
                    app.icon(ft.Icons.ARROW_UPWARD, "Abschnitt nach oben", partial(reorder, -1)),
                    app.icon(ft.Icons.ARROW_DOWNWARD, "Abschnitt nach unten", partial(reorder, 1)),
                    app.icon(ft.Icons.DELETE_OUTLINE, "Abschnitt entfernen", remove),
                ], alignment=ft.MainAxisAlignment.END, spacing=0),
                app.note_content({**row, **block}, on_body),
            ]

    async def select(event):
        nonlocal selected
        if await app.flush():
            selected = -2 if event.control.value == "files" else int(event.control.value)
            show()

    async def add(_):
        kind = ft.Dropdown(label="Abschnittstyp", value="text",
                           options=[ft.DropdownOption(key=key, text=NOTE_TYPES[key]) for key in BLOCK_TYPES])

        async def accept(_):
            nonlocal selected
            blocks.append({"kind": kind.value, "body": initial_body(kind.value)})
            selected = len(blocks) - 1
            app.page.pop_dialog()
            queue()
            await app.flush()
            show()
            app.page.update()

        app.dialog("Abschnitt hinzufügen", kind, accept, "Hinzufügen")

    async def reorder(delta, _):
        nonlocal selected
        target = selected + delta
        if 0 <= target < len(blocks):
            blocks[selected], blocks[target] = blocks[target], blocks[selected]
            selected = target
            queue()
            await app.flush()
            show()
            app.page.update()

    async def remove(_):
        async def accept(_):
            nonlocal selected
            blocks.pop(selected)
            selected = min(selected, len(blocks) - 1)
            app.page.pop_dialog()
            queue()
            await app.flush()
            show()
            app.page.update()
        app.dialog("Abschnitt entfernen?", ft.Text("Der Abschnitt wird aus der Notiz entfernt."),
                   accept, "Entfernen")

    selector.on_select = select
    show()
    return ft.Column([bar, workspace], spacing=8, expand=True)


class ProjectViews:
    def __init__(self, app):
        self.app = app
        self.store = app.store
        self.show_done = False

    def summary(self, folder):
        app = self.app
        record = self.store.get(folder)
        project = record["project"]
        rows = self.store.subtree(folder) if project else self.store.entries(folder)
        scheduled = list(scheduled_items(rows))
        tasks = [item for _, _, kind, _, item in scheduled if kind == "checklist"]
        dates = [item["due"] for _, _, kind, _, item in scheduled
                 if item.get("due") and not item.get("done") and item["due"] >= datetime.now().isoformat(timespec="minutes")]
        if not project and not tasks:
            return None
        done = sum(item["done"] for item in tasks)
        body = [
            ft.Text("Projektübersicht" if project else "Aufgaben", weight=ft.FontWeight.BOLD),
            ft.Text(f"{done} von {len(tasks)} Aufgaben erledigt", color=app.muted),
            ft.ProgressBar(value=done / len(tasks) if tasks else 0, color="#82bc9b"),
        ]
        if project:
            async def change_status(event):
                self.store.set_project_status(folder, event.control.value)

            body.insert(1, ft.Dropdown(
                label="Projektstatus", value=record["project_status"],
                options=[ft.DropdownOption(key=value) for value in ("Geplant", "In Arbeit", "Pausiert", "Abgeschlossen")],
                on_select=change_status,
            ))
            budgets = [json.loads(row["body"]) for row in rows if row["kind"] == "budget"]
            budgets.extend(json.loads(block["body"]) for row in rows if row["kind"] == "combined"
                           for block in json.loads(row["body"]) if block["kind"] == "budget")
            if budgets:
                totals = [budget_totals(budget) for budget in budgets]
                body.append(ft.Text(f"Projektkosten {euro_input(sum(total[0] for total in totals))} €", color=app.muted))
            subtitle = f"Nächste Fälligkeit: {due_text(min(dates))}" if dates else "Keine anstehenden Termine"
            body.append(ft.Text(subtitle, color=app.muted))
        return ft.Container(ft.Column(body), padding=12, bgcolor=app.card, border_radius=8)

    async def toggle_project(self, entry, _):
        self.store.set_project(entry, not self.store.get(entry)["project"])
        self.app.render()

    def schedule_list(self, mode):
        app = self.app
        tasks_mode = mode == "tasks"
        kind = "checklist" if tasks_mode else "calendar"
        items = [result for result in scheduled_items(self.store.scheduled_entries()) if result[2] == kind]
        items.sort(key=lambda result: (bool(result[-1].get("done")), result[-1].get("due") or "9999",
                                       result[-1]["title"].casefold()))
        if tasks_mode:
            items = [item for item in items if self.show_done or not item[-1].get("done")]

        async def filter_done(event):
            self.show_done = event.control.value
            app.render()

        async def toggle(row, index, position, event):
            try:
                self.store.set_task_done(row["id"], row["body"], index, position, event.control.value)
            except ValueError as error:
                app.notify(str(error))
            app.render()

        controls = [ft.Switch(label="Erledigte anzeigen", value=self.show_done,
                              on_change=filter_done)] if tasks_mode else []
        for row, index, _, position, item in items:
            route = partial(app.navigate, "note", row["parent"], row["id"])
            subtitle = " · ".join(filter(None, (due_text(item.get("due")), app.breadcrumbs(row["id"]))))
            check = ft.Checkbox(value=item["done"], tooltip="Erledigt",
                                on_change=partial(toggle, row, index, position)) if tasks_mode else None
            controls.append(app.tile(item["title"], ft.Icons.CHECKLIST if tasks_mode else ft.Icons.EVENT_OUTLINED,
                                     route, subtitle, trailing=check))
        if not items:
            controls.append(ft.Text("Keine Aufgaben vorhanden." if tasks_mode else "Keine Termine vorhanden.",
                                    color=app.muted))
        return editor_list(controls)

    async def reminder_loop(self):
        while True:
            try:
                await self.check_reminders()
            except Exception:
                LOGGER.debug("Erinnerungen konnten nicht geprüft werden.", exc_info=True)
            await asyncio.sleep(30)

    async def check_reminders(self):
        if not self.app.page.app_visible or self.store.setting("reminders", "on") != "on":
            return
        now = datetime.now().isoformat(timespec="minutes")
        notified = set(json.loads(self.store.setting("notified_reminders", "[]")))
        active = set()
        due = []
        duplicates = {}
        for row, index, _, _, item in scheduled_items(self.store.scheduled_entries()):
            if not (item.get("remind") and item.get("due") and not item.get("done")):
                continue
            identity = encode([row["id"], index, item["title"], item["due"]])
            ordinal = duplicates.get(identity, 0)
            duplicates[identity] = ordinal + 1
            key = hashlib.sha256(f"{identity}:{ordinal}".encode()).hexdigest()
            active.add(key)
            if item["due"] <= now and key not in notified:
                due.append(item["title"])
                notified.add(key)
        if due:
            message = f"Fällig: {', '.join(due[:3])}"
            if len(due) > 3:
                message += f" und {len(due) - 3} weitere"
            self.app.notify(message)
        if due or notified - active:
            self.store.set_setting("notified_reminders", encode(sorted(notified & active)))

    async def save_template(self, entry, _):
        app = self.app
        name = ft.TextField(label="Name der Vorlage", value=self.store.get(entry)["title"], max_length=160)

        async def accept(_):
            if not name.value.strip():
                name.error_text = "Gib der Vorlage einen Namen."
                name.update()
                return
            try:
                await asyncio.to_thread(self.store.create_template, entry, name.value.strip())
            except ValueError as error:
                name.error_text = str(error)
                name.update()
                return
            app.page.pop_dialog()
            app.notify("Vorlage gespeichert")

        app.dialog("Ordner als Vorlage speichern", name, accept)

    def templates(self):
        app = self.app
        items = []
        for template in self.store.templates():
            actions = ft.PopupMenuButton(items=[
                ft.PopupMenuItem(content="Umbenennen", on_click=partial(self.rename_template, template)),
                ft.PopupMenuItem(content="Löschen", on_click=partial(self.remove_template, template)),
            ])
            items.append(app.tile(template["title"], ft.Icons.FOLDER_COPY_OUTLINED,
                                  partial(self.use_template, template), "Ordner aus Vorlage erstellen",
                                  trailing=actions))
        if not items:
            items.append(ft.Text("Ordner lassen sich über ihr Menü als Vorlage speichern.", color=app.muted))
        return editor_list(items)

    async def use_template(self, template, _):
        app = self.app
        name = ft.TextField(label="Name des neuen Ordners", value=template["title"], max_length=160)
        target = ft.Dropdown(label="Zielordner", value="0", options=[
            ft.DropdownOption(key="0", text="Startseite"),
            *(ft.DropdownOption(key=str(row["id"]), text=app.breadcrumbs(row["id"]))
              for row in self.store.entries(mode="folders")),
        ])

        async def accept(_):
            if not name.value.strip():
                name.error_text = "Gib einen Ordnernamen ein."
                name.update()
                return
            try:
                entry = await asyncio.to_thread(self.store.instantiate_template, template["id"],
                                                int(target.value) or None, name.value.strip())
            except ValueError as error:
                target.error_text = str(error)
                target.update()
                return
            app.page.pop_dialog()
            await app.navigate("folder", entry)

        app.dialog("Ordner aus Vorlage", ft.Column([name, target], tight=True), accept, "Erstellen")

    async def rename_template(self, template, _):
        app = self.app
        name = ft.TextField(label="Name", value=template["title"], max_length=160)

        async def accept(_):
            if not name.value.strip():
                name.error_text = "Gib der Vorlage einen Namen."
                name.update()
                return
            self.store.rename_template(template["id"], name.value.strip())
            app.page.pop_dialog()
            app.render()

        app.dialog("Vorlage umbenennen", name, accept)

    async def remove_template(self, template, _):
        app = self.app

        async def confirm(_):
            self.store.remove_template(template["id"])
            app.page.pop_dialog()
            app.render()

        app.dialog("Vorlage löschen?", ft.Text(template["title"]), confirm, "Löschen")

    async def revision_history(self, entry, _):
        app = self.app
        if not await app.flush():
            return

        async def choose(revision, _):
            app.page.pop_dialog()

            async def accept(_):
                try:
                    self.store.restore_revision(entry, revision["id"])
                except ValueError as error:
                    app.notify(str(error))
                    return
                app.page.pop_dialog()
                app.render()
                app.notify("Version wiederhergestellt")

            timestamp = datetime.fromisoformat(revision["created"] + "+00:00").astimezone()
            app.dialog("Version wiederherstellen?", ft.Text(
                f"{revision['title']} · {timestamp:%d.%m.%Y %H:%M}\nDer aktuelle Stand wird im Verlauf gesichert."
            ), accept, "Wiederherstellen")

        controls = [
            app.tile(revision["title"], ft.Icons.HISTORY, partial(choose, revision),
                     datetime.fromisoformat(revision["created"] + "+00:00").astimezone().strftime("%d.%m.%Y %H:%M:%S"))
            for revision in self.store.revisions(entry)
        ]
        app.page.show_dialog(ft.AlertDialog(
            title=ft.Text("Versionsverlauf"),
            content=ft.Container(ft.ListView(controls or [ft.Text("Noch keine ältere Version vorhanden.")],
                                             spacing=4), width=420, height=230),
            actions=[ft.TextButton("Schließen", on_click=lambda _: app.page.pop_dialog())],
        ))
