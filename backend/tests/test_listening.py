from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_DIR = os.path.dirname(BACKEND_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import app as app_module  # noqa: E402
import config as config_module  # noqa: E402
from db import DB  # noqa: E402
from scripts.build_ecdict import build_dictionary  # noqa: E402
from services.dictionary import DictionaryService, DictionaryUnavailableError  # noqa: E402


SAMPLE_CSV = (
    "word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio\n"
    'deposit,di\'pɒzit,"n. money","n. 存款, 定金",n,2,1,cet4 cet6,3000,2500,d:deposited/s:deposits,,\n'
    'deposited,,,"v. 储存；存放（deposit的过去分词）",v,,,,0,0,0:deposit/1:dp,,\n'
    'depo,,,"n. 仓库",,,,,0,0,,,\n'
    'take part in,,,"参与, 参加",,,,,0,0,,,\n'
)


class StubModelClient:
    def __init__(self, config=None, reply="n. 自定义测试释义", fail=False):
        self.config = config or {}
        self.reply = reply
        self.fail = fail
        self.calls = []

    def chat_completion(self, messages, response_format=None):
        self.calls.append(messages)
        if self.fail:
            raise RuntimeError("upstream model error")
        return self.reply


def _write_sample_csv(dirpath: Path) -> tuple[Path, str]:
    csv_path = dirpath / "ecdict.csv"
    csv_path.write_text(SAMPLE_CSV, encoding="utf-8")
    (dirpath / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    sha = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    return csv_path, sha


class DictionaryBuildAndServiceTests(unittest.TestCase):
    def test_build_dictionary_verifies_sha_preserves_license_and_uses_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir(exist_ok=True)
            csv_path, sha = _write_sample_csv(root / "src")
            out_db = root / "out" / "ecdict.sqlite"

            with self.assertRaises(ValueError):
                build_dictionary(csv_path, out_db, expected_sha256="0" * 64)
            self.assertFalse(out_db.exists())

            info = build_dictionary(csv_path, out_db, expected_sha256=sha)
            self.assertEqual(info["row_count"], 4)
            self.assertTrue(out_db.is_file())
            self.assertTrue((out_db.parent / "LICENSE").is_file())

            conn = sqlite3.connect(str(out_db))
            idx_row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_terms_norm_key'"
            ).fetchone()
            self.assertIsNotNone(idx_row)
            plan = [
                row[-1]
                for row in conn.execute(
                    "EXPLAIN QUERY PLAN SELECT word FROM terms INDEXED BY idx_terms_norm_key WHERE norm_key >= ? AND norm_key < ?",
                    ("depo", "depp"),
                ).fetchall()
            ]
            conn.close()
            self.assertTrue(any("INDEX" in step.upper() for step in plan), plan)

            svc = DictionaryService(str(out_db))
            results = svc.search_terms("depo")
            self.assertEqual([r["word"] for r in results], ["depo", "deposit", "deposited"])
            self.assertEqual(results[2]["lemma"], "deposit")
            self.assertIn("cet4", results[1]["tag"])

            exact_phrase = svc.lookup_exact("  TAKE   PART  IN ")
            self.assertIsNotNone(exact_phrase)
            self.assertEqual(exact_phrase["word"], "take part in")

    def test_dictionary_unavailable_raises_distinct_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_path = os.path.join(tmp, "missing.sqlite")
            svc = DictionaryService(missing_path)
            with self.assertRaises(DictionaryUnavailableError):
                svc.search_terms("deposit")
            with self.assertRaises(DictionaryUnavailableError):
                svc.lookup_exact("deposit")

            bad_file = Path(tmp) / "corrupt.sqlite"
            bad_file.write_text("not a sqlite db", encoding="utf-8")
            bad_svc = DictionaryService(str(bad_file))
            with self.assertRaises(DictionaryUnavailableError):
                bad_svc.search_terms("deposit")


class ListeningApiTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        src_dir = self.root / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        csv_path, sha = _write_sample_csv(src_dir)
        self.dict_path = self.root / "dict" / "ecdict.sqlite"
        build_dictionary(csv_path, self.dict_path, expected_sha256=sha)
        self.db_path = self.root / "app.db"
        self.stub_model = StubModelClient()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _create_test_app(self, dict_path: str | None = None, model_client=None):
        env = {
            "CET_DB_PATH": str(self.db_path),
            "CET_DICTIONARY_PATH": dict_path if dict_path is not None else str(self.dict_path),
            "CET_MODEL_BASE_URL": "https://api.example.com/v1",
            "CET_MODEL_API_KEY": "test-key",
            "CET_MODEL_NAME": "test-model",
            "CET_SESSION_SECRET_KEY": "test-secret",
        }
        mc = model_client or self.stub_model
        with patch.dict(os.environ, env, clear=False), patch.object(
            app_module, "ModelClient", return_value=mc
        ):
            app = app_module.create_app()
            app.config["TESTING"] = True
            return app

    def _register_and_login(self, client, username: str, password: str = "secret123"):
        resp = client.post("/auth/register", json={"username": username, "password": password})
        self.assertEqual(resp.status_code, 201)

    def test_requires_authentication(self):
        app = self._create_test_app()
        client = app.test_client()
        self.assertEqual(client.get("/listening/terms?q=deposit").status_code, 401)
        self.assertEqual(client.get("/listening/words").status_code, 401)
        self.assertEqual(client.post("/listening/words", json={"word": "deposit"}).status_code, 401)
        self.assertEqual(client.patch("/listening/words/1", json={"personal_meaning": "x"}).status_code, 401)
        self.assertEqual(client.delete("/listening/words/1").status_code, 401)
        self.assertEqual(client.post("/listening/words/1/ai-meaning").status_code, 401)

    def test_search_add_dedup_edit_delete_and_account_isolation(self):
        app = self._create_test_app()
        client_a = app.test_client()
        client_b = app.test_client()
        self._register_and_login(client_a, "alice_l")
        self._register_and_login(client_b, "bob_l")

        # Search terms
        res = client_a.get("/listening/terms?q=depo")
        self.assertEqual(res.status_code, 200)
        words = [item["word"] for item in res.get_json()["items"]]
        self.assertIn("deposit", words)

        # Add inflected word -> public hit with lemma hint
        res_add = client_a.post("/listening/words", json={"word": " Deposited "})
        self.assertEqual(res_add.status_code, 201)
        payload = res_add.get_json()
        self.assertTrue(payload["created"])
        item = payload["item"]
        self.assertEqual(item["word"], "deposited")
        self.assertTrue(item["is_public"])
        self.assertEqual(item["lemma"], "deposit")
        self.assertEqual(item["meaning_source"], "dictionary")
        self.assertIn("储存", item["dictionary_meaning"])

        # Duplicate add (case-insensitive) -> created=False, no duplicate row
        res_dup = client_a.post("/listening/words", json={"word": "DEPOSITED"})
        self.assertEqual(res_dup.status_code, 200)
        self.assertFalse(res_dup.get_json()["created"])
        self.assertEqual(res_dup.get_json()["item"]["id"], item["id"])

        # Phrase with extra spaces
        res_phrase = client_a.post("/listening/words", json={"word": " TAKE  PART IN "})
        self.assertEqual(res_phrase.status_code, 201)
        self.assertEqual(res_phrase.get_json()["item"]["word"], "take part in")
        self.assertTrue(res_phrase.get_json()["item"]["is_public"])

        # User B adds same word -> isolated
        res_b = client_b.post("/listening/words", json={"word": "deposited"})
        self.assertEqual(res_b.status_code, 201)
        item_b = res_b.get_json()["item"]
        self.assertNotEqual(item_b["id"], item["id"])

        # User A cannot edit or delete User B's word
        self.assertEqual(
            client_a.patch(f"/listening/words/{item_b['id']}", json={"personal_meaning": "hack"}).status_code,
            404,
        )
        self.assertEqual(client_a.delete(f"/listening/words/{item_b['id']}").status_code, 404)

        # User A edits personal meaning, then clears it
        res_patch = client_a.patch(
            f"/listening/words/{item['id']}",
            json={"personal_meaning": "  我的释义：存钱  "},
        )
        self.assertEqual(res_patch.status_code, 200)
        self.assertEqual(res_patch.get_json()["item"]["personal_meaning"], "我的释义：存钱")
        self.assertEqual(res_patch.get_json()["item"]["meaning_source"], "user")

        res_clear = client_a.patch(
            f"/listening/words/{item['id']}",
            json={"personal_meaning": ""},
        )
        self.assertEqual(res_clear.status_code, 200)
        self.assertIsNone(res_clear.get_json()["item"]["personal_meaning"])
        self.assertEqual(res_clear.get_json()["item"]["meaning_source"], "dictionary")

        # User A deletes own word; User B still has theirs
        self.assertEqual(client_a.delete(f"/listening/words/{item['id']}").status_code, 204)
        list_a = client_a.get("/listening/words").get_json()["items"]
        self.assertEqual([w["word"] for w in list_a], ["take part in"])
        list_b = client_b.get("/listening/words").get_json()["items"]
        self.assertEqual([w["word"] for w in list_b], ["deposited"])

    def test_unlisted_word_and_ai_meaning_rules(self):
        app = self._create_test_app()
        client = app.test_client()
        self._register_and_login(client, "carol_l")

        # Unlisted word allowed, never auto-calls model
        res_unlisted = client.post("/listening/words", json={"word": "cetnonwordxyz"})
        self.assertEqual(res_unlisted.status_code, 201)
        unlisted = res_unlisted.get_json()["item"]
        self.assertFalse(unlisted["is_public"])
        self.assertIsNone(unlisted["dictionary_meaning"])
        self.assertIsNone(unlisted["personal_meaning"])
        self.assertEqual(len(self.stub_model.calls), 0)

        # Public word rejects AI meaning
        res_pub = client.post("/listening/words", json={"word": "deposit"})
        pub_id = res_pub.get_json()["item"]["id"]
        res_ai_pub = client.post(f"/listening/words/{pub_id}/ai-meaning")
        self.assertEqual(res_ai_pub.status_code, 400)
        self.assertEqual(res_ai_pub.get_json()["error_code"], "AI_MEANING_UNLISTED_ONLY")
        self.assertEqual(len(self.stub_model.calls), 0)

        # Explicit AI meaning on unlisted word succeeds
        res_ai = client.post(f"/listening/words/{unlisted['id']}/ai-meaning")
        self.assertEqual(res_ai.status_code, 200)
        ai_item = res_ai.get_json()["item"]
        self.assertEqual(ai_item["personal_meaning"], "n. 自定义测试释义")
        self.assertEqual(ai_item["meaning_source"], "ai")
        self.assertEqual(len(self.stub_model.calls), 1)

    def test_ai_meaning_failure_preserves_existing_word_and_meaning(self):
        failing_model = StubModelClient(fail=True)
        app = self._create_test_app(model_client=failing_model)
        client = app.test_client()
        self._register_and_login(client, "dave_l")

        res = client.post(
            "/listening/words",
            json={"word": "cetnonwordxyz", "personal_meaning": "原始手工释义"},
        )
        self.assertEqual(res.status_code, 201)
        word_id = res.get_json()["item"]["id"]

        res_fail = client.post(f"/listening/words/{word_id}/ai-meaning")
        self.assertEqual(res_fail.status_code, 502)
        self.assertEqual(res_fail.get_json()["error_code"], "AI_MEANING_FAILED")

        words = client.get("/listening/words").get_json()["items"]
        self.assertEqual(len(words), 1)
        self.assertEqual(words[0]["personal_meaning"], "原始手工释义")
        self.assertEqual(words[0]["meaning_source"], "user")

    def test_dictionary_unavailable_does_not_save_as_unlisted(self):
        missing_dict = str(self.root / "does_not_exist.sqlite")
        app = self._create_test_app(dict_path=missing_dict)
        client = app.test_client()
        self._register_and_login(client, "eve_l")

        res_search = client.get("/listening/terms?q=deposit")
        self.assertEqual(res_search.status_code, 503)
        self.assertEqual(res_search.get_json()["error_code"], "DICTIONARY_UNAVAILABLE")

        res_add = client.post("/listening/words", json={"word": "deposit"})
        self.assertEqual(res_add.status_code, 503)
        self.assertEqual(res_add.get_json()["error_code"], "DICTIONARY_UNAVAILABLE")
        self.assertEqual(len(self.stub_model.calls), 0)
        self.assertEqual(client.get("/listening/words").get_json()["items"], [])

    def test_legacy_db_migration_preserves_existing_data(self):
        legacy_db = DB(str(self.db_path))
        legacy_schema_tables = [
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'student',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """,
            "CREATE TABLE profiles (user_id INTEGER PRIMARY KEY, exam_level TEXT, exam_date TEXT, display_name TEXT, avatar_color TEXT, avatar_url TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE exam_papers (id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER, month INTEGER, exam_level TEXT, set_no INTEGER DEFAULT 1, title TEXT NOT NULL, pdf_path TEXT, mineru_task_id TEXT, raw_markdown TEXT, status TEXT NOT NULL DEFAULT 'draft', error_message TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE questions (id INTEGER PRIMARY KEY AUTOINCREMENT, paper_id INTEGER, exam_level TEXT NOT NULL, module TEXT NOT NULL, sub_type TEXT NOT NULL, year INTEGER, month INTEGER, set_no INTEGER DEFAULT 1, title TEXT NOT NULL, topic TEXT, content_json TEXT NOT NULL, answer_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, module TEXT NOT NULL, title TEXT NOT NULL, active_question_id INTEGER, draft_answer_json TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE auth_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, session_id TEXT NOT NULL UNIQUE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, expires_at TIMESTAMP NOT NULL)",
            "CREATE TABLE practice_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id INTEGER NOT NULL, session_id INTEGER, user_answers_json TEXT, score REAL, total REAL, is_completed INTEGER DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
        ]
        for ddl in legacy_schema_tables:
            legacy_db.execute(ddl)
        legacy_db.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            ("legacy_user", "hash", "student"),
        )
        legacy_db.close()

        app = self._create_test_app()
        migrated_db = app.extensions["db"]
        user_row = migrated_db.fetchone("SELECT username FROM users WHERE username = ?", ("legacy_user",))
        self.assertEqual(user_row["username"], "legacy_user")
        uw_table = migrated_db.fetchone(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='user_words'"
        )
        self.assertIsNotNone(uw_table)

    def test_config_dictionary_default_and_override(self):
        base_env = {
            "CET_MODEL_BASE_URL": "https://api.example.com/v1",
            "CET_MODEL_API_KEY": "k",
            "CET_MODEL_NAME": "m",
            "CET_SESSION_SECRET_KEY": "s",
        }
        with patch.dict(os.environ, base_env, clear=True):
            cfg = config_module.load_config()
            self.assertTrue(cfg["dictionary"]["path"].endswith(os.path.join("data", "dictionary", "ecdict.sqlite")))

        with patch.dict(os.environ, {**base_env, "CET_DICTIONARY_PATH": "/custom/ecdict.sqlite"}, clear=True):
            cfg = config_module.load_config()
            self.assertEqual(cfg["dictionary"]["path"], "/custom/ecdict.sqlite")

    def test_built_ecdict_smoke_if_present(self):
        real_dict = Path(ROOT_DIR) / "data" / "dictionary" / "ecdict.sqlite"
        if not real_dict.is_file():
            self.skipTest("data/dictionary/ecdict.sqlite not built in this environment")
        svc = DictionaryService(str(real_dict))
        self.assertIsNotNone(svc.lookup_exact("deposit"))
        deposited = svc.lookup_exact(" Deposited ")
        self.assertIsNotNone(deposited)
        self.assertEqual(deposited["lemma"], "deposit")
        self.assertIsNotNone(svc.lookup_exact(" TAKE  PART IN "))
        self.assertIsNone(svc.lookup_exact("cetnonwordxyz"))
        depo_hits = [r["word"] for r in svc.search_terms("depo")]
        self.assertIn("deposit", depo_hits)
        conn = sqlite3.connect(str(real_dict))
        plan = [
            row[-1]
            for row in conn.execute(
                "EXPLAIN QUERY PLAN SELECT word FROM terms WHERE norm_key >= ? AND norm_key < ?",
                ("depo", "depp"),
            ).fetchall()
        ]
        conn.close()
        self.assertTrue(any("INDEX" in step.upper() for step in plan), plan)


if __name__ == "__main__":
    unittest.main()
