# NoteOrganiser – Arbeitsanweisungen

- FootballTasker dient als Referenz für Flet-Version, Projektstruktur, Build und Updater. Die Nutzeroberfläche orientiert sich an den Entwürfen aus dem NoteOrganiser-Konzept.
- Flet-Ansicht und Speicherschicht getrennt halten. Für neue Datenbankversionen bestehende Inhalte migrieren und vorher ein verifiziertes Backup erzeugen.
- Daten im plattformgerechten App-Verzeichnis speichern. Änderungen vor dem Verlassen des Editors schreiben und Fehler sichtbar anzeigen.
- Android-Updates nur aus dem Release-Projekt von NoteOrganiser beziehen. Die Versionswerte in pyproject.toml und Utils/version.py gemeinsam pflegen.
- Vor Abschluss die Tests mit `python -m unittest discover -s tests -v` ausführen und betroffene Zielplattformen prüfen.
