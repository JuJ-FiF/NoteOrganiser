import asyncio
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from Utils.note_types import NOTE_TYPES, budget_totals, parse_euros, safe_link
from Utils.schedule import parse_due, scheduled_items
from Utils.store import Store
from Utils.table import cell_label, convert_column, parse_cell, sorted_table_rows, table_columns
from Utils.updater import APP_VERSION, check_for_update, version_tuple


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.store = Store(self.directory / "notes.sqlite")
        self.root = self.store.add(None, "folder", "Fußball")
        self.child = self.store.add(self.root, "folder", "Trainingslager")
        self.note = self.store.add(self.child, "checklist", "Aufgaben")

    def test_move_rejects_cycles_and_preserves_children(self):
        with self.assertRaises(ValueError):
            self.store.move(self.root, self.child)
        self.store.move(self.child, None)
        self.assertIsNone(self.store.get(self.child)["parent"])
        self.assertEqual(self.store.get(self.note)["parent"], self.child)

    def test_nested_trash_and_restore_preserve_earlier_deletions(self):
        hidden = self.store.add(self.child, "text", "Entwurf")
        self.store.trash(hidden)
        self.store.trash(self.root)
        self.assertFalse(self.store.entries(mode="search", query="Aufgaben"))
        self.assertEqual({row["id"] for row in self.store.entries(mode="trash")}, {hidden, self.root})
        self.store.restore(self.root)
        self.assertEqual(self.store.get(self.note)["parent"], self.child)
        self.assertIsNone(self.store.get(self.note)["deleted"])
        self.assertIsNotNone(self.store.get(hidden)["deleted"])

    def test_backup_restores_notes_favorites_and_settings(self):
        self.store.edit(self.note, "Aufgaben", json.dumps([{"title": "Bus buchen", "done": False}]))
        self.store.favorite(self.note)
        self.store.set_setting("theme", "light")
        archive = self.directory / "backup.zip"
        self.store.backup(archive)
        self.store.edit(self.note, "Neu", "[]")
        self.store.set_setting("theme", "dark")
        self.store.import_backup(archive)
        self.assertEqual(self.store.setting("theme"), "light")
        self.assertEqual(self.store.entries(mode="favorites")[0]["id"], self.note)
        self.assertEqual(self.store.entries(mode="search", query="BUS")[0]["id"], self.note)
        self.assertTrue((self.directory / "vor-wiederherstellung.zip").exists())

    def test_unsupported_schema_stays_untouched(self):
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("PRAGMA user_version=9")
        with self.assertRaises(ValueError):
            Store(self.store.path)
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 9)

    def test_existing_database_and_v1_backup_migrate(self):
        path = self.directory / "version1.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE entries (
                    id INTEGER PRIMARY KEY, parent INTEGER REFERENCES entries(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL CHECK(kind IN ('folder','text','checklist')),
                    title TEXT NOT NULL, body TEXT NOT NULL, favorite INTEGER NOT NULL,
                    deleted TEXT, updated TEXT NOT NULL
                );
                CREATE INDEX entries_parent ON entries(parent);
                CREATE INDEX entries_deleted ON entries(deleted);
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO entries VALUES (8,NULL,'folder','Alt','',1,NULL,'2026-01-01');
                INSERT INTO entries VALUES (9,8,'checklist','Liste','[]',0,'gruppe','2026-01-02');
                INSERT INTO settings VALUES ('theme','light');
                PRAGMA user_version=1;
            """)
        upgraded = Store(path)
        self.assertEqual(upgraded.get(9)["deleted"], "gruppe")
        self.assertEqual(upgraded.get(9)["parent"], 8)
        self.assertEqual(upgraded.setting("theme"), "light")
        migration_backup = self.directory / "vor-migration-v3.zip"
        self.assertTrue(migration_backup.is_file())
        self.store.import_backup(migration_backup)
        self.assertEqual(self.store.get(9)["parent"], 8)
        self.assertEqual(self.store.get(8)["favorite"], 1)
        self.assertEqual(self.store.get(self.store.add(8, "budget", "Neu"))["kind"], "budget")

    def test_attachments_survive_trash_restore_and_backup(self):
        entry = self.store.add(self.root, "files", "Material")
        self.store.save_attachment(entry, "../../Plan.pdf", b"pdf bytes")
        attachment = self.store.attachments(entry)[0]
        self.assertEqual(attachment["name"], "Plan.pdf")
        self.assertEqual(self.store.entries(mode="search", query="plan.pdf")[0]["id"], entry)
        self.store.trash(entry)
        self.store.restore(entry)
        backup = self.directory / "files.zip"
        self.store.backup(backup)
        self.store.trash(entry)
        self.store.purge(entry)
        self.assertEqual(self.store.attachments(entry), [])
        self.store.import_backup(backup)
        self.assertEqual(self.store.read_attachment(entry, attachment["id"]), ("Plan.pdf", b"pdf bytes"))

    def test_structured_entries_are_searchable(self):
        for kind in NOTE_TYPES:
            with self.subTest(kind=kind):
                self.store.add(self.root, kind, kind)
        entry = self.store.add(self.root, "people", "Teilnehmer")
        self.store.edit(entry, "Teilnehmer", json.dumps([{"name": "Jürgen", "status": "Zugesagt"}]))
        self.assertEqual([row["id"] for row in self.store.entries(mode="search", query="JÜRGEN")], [entry])

    def test_v2_migration_preserves_attachment_foreign_keys(self):
        path = self.directory / "version2.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE entries (id INTEGER PRIMARY KEY,parent INTEGER REFERENCES entries(id)
                    ON DELETE CASCADE,kind TEXT,title TEXT,body TEXT,favorite INTEGER,deleted TEXT,updated TEXT);
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE attachments (id INTEGER PRIMARY KEY,entry_id INTEGER NOT NULL
                    REFERENCES entries(id) ON DELETE CASCADE,name TEXT,data BLOB);
                CREATE INDEX attachments_entry ON attachments(entry_id);
                INSERT INTO entries VALUES (2,NULL,'files','Ordner','',0,NULL,'2026-01-01');
                INSERT INTO attachments VALUES (5,2,'Plan.txt',x'6162');
                PRAGMA user_version=2;
            """)
        upgraded = Store(path)
        self.assertEqual(upgraded.read_attachment(2, 5), ("Plan.txt", b"ab"))
        self.store.import_backup(self.directory / "vor-migration-v3.zip")
        self.assertEqual(self.store.read_attachment(2, 5), ("Plan.txt", b"ab"))
        upgraded.trash(2)
        upgraded.purge(2)
        self.assertEqual(upgraded.attachments(2), [])

    def test_template_copies_tree_attachments_and_resets_schedule(self):
        self.store.set_project(self.root, True)
        self.store.edit(self.note, "Aufgaben", json.dumps([
            {"title": "Buchen", "done": True, "due": "2027-01-01T10:00", "remind": True},
        ]))
        files = self.store.add(self.child, "files", "Material")
        self.store.save_attachment(files, "Plan.txt", b"plan")
        self.store.create_template(self.root, "Trainingslager")
        template = self.store.templates()[0]["id"]
        self.store.trash(self.root)
        clone = self.store.instantiate_template(template, None, "Neu")
        copied = {row["kind"]: row for row in self.store.subtree(clone)[1:]}
        self.assertTrue(self.store.get(clone)["project"])
        self.assertEqual(json.loads(copied["checklist"]["body"]), [{"title": "Buchen", "done": False}])
        attachment = self.store.attachments(copied["files"]["id"])[0]
        self.assertEqual(self.store.read_attachment(copied["files"]["id"], attachment["id"]), ("Plan.txt", b"plan"))

    def test_combined_task_can_be_completed_from_global_view(self):
        entry = self.store.add(self.root, "combined", "Übersicht")
        body = json.dumps([
            {"kind": "text", "body": "Beschreibung"},
            {"kind": "checklist", "body": json.dumps([{"title": "Planung", "done": False}])},
        ])
        self.store.edit(entry, "Übersicht", body)
        row, block, _, position, item = next(scheduled_items([self.store.get(entry)]))
        self.assertFalse(item["done"])
        self.store.set_task_done(row["id"], row["body"], block, position, True)
        self.assertTrue(next(scheduled_items([self.store.get(entry)]))[-1]["done"])
        with self.assertRaises(ValueError):
            self.store.set_task_done(row["id"], row["body"], block, position, False)

    def test_revision_groups_edits_and_saves_current_on_restore(self):
        entry = self.store.add(None, "text", "Original")
        self.store.edit(entry, "Neu", "Version A")
        self.store.edit(entry, "Neu", "Version B")
        revisions = self.store.revisions(entry)
        self.assertEqual(len(revisions), 1)
        self.store.restore_revision(entry, revisions[0]["id"])
        self.assertEqual(self.store.get(entry)["title"], "Original")
        self.store.restore_revision(entry, self.store.revisions(entry)[0]["id"])
        self.assertEqual(self.store.get(entry)["body"], "Version B")


