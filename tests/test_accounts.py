import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

import main


class AccountTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(TemporaryDirectory())
        stack.enter_context(patch.object(main, "DATABASE", Path(directory) / "test.sqlite3"))
        self.client = stack.enter_context(TestClient(main.app))

    def register(self, name):
        response = self.client.post("/api/register", json={"name": name})
        self.assertEqual(response.status_code, 201)
        return response.json()["id"]

    def test_guest_and_logout(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/api/profile").status_code, 401)
        self.register("Гость")
        cookie = self.client.cookies["hawkins"]
        self.assertEqual(self.client.get("/api/profile").json()["results"], [])
        self.client.post("/api/logout")
        self.assertNotIn("hawkins", self.client.cookies)
        self.client.cookies.set("hawkins", cookie)
        self.assertEqual(self.client.get("/api/profile").status_code, 401)

    def test_history_survives_login_and_is_scoped_to_profile(self):
        user = self.register("Радио")
        first, second = list(main.QUIZ["profiles"])[:2]
        result = {"user_id": user, "attempt": "one", "winner": first, "runner_up": second}
        for _ in range(2):
            self.assertEqual(self.client.post("/api/results", json=result).status_code, 200)
        other = dict(result, attempt="two", winner=second, runner_up=first)
        self.assertEqual(self.client.post("/api/results", json=other).status_code, 200)
        self.client.post("/api/logout")
        self.assertEqual(self.client.post("/api/results", json=result).status_code, 401)
        self.register("Сигнал")
        self.assertEqual(self.client.post("/api/results", json=result).status_code, 401)
        self.assertEqual(self.client.get("/api/profile").json()["results"], [])
        self.client.post("/api/logout")
        self.assertEqual(self.client.post("/api/login", json={"name": " РАДИО "}).status_code, 200)
        profile = self.client.get("/api/profile").json()
        self.assertEqual(profile["name"], "Радио")
        self.assertEqual(
            [(r["winner"], r["runner_up"]) for r in profile["results"]],
            [(second, first), (first, second)],
        )
        self.assertTrue(all(r["created_at"].endswith("Z") for r in profile["results"]))

    def test_unknown_or_duplicate_name(self):
        self.assertEqual(self.client.post("/api/login", json={"name": "Свет"}).status_code, 404)
        self.register("Свет")
        self.assertEqual(self.client.post("/api/register", json={"name": "свет"}).status_code, 409)

    def test_invalid_portrait(self):
        user = self.register("Луч")
        result = {"user_id": user, "attempt": "a", "winner": "unknown", "runner_up": "eleven"}
        self.assertEqual(self.client.post("/api/results", json=result).status_code, 400)
        self.assertEqual(self.client.get("/api/profile").json()["results"], [])
