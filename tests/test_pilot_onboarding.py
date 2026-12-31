"""Cross-runtime onboarding on one disposable, loopback-only schema."""

import json
import os
import re
import subprocess
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg import sql

from oppbot.feedback import bind_owner
from oppbot.profile import Profile, load_profile
from oppbot.store import install_schema

DSN = os.environ.get("TEST_DATABASE_URL", "")
LOCAL = re.fullmatch(r"postgresql://tester@127\.0\.0\.1:([0-9]{1,5})/testdb", DSN)
DENO = os.environ.get("DENO_BIN")


@unittest.skipUnless(LOCAL and DENO, "Needs Deno and disposable loopback testdb")
class PilotOnboarding(unittest.TestCase):
    def test_private_launch_to_python_profile(self):
        profile = {
            "version": 2,
            "experience": "early",
            "university": "Example University",
            "graduation_year": 2033,
            "interests": ["mechanical engineering"],
            "skills": ["CAD", "thermodynamics"],
            "windows": [{"start": "2031-04-01", "end": "2031-07-31"}],
            "timezone": "Asia/Singapore",
            "countries": ["Singapore"],
            "source_packs": ["singapore"],
            "categories": ["internship"],
            "ai_mode": "basic",
            "frequency": "off",
        }
        schema = "test_" + uuid.uuid4().hex
        port = LOCAL[1]
        env = {
            k: os.environ[k]
            for k in ("PATH", "HOME", "USER", "DENO_DIR")
            if k in os.environ
        }
        env["TEST_DATABASE_URL"] = DSN
        # Do not inherit libpq service, hostaddr, credentials or app settings.
        with (
            patch.dict(os.environ, env, clear=True),
            psycopg.connect(
                DSN, autocommit=True, hostaddr="127.0.0.1", connect_timeout=5
            ) as db,
        ):
            # The Store session lock must not be held while the Mini App saves.
            with db.transaction():
                install_schema(db, schema, fresh=True)
                self.assertTrue(bind_owner(db, "42"))
                db.execute("""
                    INSERT INTO runtime_settings(singleton,zone,editable,mode)
                    VALUES (true,'UTC',true,'basic')
                """)
                self.assertIsNone(load_profile(db))
            try:
                subprocess.run(
                    [
                        DENO,
                        "run",
                        "--no-lock",
                        "--no-prompt",
                        "--allow-env",
                        f"--allow-net=127.0.0.1:{port}",
                        str(Path(__file__).with_name("pilot_onboarding.mjs")),
                        schema,
                    ],
                    input=json.dumps(profile),
                    text=True,
                    env=env,
                    check=True,
                    timeout=45,
                )
                self.assertEqual(load_profile(db), Profile.parse(profile))
                self.assertEqual(
                    db.execute("SELECT revision FROM owner_profile").fetchone(), (2,)
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM digests").fetchone(), (0,)
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM deliveries").fetchone(), (0,)
                )
            finally:
                db.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
                )
