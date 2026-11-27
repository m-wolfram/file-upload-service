import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app import create_app, scheduler
from database import sqlite3db
from util.check_password import generate_pwd_hash


class AuthTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"SECRET_KEY": "local-test-only"}))
        self.enterContext(patch.object(scheduler, "init_app"))
        self.enterContext(patch.object(scheduler, "start"))
        self.enterContext(patch.object(sqlite3db, "app", None))
        self.app = create_app()
        self.app.config.update(
            TESTING=True,
            DB_PATH=str(directory / "test.db"),
        )
        with closing(sqlite3db.connect_db()) as db, db:
            with self.app.open_resource("database/schema.sql", "r") as schema:
                db.executescript(schema.read())
            db.execute(
                "INSERT INTO users (id, username, password_hash) VALUES (?, ?, ?)",
                (1, "user", generate_pwd_hash("test-password")),
            )


    def sign_in(self, client, **form):
        return client.post(
            "/log_in",
            data={"username": "user", "password": "test-password", **form},
        )

    def test_remember_me_accepts_only_checked_value(self):
        for form, expect_cookie in (({}, False), ({"remember": "False"}, False),
                                    ({"remember": "unexpected"}, False),
                                    ({"remember": "True"}, True)):
            with self.subTest(form=form):
                client = self.app.test_client()
                self.assertEqual(self.sign_in(client, **form).status_code, 302)
                self.assertEqual(client.get_cookie("remember_token") is not None, expect_cookie)
                with client.session_transaction() as session:
                    self.assertEqual(session["_user_id"], "1")


    def test_empty_session_key_refuses_startup(self):
        self.assertEqual(self.app.secret_key, "local-test-only")
        with patch.dict(os.environ, {"SECRET_KEY": ""}):
            with self.assertRaisesRegex(RuntimeError, "SECRET_KEY"):
                create_app()
