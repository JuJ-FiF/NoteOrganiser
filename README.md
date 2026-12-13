# NoteOrganiser

Lokale Flet-App für verschachtelte Ordner und persönliche Organisation.
Die Oberfläche folgt den dunklen Entwürfen aus dem geteilten Konzept und bietet
zusätzlich ein helles Design und die Systemeinstellung.

## Start und Build

Im Projektordner unter Windows mit Python 3.11 oder 3.12:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install flet[all]==1.0.3
flet run
python -m unittest discover -s tests -v
```

Android-APK mit `flet build apk` bauen. Das Projekt verwendet das gemeinsame
Template `../../FletTemplates/NoAndroidNavBar/build` mit dem FileProvider für
APK-Updates. Für einen Windows-Build `flet build windows` ausführen.
Die üblichen Flet-Toolchains für die Zielplattform müssen installiert sein.

## Notiztypen

Neben Markdown und Checklisten gibt es frei konfigurierbare Tabellen,
Kostenplanung mit Einnahmen, Ausgaben, Budget und Pro-Kopf-Betrag,
Personenlisten mit Zusagestatus, Linksammlungen, Dateisammlungen,
technische Notizen mit hervorgehobenen Codeblöcken und Ideensammlungen mit
Status und Bewertung. Dateisammlungen kopieren Anhänge in die lokale Datenbank.
Pro Datei sind 10 MiB möglich, insgesamt 64 MiB inklusive Papierkorb.

Tabellen zeigen Spaltenköpfe, Zeilennummern und ein Raster. Über das Menü im
Spaltenkopf lassen sich Name und Typ ändern. Unterstützt werden Text, Zahl,
Datum, Checkbox und Auswahl mit eigenen Werten. Text, Zahlen und Datum lassen
sich direkt in der Zelle eingeben. Enter wechselt zum nächsten Eingabefeld.
Bei einem inkompatiblen Typwechsel
zeigt die App die betroffene Zeile an und behält die bisherigen Werte bei.
Ein Tipp auf einen Spaltenkopf sortiert auf- oder absteigend. Leere Zellen
stehen am Ende. Während der Eingabe bleiben Zeilen an ihrer Position.
Die Tabellenleiste bietet beim Sortieren Optionen zum Aktualisieren und
Aufheben der Reihenfolge.
Ziehe den Griff an der Trennlinie zwischen zwei Spalten, um die linke
Spalte zu ändern. Die Breite wird pro Spalte gespeichert.

## Projekte und Termine

Ordner können im Menü als Projekt markiert werden. Die Übersicht fasst
Aufgabenfortschritt, Kosten und die nächste Fälligkeit aus dem gesamten Ordnerbaum
zusammen. Projektstatus, globale Aufgaben, Termine und Vorlagen sind unabhängig
vom zuletzt geöffneten Editor zugänglich. Fällige Erinnerungen erscheinen in
der sichtbaren App und werden beim nächsten Öffnen nachgeholt.

Vorlagen übernehmen Unterordner, Notizen und Anhänge. Beim Erstellen eines
neuen Ordners aus einer Vorlage werden erledigte Aufgaben zurückgesetzt und
Termine sowie Erinnerungen für die neue Planung freigegeben. Anhänge in Vorlagen
zählen zum gemeinsamen Speicherlimit. Kombinierte Notizen enthalten sortierbare
Abschnitte und einen Anhangsbereich mit Bildvorschau.

Der Versionsverlauf sichert vor Änderungen den bisherigen Notizstand und
fasst Änderungen innerhalb von fünf Minuten zusammen. Die Zahl der aufbewahrten
Versionen ist einstellbar. Beim Wiederherstellen wird der aktuelle Notizstand
ebenfalls gesichert. Anhänge werden über das ZIP-Backup gesichert.

## Daten und Architektur

- `main.py` verwaltet die Flet-Ansichten, den Navigationsverlauf und die Editor-Ereignisse. Text wird nach einer kurzen Schreibpause gespeichert und vor einem navigationsbedingten Editorwechsel sofort geschrieben.
- `Screens/specialized.py` enthält die zusätzlichen Editoren für Phase 2. `Utils/note_types.py` definiert die Typen und die gemeinsame Verarbeitung ihrer Werte.
- `Utils/store.py` kapselt SQLite. `entries` speichert Ordner und Notizen mit Ordner-ID, Typ und Inhalt. `attachments` speichert Dateiinhalte und `settings` die Benutzereinstellungen. Papierkorbgruppen bewahren zusammen gelöschte Teilbäume.
- Vor der Migration von Datenbanken aus Phase 1 und 2 wird die vorhandene Datenbank als `vor-migration-v3.zip` gesichert. Backups beider Versionen bleiben importierbar. ZIP-Backups der aktuellen Version enthalten Anhänge, Vorlagen und Notizversionen.
- `Utils/updater.py` übernimmt den Release-Check und die APK-Installation aus FootballTasker. NoteOrganiser prüft `JuJ-FiF/NoteOrganiser` und benötigt für Android ein veröffentlichtes Release mit einer kompatibel signierten APK. Unter Windows öffnet der Updater die Release-Seite.
- Flet stellt in der gepackten App den Datenordner bereit. Beim lokalen Windows-Start liegen die Daten unter `%LOCALAPPDATA%\NoteOrganiser`. Automatische Sicherungen entstehen pro Starttag, maximal sieben. Backup-ZIPs enthalten Datenbank, Einstellungen und eine Prüfsumme. Ein Import legt vorher eine zusätzliche lokale Sicherung an.

Auf Android und Windows sind reale Installations- und Picker-Tests vor der
Veröffentlichung einzuplanen. Die Entwicklungsphasen stehen in ROADMAP.md.
