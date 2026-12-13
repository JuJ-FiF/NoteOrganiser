"""Flet entry point for NoteOrganiser."""

import asyncio
import json
import os
import tempfile
from datetime import date
from functools import partial
from pathlib import Path

import flet as ft

from Screens.projects import ProjectViews, apply_schedule, calendar_editor, combined_editor, schedule_fields
from Screens.specialized import STRUCTURED_EDITORS, StructuredEditor, file_editor
from Utils.note_types import NOTE_TYPES
from Utils.schedule import due_text
from Utils.store import Store
from Utils.updater import check_for_update, download_and_install_update, is_android_runtime
from Utils.version import APP_VERSION


ICONS = {"folder": ft.Icons.FOLDER, "text": ft.Icons.DESCRIPTION_OUTLINED,
         "checklist": ft.Icons.CHECKLIST, "table": ft.Icons.TABLE_CHART_OUTLINED,
         "budget": ft.Icons.EURO, "people": ft.Icons.PEOPLE_OUTLINE,
         "links": ft.Icons.LINK, "files": ft.Icons.ATTACH_FILE,
         "technical": ft.Icons.CODE, "ideas": ft.Icons.LIGHTBULB_OUTLINE,
         "calendar": ft.Icons.EVENT_OUTLINED, "combined": ft.Icons.LAYERS_OUTLINED}
FOLDER_COLORS = ("#72bd91", "#e0a45f", "#9a9ee9", "#6ea6df", "#cf8585")
ACCENT = "#91b5f5"
GREEN = "#82bc9b"


