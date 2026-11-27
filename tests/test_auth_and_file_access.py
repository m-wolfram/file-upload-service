import os
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from app import create_app, scheduler
from database import sqlite3db
from util.check_password import generate_pwd_hash


class AuthAndFileAccessTests(unittest.TestCase):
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
            UPLOAD_FOLDER=str(directory),
        )
        now = datetime.now()
        with closing(sqlite3db.connect_db()) as db, db:
            with self.app.open_resource("database/schema.sql", "r") as schema:
                db.executescript(schema.read())
            for user_id, username in ((1, "owner"), (2, "other")):
                db.execute(
                    "INSERT INTO users (id, username, password_hash) VALUES (?, ?, ?)",
                    (user_id, username, generate_pwd_hash("test-password")),
                )
            for filename, privacy in (
                ("private.txt", "Private"),
                ("public.txt", "Public"),
                ("by-link.txt", "By link"),
            ):
                (directory / filename).write_bytes(b"example")
                db.execute(
                    """INSERT INTO files
                        (original_file_name, unique_file_name, size_in_bytes, owner_id,
                         privacy, upload_date, expires)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (filename, filename, 7, 1, privacy, now.isoformat(),
                     (now + timedelta(days=1)).isoformat()),
                )

    def sign_in(self, client, username, **form):
        return client.post(
            "/log_in",
            data={"username": username, "password": "test-password", **form},
        )

    def test_remember_me_accepts_only_checked_value(self):
        for form, expect_cookie in (({}, False), ({"remember": "False"}, False),
                                    ({"remember": "unexpected"}, False),
                                    ({"remember": "True"}, True)):
            with self.subTest(form=form):
                client = self.app.test_client()
                self.assertEqual(self.sign_in(client, "owner", **form).status_code, 302)
                self.assertEqual(client.get_cookie("remember_token") is not None, expect_cookie)
                with client.get("/files/private.txt") as response:
                    self.assertEqual(response.status_code, 200)

    def test_only_the_owner_can_download_private_file(self):
        client = self.app.test_client()
        self.assertEqual(client.get("/files/private.txt").status_code, 403)

        self.sign_in(client, "other")
        self.assertEqual(client.get("/files/private.txt").status_code, 403)

        owner = self.app.test_client()
        self.sign_in(owner, "owner")
        with owner.get("/files/private.txt") as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data, b"example")
            self.assertTrue(response.cache_control.private)
            self.assertTrue(response.cache_control.no_store)

    def test_public_and_link_downloads_still_work_without_sign_in(self):
        client = self.app.test_client()
        for filename in ("public.txt", "by-link.txt"):
            with self.subTest(filename=filename), client.get(f"/files/{filename}") as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data, b"example")

    def test_empty_session_key_refuses_startup(self):
        self.assertEqual(self.app.secret_key, "local-test-only")
        with patch.dict(os.environ, {"SECRET_KEY": ""}):
            with self.assertRaisesRegex(RuntimeError, "SECRET_KEY"):
                create_app()
