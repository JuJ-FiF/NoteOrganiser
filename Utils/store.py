"""Local SQLite storage for folders, notes, settings and portable backups."""

import hashlib
import json
import sqlite3
import tempfile
import uuid
import zipfile
from contextlib import contextmanager, closing
from pathlib import Path

from Utils.note_types import NOTE_TYPES, encode, initial_body
from Utils.schedule import reset_schedule

SCHEMA_VERSION = 3
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 64 * 1024 * 1024


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                self.upgrade(db)

    def upgrade(self, db):
        db.execute("PRAGMA foreign_keys=OFF")
        try:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA_VERSION:
                return
            if version not in (0, 1, 2):
                raise ValueError("Die Datenbankversion wird nicht unterstützt.")
            if version:
                self.backup(self.path.parent / f"vor-migration-v{SCHEMA_VERSION}.zip")
            kinds = ", ".join(f"'{kind}'" for kind in NOTE_TYPES)
            db.execute(f"""
                CREATE TABLE entries_next (
                    id INTEGER PRIMARY KEY,
                    parent INTEGER REFERENCES entries_next(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL CHECK(kind IN ({kinds})),
                    title TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '',
                    favorite INTEGER NOT NULL DEFAULT 0,
                    deleted TEXT,
                    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    project INTEGER NOT NULL DEFAULT 0,
                    project_status TEXT NOT NULL DEFAULT 'Geplant'
                )
            """)
            if version:
                fields = "id,parent,kind,title,body,favorite,deleted,updated"
                db.execute(f"INSERT INTO entries_next({fields}) SELECT {fields} FROM entries")
                db.execute("DROP TABLE entries")
            else:
                db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("ALTER TABLE entries_next RENAME TO entries")
            db.execute("CREATE INDEX entries_parent ON entries(parent)")
            db.execute("CREATE INDEX entries_deleted ON entries(deleted)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS attachments (
                    id INTEGER PRIMARY KEY,
                    entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    data BLOB NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS attachments_entry ON attachments(entry_id)")
            db.execute("""
                CREATE TABLE revisions (
                    id INTEGER PRIMARY KEY,
                    entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
                    title TEXT NOT NULL, body TEXT NOT NULL,
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            db.execute("CREATE INDEX revisions_entry ON revisions(entry_id,id DESC)")
            db.execute("CREATE TABLE templates (id INTEGER PRIMARY KEY, title TEXT NOT NULL, tree TEXT NOT NULL)")
            db.execute("""
                CREATE TABLE template_files (
                    template_id INTEGER NOT NULL REFERENCES templates(id) ON DELETE CASCADE,
                    source_id INTEGER NOT NULL, name TEXT NOT NULL, data BLOB NOT NULL
                )
            """)
            db.execute("CREATE INDEX template_files_template ON template_files(template_id,source_id)")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Die Datenbank enthält ungültige Verknüpfungen.")
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.execute("PRAGMA foreign_keys=ON")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, isolation_level="IMMEDIATE")) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def get(self, entry):
        with self.connect() as db:
            return db.execute("SELECT * FROM entries WHERE id=?", (entry,)).fetchone()

    def entries(self, parent=None, mode="folder", query=""):
        with self.connect() as db:
            if mode == "trash":
                return db.execute("""
                    SELECT * FROM entries e WHERE deleted IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM entries p WHERE p.id=e.parent AND p.deleted=e.deleted
                    ) ORDER BY updated DESC
                """).fetchall()
            filters = {
                "folder": ("parent IS ?", (parent,)),
                "folders": ("kind='folder'", ()),
                "favorites": ("favorite=1", ()),
                "recent": ("kind!='folder'", ()),
                "search": ("1=1", ()),
            }
            clause, parameters = filters[mode]
            order = "updated DESC, id DESC" if mode == "recent" else "kind!='folder', title COLLATE NOCASE"
            rows = db.execute(
                f"""
                SELECT e.*,
                    CASE WHEN e.kind IN ('files','combined') THEN (
                        SELECT group_concat(name, ' ') FROM attachments a WHERE a.entry_id=e.id
                    ) END AS attachment_names,
                    (SELECT count(*) FROM entries c WHERE c.parent=e.id
                        AND c.deleted IS NULL AND c.kind='folder') AS folder_count,
                    (SELECT count(*) FROM entries c WHERE c.parent=e.id
                        AND c.deleted IS NULL AND c.kind!='folder') AS note_count
                FROM entries e WHERE deleted IS NULL AND {clause} ORDER BY {order}
                """,
                parameters,
            ).fetchall()
        terms = query.casefold().split()
        if mode == "search":
            return [row for row in rows if all(
                term in self.search_text(row).casefold() for term in terms
            )]
        return rows

    @staticmethod
    def search_text(row):
        body = row["body"]
        if row["kind"] == "files":
            body = row["attachment_names"] or ""
        elif row["kind"] == "combined":
            body = " ".join(
                block["body"] if block["kind"] in ("text", "technical") else
                " ".join(Store.search_values(json.loads(block["body"])))
                for block in json.loads(body)
            ) + " " + (row["attachment_names"] or "")
        elif row["kind"] not in ("folder", "text", "technical"):
            body = " ".join(Store.search_values(json.loads(body)))
        return f'{row["title"]} {body}'

    @staticmethod
    def search_values(value):
        if isinstance(value, dict):
            for item in value.values():
                yield from Store.search_values(item)
        elif isinstance(value, list):
            for item in value:
                yield from Store.search_values(item)
        elif isinstance(value, str):
            yield value

    def add(self, parent, kind, title):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.validate_parent(db, parent)
            return db.execute(
                "INSERT INTO entries(parent,kind,title,body) VALUES(?,?,?,?)",
                (parent, kind, title, initial_body(kind)),
            ).lastrowid

    @staticmethod
    def validate_parent(db, parent, entry=None):
        seen = {entry}
        while parent is not None:
            if parent in seen:
                raise ValueError("Ein Ordner kann nicht in sich selbst verschoben werden.")
            seen.add(parent)
            row = db.execute("SELECT parent,kind,deleted FROM entries WHERE id=?", (parent,)).fetchone()
            if row is None or row["kind"] != "folder" or row["deleted"]:
                raise ValueError("Der Zielordner ist nicht verfügbar.")
            parent = row["parent"]

    def move(self, entry, parent):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.validate_parent(db, parent, entry)
            db.execute("UPDATE entries SET parent=?,updated=CURRENT_TIMESTAMP WHERE id=? AND deleted IS NULL",
                       (parent, entry))

    def edit(self, entry, title, body):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM entries WHERE id=? AND deleted IS NULL", (entry,)).fetchone()
            if row is None:
                raise ValueError("Die Notiz ist nicht mehr verfügbar.")
            if (row["title"], row["body"]) == (title, body):
                return
            self.save_revision(db, row)
            db.execute(
                "UPDATE entries SET title=?,body=?,updated=CURRENT_TIMESTAMP WHERE id=? AND deleted IS NULL",
                (title, body, entry),
            )

    def save_revision(self, db, row, force=False):
        if row["kind"] in ("folder", "files"):
            return
        if not force and db.execute("""
            SELECT 1 FROM revisions WHERE entry_id=? AND created >= datetime('now','-5 minutes')
        """, (row["id"],)).fetchone():
            return
        db.execute("INSERT INTO revisions(entry_id,title,body) VALUES(?,?,?)",
                   (row["id"], row["title"], row["body"]))
        retention = db.execute("SELECT value FROM settings WHERE key='revision_limit'").fetchone()
        limit = int(retention[0]) if retention and retention[0] in ("10","20","50") else 20
        db.execute("""
            DELETE FROM revisions WHERE entry_id=? AND id IN (
                SELECT id FROM revisions WHERE entry_id=? ORDER BY id DESC LIMIT -1 OFFSET ?
            )
        """, (row["id"], row["id"], limit))

    def revisions(self, entry):
        with self.connect() as db:
            return db.execute("SELECT id,title,created FROM revisions WHERE entry_id=? ORDER BY id DESC",
                              (entry,)).fetchall()

    def restore_revision(self, entry, revision):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            snapshot = db.execute("SELECT title,body FROM revisions WHERE id=? AND entry_id=?",
                                  (revision, entry)).fetchone()
            current = db.execute("SELECT * FROM entries WHERE id=? AND deleted IS NULL", (entry,)).fetchone()
            if snapshot is None or current is None:
                raise ValueError("Diese Version ist nicht mehr verfügbar.")
            self.save_revision(db, current, force=True)
            db.execute("UPDATE entries SET title=?,body=?,updated=CURRENT_TIMESTAMP WHERE id=?",
                       (snapshot["title"], snapshot["body"], entry))

    def set_project(self, entry, enabled):
        with self.connect() as db:
            db.execute("UPDATE entries SET project=? WHERE id=? AND kind='folder' AND deleted IS NULL",
                       (enabled, entry))

    def set_project_status(self, entry, status):
        if status not in ("Geplant", "In Arbeit", "Pausiert", "Abgeschlossen"):
            raise ValueError("Unbekannter Projektstatus.")
        with self.connect() as db:
            db.execute("UPDATE entries SET project_status=? WHERE id=? AND project=1 AND deleted IS NULL",
                       (status, entry))

    def subtree(self, entry, db=None):
        if db is None:
            with self.connect() as connection:
                return self.subtree(entry, connection)
        return db.execute("""
            WITH RECURSIVE tree(id, depth) AS (
                SELECT id,0 FROM entries WHERE id=? AND deleted IS NULL
                UNION ALL SELECT e.id,tree.depth+1 FROM entries e JOIN tree ON e.parent=tree.id
                WHERE e.deleted IS NULL
            )
            SELECT e.* FROM tree JOIN entries e USING(id) ORDER BY tree.depth,e.id
        """, (entry,)).fetchall()

    def scheduled_entries(self):
        with self.connect() as db:
            return db.execute("""
                SELECT * FROM entries WHERE deleted IS NULL AND kind IN ('checklist','calendar','combined')
            """).fetchall()

    def set_task_done(self, entry, expected_body, block_index, position, done):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM entries WHERE id=? AND deleted IS NULL", (entry,)).fetchone()
            if row is None or row["body"] != expected_body:
                raise ValueError("Die Aufgabe wurde inzwischen geändert.")
            if block_index is None:
                items = json.loads(expected_body)
            else:
                blocks = json.loads(expected_body)
                items = json.loads(blocks[block_index]["body"])
            items[position]["done"] = done
            body = encode(items)
            if block_index is not None:
                blocks[block_index]["body"] = body
                body = encode(blocks)
            self.save_revision(db, row)
            db.execute("UPDATE entries SET body=?,updated=CURRENT_TIMESTAMP WHERE id=?", (body, entry))

    def templates(self):
        with self.connect() as db:
            return db.execute("SELECT id,title FROM templates ORDER BY title COLLATE NOCASE").fetchall()

    def create_template(self, entry, title):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = self.subtree(entry, db)
            if not rows or rows[0]["kind"] != "folder":
                raise ValueError("Der Ordner ist nicht verfügbar.")
            tree = [{key: row[key] for key in ("id","parent","kind","title","body","project")} for row in rows]
            template = db.execute("INSERT INTO templates(title,tree) VALUES(?,?)",
                                  (title, json.dumps(tree, ensure_ascii=False))).lastrowid
            extra = 0
            for row in rows:
                extra += db.execute("SELECT coalesce(sum(length(data)),0) FROM attachments WHERE entry_id=?",
                                    (row["id"],)).fetchone()[0]
            self.check_attachment_capacity(db, extra)
            db.executemany("""
                INSERT INTO template_files(template_id,source_id,name,data)
                SELECT ?,entry_id,name,data FROM attachments WHERE entry_id=?
            """, [(template, row["id"]) for row in rows])

    def instantiate_template(self, template, parent, title):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.validate_parent(db, parent)
            record = db.execute("SELECT tree FROM templates WHERE id=?", (template,)).fetchone()
            if record is None:
                raise ValueError("Die Vorlage ist nicht mehr verfügbar.")
            extra = db.execute("SELECT coalesce(sum(length(data)),0) FROM template_files WHERE template_id=?",
                               (template,)).fetchone()[0]
            self.check_attachment_capacity(db, extra)
            new_ids = {}
            for index, row in enumerate(json.loads(record["tree"])):
                new_id = db.execute("""
                    INSERT INTO entries(parent,kind,title,body,project) VALUES(?,?,?,?,?)
                """, (new_ids[row["parent"]] if index else parent, row["kind"],
                      row["title"] if index else title,
                      reset_schedule(row["kind"], row["body"]), row["project"])).lastrowid
                new_ids[row["id"]] = new_id
                db.execute("""
                    INSERT INTO attachments(entry_id,name,data)
                    SELECT ?,name,data FROM template_files WHERE template_id=? AND source_id=?
                """, (new_id, template, row["id"]))
            return next(iter(new_ids.values()))

    def rename_template(self, template, title):
        with self.connect() as db:
            db.execute("UPDATE templates SET title=? WHERE id=?", (title, template))

    def remove_template(self, template):
        with self.connect() as db:
            db.execute("DELETE FROM templates WHERE id=?", (template,))

    def favorite(self, entry):
        with self.connect() as db:
            db.execute("UPDATE entries SET favorite=1-favorite WHERE id=? AND deleted IS NULL", (entry,))

    def trash(self, entry):
        with self.connect() as db:
            db.execute("""
                WITH RECURSIVE tree(id) AS (
                    SELECT id FROM entries WHERE id=? AND deleted IS NULL
                    UNION SELECT e.id FROM entries e JOIN tree ON e.parent=tree.id
                    WHERE e.deleted IS NULL
                )
                UPDATE entries SET deleted=? WHERE id IN (SELECT id FROM tree)
            """, (entry, uuid.uuid4().hex))

    def restore(self, entry):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM entries WHERE id=? AND deleted IS NOT NULL", (entry,)).fetchone()
            if row is None:
                return
            try:
                self.validate_parent(db, row["parent"])
            except ValueError:
                db.execute("UPDATE entries SET parent=NULL WHERE id=?", (entry,))
            db.execute("UPDATE entries SET deleted=NULL WHERE deleted=?", (row["deleted"],))

    def purge(self, entry=None):
        with self.connect() as db:
            if entry is None:
                db.execute("DELETE FROM entries WHERE deleted IS NOT NULL")
            else:
                db.execute("DELETE FROM entries WHERE id=? AND deleted IS NOT NULL", (entry,))

    def setting(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row[0] if row else default

    def set_setting(self, key, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))

    def attachments(self, entry):
        with self.connect() as db:
            return db.execute("""
                SELECT id,name,length(data) AS size FROM attachments WHERE entry_id=? ORDER BY id
            """, (entry,)).fetchall()

    def save_attachment(self, entry, name, data):
        if not data or len(data) > MAX_ATTACHMENT_BYTES:
            raise ValueError("Wähle eine Datei zwischen 1 Byte und 10 MB.")
        name = Path(name.replace("\\", "/")).name
        if name in ("", ".", ".."):
            raise ValueError("Der Dateiname ist ungültig.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM entries WHERE id=? AND kind IN ('files','combined') AND deleted IS NULL",
                              (entry,)).fetchone():
                raise ValueError("Die Dateisammlung ist nicht verfügbar.")
            self.check_attachment_capacity(db, len(data))
            db.execute("INSERT INTO attachments(entry_id,name,data) VALUES(?,?,?)", (entry, name, data))
            db.execute("UPDATE entries SET updated=CURRENT_TIMESTAMP WHERE id=?", (entry,))

    @staticmethod
    def check_attachment_capacity(db, extra):
        total = db.execute("""
            SELECT (SELECT coalesce(sum(length(data)),0) FROM attachments)
                 + (SELECT coalesce(sum(length(data)),0) FROM template_files)
        """).fetchone()[0]
        if total + extra > MAX_TOTAL_ATTACHMENT_BYTES:
            raise ValueError("Der Speicher für Anhänge ist voll (64 MB).")

    def read_attachment(self, entry, attachment):
        with self.connect() as db:
            row = db.execute("SELECT name,data FROM attachments WHERE id=? AND entry_id=?",
                             (attachment, entry)).fetchone()
            if row is None:
                raise ValueError("Die Datei ist nicht mehr verfügbar.")
            return row["name"], row["data"]

    def remove_attachment(self, entry, attachment):
        with self.connect() as db:
            db.execute("DELETE FROM attachments WHERE id=? AND entry_id=?", (attachment, entry))
            db.execute("UPDATE entries SET updated=CURRENT_TIMESTAMP WHERE id=?", (entry,))

    def backup(self, destination):
        destination = Path(destination)
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            snapshot = Path(temp) / "notes.sqlite"
            with self.connect() as source, closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
                version = target.execute("PRAGMA user_version").fetchone()[0]
            data = snapshot.read_bytes()
            archive = Path(temp) / "backup.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
                output.writestr("notes.sqlite", data)
                output.writestr("manifest.json", json.dumps({
                    "format": "NoteOrganiser", "schema": version,
                    "sha256": hashlib.sha256(data).hexdigest(),
                }))
            archive.replace(destination)

    def import_backup(self, archive):
        with zipfile.ZipFile(archive) as source:
            names = sorted(source.namelist())
            if names != ["manifest.json", "notes.sqlite"]:
                raise ValueError("Das Backup enthält unerwartete Dateien.")
            if source.getinfo("manifest.json").file_size > 8192 or source.getinfo("notes.sqlite").file_size > 100_000_000:
                raise ValueError("Das Backup überschreitet die zulässige Größe.")
            manifest = json.loads(source.read("manifest.json"))
            snapshot = source.read("notes.sqlite")
        version = manifest.get("schema")
        if version not in (1, 2, SCHEMA_VERSION) or manifest != {"format": "NoteOrganiser", "schema": version,
                        "sha256": hashlib.sha256(snapshot).hexdigest()}:
            raise ValueError("Backup-Version oder Prüfsumme ist ungültig.")
        with tempfile.TemporaryDirectory(dir=self.path.parent) as temp:
            imported = Path(temp) / "notes.sqlite"
            imported.write_bytes(snapshot)
            with closing(sqlite3.connect(imported)) as source:
                if (source.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                        or source.execute("PRAGMA foreign_key_check").fetchone()
                        or source.execute("PRAGMA user_version").fetchone() != (version,)):
                    raise ValueError("Die Datenbank im Backup ist beschädigt.")
                source.execute("SELECT id,parent,kind,title,body,favorite,deleted,updated FROM entries")
                source.execute("SELECT key,value FROM settings")
                if version >= 2:
                    source.execute("SELECT id,entry_id,name,data FROM attachments")
            Store(imported)
            with closing(sqlite3.connect(imported)) as source, self.connect() as target:
                self.backup(self.path.parent / "vor-wiederherstellung.zip")
                source.backup(target)
