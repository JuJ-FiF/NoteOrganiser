import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import flet as ft

from main import NotesApp


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_show_and_resume_check_reminders_hide_saves(self):
        projects = SimpleNamespace(check_reminders=AsyncMock())
        app = SimpleNamespace(projects=projects, flush=AsyncMock())
        for state in (ft.AppLifecycleState.SHOW, ft.AppLifecycleState.RESUME, ft.AppLifecycleState.HIDE):
            await NotesApp.lifecycle(app, SimpleNamespace(state=state))
        self.assertEqual(projects.check_reminders.await_count, 2)
        app.flush.assert_awaited_once()
