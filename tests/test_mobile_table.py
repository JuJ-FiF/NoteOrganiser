import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import flet as ft

from main import NotesApp
from Utils.store import Store


class MobileTableTests(unittest.IsolatedAsyncioTestCase):
    async def test_editing_and_sorting_keep_horizontal_scroller(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "notes.sqlite")
            entry = store.add(None, "table", "Test")
            store.edit(entry, "Test", json.dumps({
                "columns": [{"title": "Artikel", "type": "text"}, {"title": "Kosten", "type": "number"}],
                "rows": [["A", "10"], ["B", "2"], ["C", None]],
            }))

            page = SimpleNamespace(
                platform=ft.PagePlatform.ANDROID, width=390, theme_mode=ft.ThemeMode.DARK,
                update=Mock(), pop_dialog=Mock(),
            )
            app = NotesApp.__new__(NotesApp)
            app.page = page
            app.queue = lambda row, body: store.edit(row["id"], row["title"], body)
            app.dialog = Mock()
            app.notify = Mock()

            async def flush():
                return True

            app.flush = flush
            editor = app.editor(store.get(entry))[0]
            toolbar, scroll = editor.controls
            table = scroll.controls[0]
            self.assertEqual(table.horizontal_margin, 0)
            self.assertEqual(table.column_spacing, 0)
            self.assertEqual(table.heading_row_height, 40)

            number_header = table.columns[2].label
            number_field = table.rows[0].cells[2].content
            sort_target = number_header.controls[0]
            indicator = sort_target.content.controls[1].controls[-1]
            grip = number_header.controls[-1]
            self.assertIsNone(table.columns[2].on_sort)
            self.assertEqual(indicator.icon, ft.Icons.UNFOLD_MORE)
            start = SimpleNamespace(global_position=ft.Offset(200, 0))
            await grip.on_horizontal_drag_start(start)
            await grip.on_horizontal_drag_update(SimpleNamespace(global_position=ft.Offset(260, 0)))
            self.assertEqual(number_header.width, 144)
            self.assertEqual(number_field.width, 144)
            self.assertNotIn("width", json.loads(store.get(entry)["body"])["columns"][1])
            await grip.on_horizontal_drag_end(SimpleNamespace(global_position=ft.Offset(278, 0)))
            self.assertEqual(number_header.width, 162)
            self.assertIs(table.rows[0].cells[2].content, number_field)

            await grip.on_horizontal_drag_start(start)
            await grip.on_horizontal_drag_update(SimpleNamespace(global_position=ft.Offset(-100, 0)))
            self.assertEqual(number_field.width, 78)
            await grip.on_horizontal_drag_cancel(None)
            self.assertEqual(number_field.width, 162)

            await sort_target.on_click(None)
            self.assertEqual(indicator.icon, ft.Icons.ARROW_UPWARD)
            await sort_target.on_click(None)
            self.assertEqual(indicator.icon, ft.Icons.ARROW_DOWNWARD)
            self.assertEqual([row.cells[0].content.value for row in table.rows], ["1", "2", "3"])
            await sort_target.on_click(None)
            self.assertEqual([row.cells[0].content.value for row in table.rows], ["2", "1", "3"])
            field = table.rows[0].cells[2].content
            self.assertIsInstance(field, ft.TextField)
            field.value = "20"
            await field.on_change(None)
            next_field = table.rows[1].cells[1].content
            next_field.focus = AsyncMock()
            await field.on_submit(None)
            next_field.focus.assert_awaited_once()
            self.assertEqual([row.cells[0].content.value for row in table.rows], ["2", "1", "3"])
            app.dialog.assert_not_called()
            await toolbar.controls[3].on_click(None)
            self.assertEqual([row.cells[0].content.value for row in table.rows], ["1", "2", "3"])

            field = table.rows[1].cells[2].content
            field.value = "kein Betrag"
            await field.on_change(None)
            self.assertIsNotNone(field.bgcolor)
            await field.on_blur(None)
            self.assertEqual(field.value, "20")
            app.notify.assert_called_once()

            await toolbar.controls[1].on_click(None)
            await toolbar.controls[2].on_click(None)
            data = json.loads(store.get(entry)["body"])
            self.assertEqual(data["rows"], [["A", "10"], ["B", "20"], ["C", None], [None, None]])
            self.assertEqual(data["columns"][1]["width"], 162)
            self.assertNotIn("sort", data)
            self.assertIs(editor.controls[1], scroll)
            self.assertIs(scroll.controls[0], table)
            reopened = app.editor(store.get(entry))[0].controls[1].controls[0]
            self.assertEqual(reopened.columns[2].label.width, 162)
            self.assertEqual(reopened.rows[0].cells[2].content.width, 162)

            column_definition = {
                "columns": [{"title": "Status", "type": "choice", "options": ["Offen", "Erledigt"]}],
                "rows": [[None]],
            }
            store.edit(entry, "Test", json.dumps(column_definition))
            choice_editor = app.editor(store.get(entry))[0]
            choice = choice_editor.controls[1].controls[0].rows[0].cells[1].content
            self.assertIsInstance(choice, ft.Dropdown)
            choice.value = "1"
            await choice.on_select(SimpleNamespace(control=choice))
            self.assertEqual(json.loads(store.get(entry)["body"])["rows"], [["Erledigt"]])
            app.dialog.assert_not_called()