class SpecializedNoteTests(unittest.TestCase):
    def test_table_sort_is_type_aware_and_keeps_empty_cells_last(self):
        examples = [
            ("number", ["10", None, "-2.50", "2", "2.0"], [2, 3, 4, 0, 1], [0, 3, 4, 2, 1]),
            ("date", ["2027-01-02", "", "2026-12-31"], [2, 0, 1], [0, 2, 1]),
            ("text", ["Zug", "bus", None, "Hotel"], [1, 3, 0, 2], [0, 3, 1, 2]),
            ("checkbox", [True, None, False], [2, 0, 1], [0, 2, 1]),
        ]
        for kind, values, ascending, descending in examples:
            with self.subTest(kind=kind):
                rows = [[value] for value in values]
                column = {"type": kind}
                self.assertEqual(sorted_table_rows(rows, column, 0), ascending)
                self.assertEqual(sorted_table_rows(rows, column, 0, descending=True), descending)
                self.assertEqual([row[0] for row in rows], values)

    def test_existing_table_columns_open_as_text(self):
        table = {"columns": ["Name", "Erledigt"], "rows": [["Bus", "Ja"], ["Hotel", "Nein"]]}
        columns = table_columns(table["columns"])
        self.assertEqual(columns[1], {"title": "Erledigt", "type": "text"})
        self.assertEqual(convert_column(table["rows"], 1, {"type": "checkbox"}, "text"), [True, False])
        self.assertEqual(table["rows"][0], ["Bus", "Ja"])

    def test_incompatible_conversion_leaves_all_rows_untouched(self):
        rows = [["1"], ["Noch offen"], ["0"]]
        with self.assertRaisesRegex(ValueError, "Zeile 2"):
            convert_column(rows, 0, {"type": "checkbox"}, "text")
        self.assertEqual(rows, [["1"], ["Noch offen"], ["0"]])
        with self.assertRaisesRegex(ValueError, "Zeile 1"):
            convert_column([["Offen"]], 0, {"type": "choice", "options": ["Fertig"]}, "choice")

    def test_typed_cells_validate_and_display_local_values(self):
        self.assertEqual(parse_cell("-12,50", {"type": "number"}), "-12.50")
        self.assertEqual(cell_label("-12.50", "number"), "-12,50")
        self.assertEqual(parse_cell("15.06.2027", {"type": "date"}), "2027-06-15")
        self.assertEqual(cell_label("2027-06-15", "date"), "15.06.2027")
        self.assertEqual(convert_column([[True], [False]], 0, {"type": "text"}, "checkbox"), ["Ja", "Nein"])
        self.assertIsNone(parse_cell("", {"type": "date"}))

    def test_local_schedule_parsing(self):
        self.assertEqual(parse_due("15.06.2027 18:30"), "2027-06-15T18:30")
        self.assertEqual(parse_due("15.06.2027"), "2027-06-15T00:00")
        with self.assertRaises(ValueError):
            parse_due("31.02.2027")

    def test_budget_uses_exact_cents_and_rounds_per_person(self):
        self.assertEqual(parse_euros("1.850,00"), 185000)
        self.assertEqual(parse_euros("0,01"), 1)
        with self.assertRaises(ValueError):
            parse_euros("1,234")
        self.assertEqual(budget_totals({"people": 18, "items": [
            {"type": "Ausgabe", "cents": 185000}, {"type": "Einnahme", "cents": 18000},
        ]}), (185000, 18000, 167000, 9278))
        self.assertEqual(budget_totals({"people": 2, "items": [{"type": "Einnahme", "cents": 1}]})[-1], -1)

    def test_links_allow_only_http_and_https(self):
        self.assertEqual(safe_link(" https://example.com/a "), "https://example.com/a")
        for value in ("file:///C:/test", "javascript:alert(1)", "https://", "https://user@host"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                safe_link(value)


class UpdaterTests(unittest.TestCase):
    def test_release_uses_noteorganiser_project(self):
        payload = {"tag_name": f"v{APP_VERSION}-HotFix#1", "assets": [{
            "name": "NoteOrganiser.apk",
            "browser_download_url": "https://github.com/JuJ-FiF/NoteOrganiser/releases/download/v0.2.0/NoteOrganiser.apk",
        }]}
        with patch.dict(os.environ, {"FLET_PLATFORM": "android"}), patch(
            "Utils.updater.urlopen", return_value=io.BytesIO(json.dumps(payload).encode())
        ) as request:
            release = asyncio.run(check_for_update())
        self.assertEqual(request.call_args.args[0].full_url,
                         "https://api.github.com/repos/JuJ-FiF/NoteOrganiser/releases/latest")
        self.assertEqual(release["download_url"], payload["assets"][0]["browser_download_url"])
        self.assertGreater(version_tuple("v0.2.0-HotFix#1"), version_tuple("0.2.0"))


if __name__ == "__main__":
    unittest.main()