class NotesApp:
    def __init__(self, page, store):
        self.page = page
        self.store = store
        self.mode = "folder"
        self.folder = None
        self.note = None
        self.previous = []
        self.pending = None
        self.timer = None
        self.save_lock = asyncio.Lock()
        self.status = ft.Text(size=12)
        self.picker = ft.FilePicker()
        self.launcher = ft.UrlLauncher()
        self.projects = ProjectViews(self)
        page.services.extend([self.picker, self.launcher])
        page.title = "NoteOrganiser"
        page.padding = 0
        page.theme = ft.Theme(color_scheme_seed="#315e9c")
        page.dark_theme = ft.Theme(color_scheme_seed=ACCENT)
        page.theme_mode = ft.ThemeMode(store.setting("theme", "dark"))
        page.on_keyboard_event = self.keyboard
        page.on_disconnect = self.disconnect
        page.on_connect = self.connect
        page.on_app_lifecycle_state_change = self.lifecycle
        page.on_platform_brightness_change = self.brightness_changed
        page.views[0].on_confirm_pop = self.confirm_back
        if not page.web and page.platform == ft.PagePlatform.WINDOWS:
            page.window.prevent_close = True
            page.window.on_event = self.window_event
        self.render()
        page.run_task(self.automatic_backup)
        self.reminder_task = page.run_task(self.projects.reminder_loop)

    @property
    def dark(self):
        return self.page.theme_mode == ft.ThemeMode.DARK or (
            self.page.theme_mode == ft.ThemeMode.SYSTEM
            and self.page.platform_brightness == ft.Brightness.DARK
        )

    @property
    def muted(self):
        return "#aaaab2" if self.dark else "#535d6a"

    @property
    def card(self):
        return "#22252b" if self.dark else "#ffffff"

    @property
    def accent(self):
        return ACCENT if self.dark else "#315e9c"

    def icon(self, icon, tooltip, action):
        return ft.IconButton(icon=icon, tooltip=tooltip, on_click=action)

    def notify(self, text):
        self.page.show_dialog(ft.SnackBar(ft.Text(text)))

    async def keyboard(self, event):
        if event.alt and event.key == "Arrow Left":
            await self.back(event)

    async def disconnect(self, _):
        self.reminder_task.cancel()
        await self.flush()

    async def connect(self, _):
        if self.reminder_task.done():
            self.reminder_task = self.page.run_task(self.projects.reminder_loop)

    async def lifecycle(self, event):
        if event.state in (ft.AppLifecycleState.SHOW, ft.AppLifecycleState.RESUME):
            await self.projects.check_reminders()
        else:
            await self.flush()

    async def brightness_changed(self, _):
        if self.page.theme_mode == ft.ThemeMode.SYSTEM and await self.flush():
            self.render()

    async def confirm_back(self, _):
        await self.page.views[0].confirm_pop(False)
        if self.previous:
            await self.back(None)

    async def window_event(self, event):
        if event.type == ft.WindowEventType.CLOSE and await self.flush():
            await self.page.window.destroy()

    async def navigate(self, mode, folder=None, note=None, event=None):
        if await self.flush():
            self.previous.append((self.mode, self.folder, self.note))
            self.mode, self.folder, self.note = mode, folder, note
            self.render()

    async def back(self, _):
        if self.previous and await self.flush():
            self.mode, self.folder, self.note = self.previous.pop()
            self.render()

    def breadcrumbs(self, entry):
        parts = []
        while entry is not None:
            row = self.store.get(entry)
            if row is None:
                break
            parts.append(row["title"])
            entry = row["parent"]
        return " / ".join(reversed(parts))

    def render(self):
        self.page.views[0].can_pop = not self.previous
        self.page.bgcolor = "#141619" if self.dark else "#eef1f6"
        row = self.store.get(self.note if self.note is not None else self.folder)
        titles = {"favorites": "Favoriten", "recent": "Zuletzt bearbeitet",
                  "search": "Suche", "settings": "Einstellungen", "trash": "Papierkorb",
                  "tasks": "Aufgaben", "calendar": "Termine", "templates": "Vorlagen"}
        title = row["title"] if row else titles.get(self.mode, "NoteOrganiser")
        header = []
        if self.previous:
            header.append(self.icon(ft.Icons.ARROW_BACK, "Zurück", self.back))
        header.append(ft.Text(title, size=27, weight=ft.FontWeight.BOLD, expand=True,
                              max_lines=1, overflow=ft.TextOverflow.ELLIPSIS))
        if self.mode == "folder" and row is None:
            header.append(self.icon(ft.Icons.SETTINGS_OUTLINED, "Einstellungen",
                                    partial(self.navigate, "settings", None, None)))
        if row:
            header.append(self.menu(row))
        content = ft.Column([ft.Row(header)], spacing=12, expand=True)
        if row and row["parent"] is not None:
            content.controls.append(ft.Text(self.breadcrumbs(row["id"]), color=self.muted, size=12))
        if self.mode == "note":
            content.controls.extend(self.editor(row))
        elif self.mode == "settings":
            content.controls.append(ft.ListView(self.settings(), expand=True, spacing=8))
        elif self.mode == "search":
            results = ft.ListView(expand=True, spacing=6)
            content.controls.extend([self.search_box(results), results])
        elif self.mode in ("tasks", "calendar"):
            content.controls.append(self.projects.schedule_list(self.mode))
        elif self.mode == "templates":
            content.controls.append(self.projects.templates())
        else:
            content.controls.append(self.collection())
        if self.mode == "folder":
            content.controls.append(ft.Row([
                ft.FloatingActionButton(icon=ft.Icons.ADD, tooltip="Neu", bgcolor=self.accent,
                                        foreground_color="#14223a" if self.dark else "#ffffff",
                                        on_click=self.new_dialog)
            ], alignment=ft.MainAxisAlignment.END))
        self.page.controls[:] = [
            ft.SafeArea(ft.Container(content=content, padding=16, width=740, expand=True),
                        expand=True)
        ]
        self.page.horizontal_alignment = ft.CrossAxisAlignment.CENTER
        self.page.update()

    def section(self, name):
        return ft.Container(ft.Text(name.upper(), size=12, color=self.muted), padding=4)

    def tile(self, title, icon, action, subtitle=None, color=None, trailing=None):
        return ft.Container(
            bgcolor=self.card,
            border_radius=8,
            content=ft.ListTile(
                leading=ft.Icon(icon, color=color or self.accent),
                title=ft.Text(title, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                subtitle=ft.Text(subtitle, color=self.muted, size=12) if subtitle else None,
                trailing=trailing or ft.Icon(ft.Icons.CHEVRON_RIGHT, color=self.muted),
                on_click=action,
            ),
        )

    def collection(self):
        items = []
        if self.mode == "folder" and self.folder is None:
            items.extend([
                self.tile("Notizen durchsuchen", ft.Icons.SEARCH,
                          partial(self.navigate, "search", None, None)),
                self.section("Schnellzugriff"),
                self.tile("Favoriten", ft.Icons.STAR_BORDER,
                          partial(self.navigate, "favorites", None, None)),
                self.tile("Zuletzt bearbeitet", ft.Icons.HISTORY,
                          partial(self.navigate, "recent", None, None)),
                ft.Row([
                    ft.TextButton(label, icon=icon, on_click=partial(self.navigate, mode, None, None))
                    for label, icon, mode in [
                        ("Aufgaben", ft.Icons.CHECKLIST, "tasks"),
                        ("Termine", ft.Icons.EVENT_OUTLINED, "calendar"),
                        ("Vorlagen", ft.Icons.FOLDER_COPY_OUTLINED, "templates"),
                    ]
                ], wrap=True, spacing=0),
                self.section("Meine Ordner"),
            ])
        if self.mode == "trash":
            rows = self.store.entries(mode="trash")
            if rows:
                items.append(ft.TextButton("Papierkorb leeren", on_click=self.empty_trash))
            items.extend(self.entry_tile(row) for row in rows)
        else:
            rows = self.store.entries(self.folder, self.mode)
            if self.mode == "folder":
                folders = [row for row in rows if row["kind"] == "folder"]
                notes = [row for row in rows if row["kind"] != "folder"]
                if self.folder is not None:
                    summary = self.projects.summary(self.folder)
                    if summary:
                        items.append(summary)
                if self.folder is not None and folders:
                    items.append(self.section("Unterordner"))
                items.extend(self.entry_tile(row) for row in folders)
                if notes:
                    items.append(self.section("Notizen"))
                    items.extend(self.entry_tile(row) for row in notes)
            else:
                items.extend(self.entry_tile(row) for row in rows)
        if not rows:
            text = "Über + kannst du neue Inhalte anlegen." if self.mode == "folder" else "Keine Einträge vorhanden."
            items.append(ft.Text(text, color=self.muted))
        return ft.ListView(items, expand=True, spacing=6)

    def entry_tile(self, row):
        entry, kind = row["id"], row["kind"]
        subtitle = NOTE_TYPES[kind]
        color = self.accent
        if kind == "folder":
            if self.mode != "trash":
                folders = row["folder_count"]
                notes = row["note_count"]
                subtitle = " · ".join(filter(None, [
                    "Projekt" if row["project"] else "",
                    f"{folders} Unterordner" if folders else "",
                    f"{notes} {'Notiz' if notes == 1 else 'Notizen'}" if notes else "",
                ])) or "Leerer Ordner"
            color = FOLDER_COLORS[(entry - 1) % len(FOLDER_COLORS)] if self.dark else "#315e9c"
            action = partial(self.navigate, "folder", entry, None)
        else:
            action = partial(self.navigate, "note", row["parent"], entry)
            if kind == "checklist":
                tasks = json.loads(row["body"])
                subtitle += f' · {sum(task["done"] for task in tasks)}/{len(tasks)}'
        if self.mode == "trash":
            action = partial(self.restore, entry)
        return self.tile(row["title"], ICONS[kind], action, subtitle, color, self.menu(row))

    def menu(self, row):
        entry = row["id"]
        if row["deleted"]:
            actions = [
                ("Wiederherstellen", ft.Icons.RESTORE, partial(self.restore, entry)),
                ("Endgültig löschen", ft.Icons.DELETE_FOREVER, partial(self.purge, entry)),
            ]
        else:
            favorite = "Aus Favoriten entfernen" if row["favorite"] else "Zu Favoriten"
            actions = [
                (favorite, ft.Icons.STAR_BORDER, partial(self.favorite, entry)),
                ("Umbenennen", ft.Icons.EDIT, partial(self.rename, entry)),
                ("Verschieben", ft.Icons.DRIVE_FILE_MOVE_OUTLINE, partial(self.move, entry)),
                ("In den Papierkorb", ft.Icons.DELETE_OUTLINE, partial(self.trash, entry)),
            ]
            if row["kind"] == "folder":
                project = "Projektmarkierung entfernen" if row["project"] else "Als Projekt markieren"
                actions[1:1] = [
                    (project, ft.Icons.WORK_OUTLINE, partial(self.projects.toggle_project, entry)),
                    ("Als Vorlage speichern", ft.Icons.FOLDER_COPY_OUTLINED,
                     partial(self.projects.save_template, entry)),
                ]
            elif row["kind"] != "files":
                actions.insert(1, ("Versionsverlauf", ft.Icons.HISTORY,
                                    partial(self.projects.revision_history, entry)))
        return ft.PopupMenuButton(tooltip="Weitere Aktionen", items=[
            ft.PopupMenuItem(content=label, icon=icon, on_click=action)
            for label, icon, action in actions
        ])

    def search_box(self, results):
        async def change(event):
            query = event.control.value.strip()
            rows = self.store.entries(mode="search", query=query) if query else []
            results.controls = [self.entry_tile(row) for row in rows]
            if query and not rows:
                results.controls.append(ft.Text("Keine Treffer", color=self.muted))
            results.update()
        return ft.TextField(hint_text="Notizen durchsuchen", prefix_icon=ft.Icons.SEARCH,
                            autofocus=True, on_change=change)

    def dialog(self, title, content, accept, label="Speichern"):
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text(title), content=content,
            actions=[
                ft.TextButton("Abbrechen", on_click=lambda _: self.page.pop_dialog()),
                ft.TextButton(label, on_click=accept),
            ],
        ))

    async def new_dialog(self, _):
        name = ft.TextField(label="Name", autofocus=True, max_length=160)
        kind = ft.Dropdown(label="Typ", value="folder", options=[
            ft.DropdownOption(key=key, text=label) for key, label in NOTE_TYPES.items()
        ])
        async def accept(_):
            if not name.value.strip():
                name.error_text = "Bitte gib einen Namen ein."
                name.update()
                return
            entry = self.store.add(self.folder, kind.value, name.value.strip())
            self.page.pop_dialog()
            if kind.value == "folder":
                await self.navigate("folder", entry)
            else:
                await self.navigate("note", self.folder, entry)
        name.on_submit = accept
        self.dialog("Neu erstellen", ft.Column([kind, name], tight=True), accept, "Erstellen")

    async def rename(self, entry, _):
        if not await self.flush():
            return
        row = self.store.get(entry)
        name = ft.TextField(label="Name", value=row["title"], autofocus=True, max_length=160)
        async def accept(_):
            if not name.value.strip():
                name.error_text = "Bitte gib einen Namen ein."
                name.update()
                return
            self.store.edit(entry, name.value.strip(), row["body"])
            self.page.pop_dialog()
            self.render()
        name.on_submit = accept
        self.dialog("Umbenennen", name, accept)

    async def favorite(self, entry, _):
        if await self.flush():
            self.store.favorite(entry)
            self.render()

    async def move(self, entry, _):
        if not await self.flush():
            return
        folders = self.store.entries(mode="folders")
        row = self.store.get(entry)
        excluded = {entry}
        for folder in folders:
            parent = folder["parent"]
            while parent is not None:
                if parent == entry:
                    excluded.add(folder["id"])
                    break
                parent = self.store.get(parent)["parent"]
        target = ft.Dropdown(label="Zielordner", value=str(row["parent"] or 0), options=[
            ft.DropdownOption(key="0", text="Startseite"),
            *(ft.DropdownOption(key=str(f["id"]), text=self.breadcrumbs(f["id"]))
              for f in folders if f["id"] not in excluded),
        ])
        async def accept(_):
            try:
                self.store.move(entry, int(target.value) or None)
            except ValueError as error:
                target.error_text = str(error)
                target.update()
                return
            self.page.pop_dialog()
            if self.note == entry:
                self.folder = int(target.value) or None
            self.render()
        self.dialog("Verschieben", target, accept, "Verschieben")

    async def trash(self, entry, _):
        if not await self.flush():
            return
        self.store.trash(entry)
        if entry in (self.folder, self.note):
            self.previous = []
            self.mode, self.folder, self.note = "folder", None, None
        self.render()

    async def restore(self, entry, _):
        self.store.restore(entry)
        self.render()
        self.notify("Wiederhergestellt")

    async def purge(self, entry, _):
        async def accept(_):
            self.store.purge(entry)
            self.page.pop_dialog()
            self.render()
        self.dialog("Endgültig löschen?", ft.Text("Die ausgewählten Inhalte werden dauerhaft entfernt."),
                    accept, "Löschen")

    async def empty_trash(self, event):
        await self.purge(None, event)

    async def flush(self):
        async with self.save_lock:
            while self.pending is not None:
                values = self.pending
                try:
                    await asyncio.to_thread(self.store.edit, *values)
                except Exception as error:
                    self.status.value = f"Speichern fehlgeschlagen: {error}"
                    self.page.update()
                    return False
                if self.pending is values:
                    self.pending = None
            self.status.value = "Automatisch gespeichert"
            return True

    async def delayed_save(self):
        await asyncio.sleep(0.45)
        await self.flush()
        self.page.update()

    def queue(self, row, body):
        self.pending = (row["id"], row["title"], body)
        self.status.value = "Speichert …"
        if self.timer and not self.timer.done():
            # Only cancel the wait. Once writing starts the shared lock owns it.
            if not self.save_lock.locked():
                self.timer.cancel()
        self.timer = self.page.run_task(self.delayed_save)

    def editor(self, row):
        self.status = ft.Text("Automatisch gespeichert", size=12, color=self.muted)
        if row["kind"] == "files":
            return [file_editor(self, row["id"])]
        return [self.note_content(row, partial(self.queue, row)), self.status]

    def note_content(self, row, on_body):
        kind = row["kind"]
        if kind in ("text", "technical"):
            field = ft.TextField(value=row["body"], multiline=True, label="Notiz",
                                 hint_text="Markdown wird unterstützt", min_lines=9, max_lines=22,
                                 text_style=ft.TextStyle(font_family="monospace") if kind == "technical" else None)
            async def change(event):
                on_body(event.control.value)
            field.on_change = change
            preview = ft.Markdown(row["body"], selectable=True,
                                  extension_set=ft.MarkdownExtensionSet.GITHUB_FLAVORED,
                                  code_theme=ft.MarkdownCodeTheme.ATOM_ONE_DARK if self.dark else
                                  ft.MarkdownCodeTheme.GITHUB)
            async def toggle(_):
                preview.value = field.value
                preview.visible = field.visible
                field.visible = not field.visible
                button.content = "Bearbeiten" if preview.visible else "Vorschau"
            preview.visible = False
            button = ft.TextButton("Vorschau", on_click=toggle)
            editor = ft.ListView([button, field, preview], expand=True, spacing=8)
        elif kind == "checklist":
            editor = self.checklist(row, on_body)
        elif kind == "calendar":
            editor = calendar_editor(self, row, on_body)
        elif kind == "combined":
            editor = combined_editor(self, row)
        else:
            editor = STRUCTURED_EDITORS[kind](StructuredEditor(self, row, on_body))
        return editor

    def checklist(self, row, on_body):
        tasks = json.loads(row["body"])
        summary = ft.Text(color=self.muted, size=13)
        progress = ft.ProgressBar(color=GREEN)
        task_list = ft.Column(spacing=4)
        new_task = ft.TextField(label="Aufgabe hinzufügen", expand=True, max_length=300)

        def refresh_progress():
            done = sum(task["done"] for task in tasks)
            progress.value = done / len(tasks) if tasks else 0
            summary.value = f"{done} von {len(tasks)} erledigt"

        async def change_task(task, event):
            task["title"] = event.control.value
            on_body(json.dumps(tasks, ensure_ascii=False))

        async def toggle_task(task, event):
            task["done"] = event.control.value
            refresh_progress()
            on_body(json.dumps(tasks, ensure_ascii=False))
            await self.flush()

        async def remove_task(task, _):
            tasks.remove(task)
            redraw()
            on_body(json.dumps(tasks, ensure_ascii=False))
            await self.flush()

        async def edit_schedule(task, _):
            due, reminder = schedule_fields(task)

            async def accept(_):
                if apply_schedule(task, due, reminder):
                    self.page.pop_dialog()
                    redraw()
                    on_body(json.dumps(tasks, ensure_ascii=False))
                    await self.flush()

            self.dialog("Aufgabe terminieren", ft.Column([due, reminder], tight=True), accept)

        def redraw():
            refresh_progress()
            task_list.controls = [
                ft.Container(ft.Column([ft.Row([
                    ft.Checkbox(value=task["done"], active_color=GREEN,
                                on_change=partial(toggle_task, task)),
                    ft.TextField(value=task["title"], expand=True, border=ft.InputBorder.NONE,
                                 on_change=partial(change_task, task)),
                    self.icon(ft.Icons.EVENT_OUTLINED, "Fälligkeit und Erinnerung",
                              partial(edit_schedule, task)),
                    self.icon(ft.Icons.CLOSE, "Aufgabe entfernen", partial(remove_task, task)),
                ], spacing=2), *([ft.Container(
                    ft.Text(due_text(task["due"]) + (" · Erinnerung" if task.get("remind") else ""),
                            color=self.muted, size=12), padding=ft.Padding.only(left=12, bottom=8),
                )] if task.get("due") else [])], spacing=0), bgcolor=self.card, border_radius=8)
                for task in tasks
            ]

        async def add_task(_):
            title = new_task.value.strip()
            if title:
                tasks.append({"title": title, "done": False})
                new_task.value = ""
                redraw()
                on_body(json.dumps(tasks, ensure_ascii=False))
                await self.flush()

        new_task.on_submit = add_task
        redraw()
        return ft.ListView([summary, progress, task_list, ft.Row([
            new_task, self.icon(ft.Icons.ADD, "Aufgabe hinzufügen", add_task)
        ])], expand=True, spacing=10)

    def settings(self):
        theme = ft.Dropdown(label="Design", value=self.store.setting("theme", "dark"), options=[
            ft.DropdownOption(key=key, text=label)
            for key, label in [("dark", "Dunkel"), ("light", "Hell"), ("system", "System")]
        ])
        async def change(event):
            value = event.control.value
            self.store.set_setting("theme", value)
            self.page.theme_mode = ft.ThemeMode(value)
            self.render()
        theme.on_select = change
        async def change_reminders(event):
            self.store.set_setting("reminders", "on" if event.control.value else "off")
            if event.control.value:
                await self.projects.check_reminders()

        async def change_retention(event):
            self.store.set_setting("revision_limit", event.control.value)

        async def change_backup(event):
            enabled = event.control.value
            self.store.set_setting("automatic_backup", "on" if enabled else "off")
            if enabled:
                await self.automatic_backup()
        return [
            theme,
            ft.Switch(label="Erinnerungen in der geöffneten App",
                      value=self.store.setting("reminders", "on") == "on", on_change=change_reminders),
            ft.Dropdown(label="Versionen je Notiz", value=self.store.setting("revision_limit", "20"),
                        options=[ft.DropdownOption(key=value) for value in ("10", "20", "50")],
                        on_select=change_retention),
            ft.Switch(label="Automatische lokale Sicherung", value=self.store.setting("automatic_backup", "on") == "on",
                      on_change=change_backup),
            self.tile("Papierkorb", ft.Icons.DELETE_OUTLINE, partial(self.navigate, "trash", None, None)),
            self.tile("Backup exportieren", ft.Icons.DOWNLOAD, self.export_backup),
            self.tile("Backup wiederherstellen", ft.Icons.RESTORE, self.pick_backup),
            self.tile("Nach Updates suchen", ft.Icons.SYSTEM_UPDATE, self.update, f"Version {APP_VERSION}"),
        ]

    async def automatic_backup(self):
        if self.store.setting("automatic_backup", "on") != "on":
            return

        def save():
            directory = self.store.path.parent / "backups"
            directory.mkdir(exist_ok=True)
            path = directory / f"{date.today().isoformat()}.zip"
            if not path.exists():
                self.store.backup(path)
            for old in sorted(directory.glob("????-??-??.zip"), reverse=True)[7:]:
                old.unlink(missing_ok=True)

        try:
            await asyncio.to_thread(save)
        except Exception as error:
            self.notify(f"Automatische Sicherung fehlgeschlagen: {error}")

    def backup_bytes(self):
        with tempfile.TemporaryDirectory(dir=self.store.path.parent) as temp:
            path = Path(temp) / "NoteOrganiser-Backup.zip"
            self.store.backup(path)
            return path.read_bytes()

    async def export_backup(self, _):
        try:
            data = await asyncio.to_thread(self.backup_bytes)
            result = await self.picker.save_file(file_name="NoteOrganiser-Backup.zip", src_bytes=data)
            if result:
                self.notify("Backup gespeichert")
        except Exception as error:
            self.notify(f"Backup fehlgeschlagen: {error}")

    async def pick_backup(self, _):
        try:
            files = await self.picker.pick_files(file_type=ft.FilePickerFileType.CUSTOM,
                                                 allowed_extensions=["zip"], with_data=self.page.web)
        except Exception as error:
            self.notify(f"Dateiauswahl fehlgeschlagen: {error}")
            return
        if not files:
            return

        def restore_file():
            file = files[0]
            if file.path:
                self.store.import_backup(file.path)
            else:
                with tempfile.TemporaryDirectory(dir=self.store.path.parent) as temp:
                    path = Path(temp) / "import.zip"
                    path.write_bytes(file.bytes)
                    self.store.import_backup(path)

        async def accept(_):
            self.page.pop_dialog()
            try:
                await asyncio.to_thread(restore_file)
                self.page.theme_mode = ft.ThemeMode(self.store.setting("theme", "dark"))
                self.previous = []
                self.mode, self.folder, self.note = "folder", None, None
                self.render()
                self.notify("Backup wiederhergestellt")
            except Exception as error:
                self.notify(f"Wiederherstellung fehlgeschlagen: {error}")

        self.dialog("Backup wiederherstellen?", ft.Text(
            "Das Backup ersetzt deine aktuellen Daten. Vorher wird eine lokale Sicherung erstellt."
        ), accept, "Wiederherstellen")

    async def update(self, event):
        event.control.disabled = True
        event.control.update()
        try:
            release = await check_for_update()
        except Exception as error:
            self.notify(f"Updateprüfung fehlgeschlagen: {error}")
            return
        finally:
            event.control.disabled = False
            self.page.update()
        if release is None:
            self.notify("Du verwendest die aktuelle Version.")
            return

        async def accept(_):
            self.page.pop_dialog()
            try:
                if is_android_runtime():
                    result = await download_and_install_update(release["download_url"])
                    if result is None:
                        self.notify("Erlaube die Installation und starte das Update erneut.")
                else:
                    await self.launcher.launch_url(release["release_url"])
            except Exception as error:
                self.notify(f"Update fehlgeschlagen: {error}")

        self.dialog(release["name"], ft.Container(
            ft.Column([ft.Text(release["changelog"], selectable=True)], scroll=ft.ScrollMode.AUTO),
            width=420, height=230,
        ), accept, "Installieren" if is_android_runtime() else "Release öffnen")


def data_path():
    root = os.getenv("FLET_APP_STORAGE_DATA")
    if root:
        return Path(root) / "notes.sqlite"
    return Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share") / "NoteOrganiser" / "notes.sqlite"


async def main(page: ft.Page):
    try:
        store = await asyncio.to_thread(Store, data_path())
    except Exception as error:
        page.add(ft.Text(f"NoteOrganiser konnte die Datenbank nicht öffnen: {error}"))
        return
    NotesApp(page, store)


if __name__ == "__main__":
    ft.run(main)
