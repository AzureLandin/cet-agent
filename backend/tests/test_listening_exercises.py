from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import app as app_module  # noqa: E402
from db import DB  # noqa: E402
from scripts.build_ecdict import build_dictionary  # noqa: E402

SAMPLE_CSV = (
    "word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio\n"
    'deposit,di\'pɒzit,"n. money","n. 存款, 定金",n,2,1,cet4 cet6,3000,2500,d:deposited/s:deposits,,\n'
    'deposited,,,"v. 储存；存放（deposit的过去分词）",v,,,,0,0,0:deposit/1:dp,,\n'
    'take part in,,,"参与, 参加",,,,,0,0,,,\n'
    'part,,,"n. 部分",,,,,0,0,,,\n'
    'art,,,"n. 艺术",,,,,0,0,,,\n'
    'budget,,,"n. 预算",,,,,0,0,,,\n'
    'campus,,,"n. 校园",,,,,0,0,,,\n'
    'lecture,,,"n. 讲座",,,,,0,0,,,\n'
)


class ScriptedModelClient:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def chat_completion(self, messages, response_format=None):
        self.calls.append({"messages": messages, "response_format": response_format})
        idx = len(self.calls) - 1
        result = self.handler(idx, messages)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, (dict, list)):
            return json.dumps(result, ensure_ascii=False)
        return result


def _write_sample_csv(dirpath: Path) -> tuple[Path, str]:
    csv_path = dirpath / "ecdict.csv"
    csv_path.write_text(SAMPLE_CSV, encoding="utf-8")
    (dirpath / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    sha = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    return csv_path, sha


class ListeningExercisesTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        src_dir = self.root / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        csv_path, sha = _write_sample_csv(src_dir)
        self.dict_path = self.root / "dict" / "ecdict.sqlite"
        build_dictionary(csv_path, self.dict_path, expected_sha256=sha)
        self.db_path = self.root / "app.db"

    def tearDown(self):
        self.tmpdir.cleanup()

    def _create_app(self, model_client):
        env = {
            "CET_DB_PATH": str(self.db_path),
            "CET_DICTIONARY_PATH": str(self.dict_path),
            "CET_MODEL_BASE_URL": "https://api.example.com/v1",
            "CET_MODEL_API_KEY": "test-key",
            "CET_MODEL_NAME": "test-model",
            "CET_SESSION_SECRET_KEY": "test-secret",
        }
        with patch.dict(os.environ, env, clear=False), patch.object(
            app_module, "ModelClient", return_value=model_client
        ):
            app = app_module.create_app()
            app.config["TESTING"] = True
            return app

    def _register(self, client, username: str):
        resp = client.post("/auth/register", json={"username": username, "password": "secret123"})
        self.assertEqual(resp.status_code, 201)

    def _add_word(self, client, word: str, personal_meaning: str | None = None) -> int:
        body = {"word": word}
        if personal_meaning is not None:
            body["personal_meaning"] = personal_meaning
        resp = client.post("/listening/words", json=body)
        self.assertIn(resp.status_code, (200, 201))
        return resp.get_json()["item"]["id"]

    def test_requires_auth_and_current_empty(self):
        mc = ScriptedModelClient(lambda i, m: {})
        app = self._create_app(mc)
        client = app.test_client()

        self.assertEqual(client.get("/listening/exercises").status_code, 401)
        self.assertEqual(client.get("/listening/exercises/1").status_code, 401)
        self.assertEqual(client.delete("/listening/exercises/1").status_code, 401)
        self.assertEqual(client.get("/listening/exercises/current").status_code, 401)
        self.assertEqual(client.post("/listening/exercises", json={}).status_code, 401)
        self.assertEqual(client.post("/listening/exercises/1/next").status_code, 401)
        self.assertEqual(client.patch("/listening/exercises/1/draft", json={"answers": {}}).status_code, 401)
        self.assertEqual(client.post("/listening/exercises/1/check", json={"answers": {}}).status_code, 401)
        self.assertEqual(client.post("/listening/exercises/1/reset").status_code, 401)
        self.assertEqual(client.post("/listening/exercises/1/translation").status_code, 401)
        self.assertEqual(client.post("/listening/exercises/1/reveal/1").status_code, 401)
        self.assertEqual(client.post("/listening/exercises/1/reveal/1/translation").status_code, 401)

        self._register(client, "user_empty")
        cur = client.get("/listening/exercises/current")
        self.assertEqual(cur.status_code, 200)
        self.assertEqual(cur.get_json(), {"exercise": None})

    def test_auto_selection_notebook_sizes_0_1_2_4_5_and_gt5(self):
        def handler(idx, messages):
            sys_msg = messages[0]["content"]
            user_msg = messages[1]["content"]
            if "distinct sentence" in user_msg.lower() or "different everyday" in sys_msg.lower():
                return {
                    "sentences": [
                        {"text": "We deposit cash at the bank.", "translation": "我们在银行存入现金。"},
                        {"text": "Please deposit your key here.", "translation": "请把钥匙存放在这里。"},
                        {"text": "She made a deposit today.", "translation": "她今天存了一笔钱。"},
                    ]
                }
            # Extract target words from "- word" lines
            words = []
            for line in user_msg.splitlines():
                if line.startswith("- "):
                    w = line[2:].split(" (")[0].strip()
                    words.append(w)
            return {
                "paragraph": f"In this test, {' and '.join(words)} appear naturally.",
                "translation": "在这段测试短文中，所选词条均自然出现。",
            }

        mc = ScriptedModelClient(handler)
        app = self._create_app(mc)
        client = app.test_client()
        self._register(client, "auto_user")

        # Size 0 -> EMPTY_NOTEBOOK
        r0 = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "auto", "word_ids": [], "use_personal": False},
        )
        self.assertEqual(r0.status_code, 400)
        self.assertEqual(r0.get_json()["error_code"], "EMPTY_NOTEBOOK")

        # Size 1 -> auto converts cloze to examples!
        self._add_word(client, "deposit")
        r1 = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "auto", "word_ids": [], "use_personal": False},
        )
        self.assertEqual(r1.status_code, 201)
        ex1 = r1.get_json()["exercise"]
        self.assertEqual(ex1["mode"], "examples")
        self.assertEqual(len(ex1["items"]), 3)

        # Size 2 -> selects all 2
        self._add_word(client, "budget")
        r2 = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "auto", "word_ids": [], "use_personal": False},
        )
        self.assertEqual(r2.status_code, 201)
        ex2 = r2.get_json()["exercise"]
        self.assertEqual(ex2["mode"], "cloze")
        blanks2 = [s for s in ex2["segments"] if s["type"] == "blank"]
        self.assertEqual(len(blanks2), 2)

        # Size 4 -> selects all 4
        self._add_word(client, "campus")
        self._add_word(client, "lecture")
        r4 = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "auto", "word_ids": [], "use_personal": False},
        )
        self.assertEqual(r4.status_code, 201)
        blanks4 = [s for s in r4.get_json()["exercise"]["segments"] if s["type"] == "blank"]
        self.assertEqual(len(blanks4), 4)

        # Size 5 -> selects all 5
        self._add_word(client, "art")
        r5 = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "auto", "word_ids": [], "use_personal": False},
        )
        self.assertEqual(r5.status_code, 201)
        blanks5 = [s for s in r5.get_json()["exercise"]["segments"] if s["type"] == "blank"]
        self.assertEqual(len(blanks5), 5)

        # Size > 5 (7 words) -> selects 5
        self._add_word(client, "part")
        self._add_word(client, "take part in")
        r7 = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "auto", "word_ids": [], "use_personal": False},
        )
        self.assertEqual(r7.status_code, 201)
        blanks7 = [s for s in r7.get_json()["exercise"]["segments"] if s["type"] == "blank"]
        self.assertEqual(len(blanks7), 5)

    def test_manual_selection_bounds_and_ownership(self):
        mc = ScriptedModelClient(
            lambda i, m: {
                "paragraph": "deposit budget campus lecture part art take part in",
                "translation": "本段涵盖校园预算、讲座以及艺术活动参与等词汇。",
            }
        )
        app = self._create_app(mc)
        client_a = app.test_client()
        client_b = app.test_client()
        self._register(client_a, "manual_a")
        self._register(client_b, "manual_b")

        ids_a = [self._add_word(client_a, w) for w in ["deposit", "budget", "campus", "lecture", "part", "art", "take part in"]]
        id_b = self._add_word(client_b, "deposit")

        # cloze < 2
        r_low = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [ids_a[0]], "use_personal": False},
        )
        self.assertEqual(r_low.status_code, 400)
        self.assertEqual(r_low.get_json()["error_code"], "INVALID_WORD_COUNT")

        # cloze > 6
        r_high = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": ids_a, "use_personal": False},
        )
        self.assertEqual(r_high.status_code, 400)
        self.assertEqual(r_high.get_json()["error_code"], "INVALID_WORD_COUNT")

        # examples != 1
        r_ex2 = client_a.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": ids_a[:2], "use_personal": False},
        )
        self.assertEqual(r_ex2.status_code, 400)
        self.assertEqual(r_ex2.get_json()["error_code"], "INVALID_WORD_COUNT")

        # cross-user word_id rejected
        r_other = client_a.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [id_b], "use_personal": False},
        )
        self.assertEqual(r_other.status_code, 404)
        self.assertEqual(r_other.get_json()["error_code"], "WORD_NOT_FOUND")

        # valid 6-word manual cloze
        r_ok = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET6", "selection": "manual", "word_ids": ids_a[:6], "use_personal": False},
        )
        self.assertEqual(r_ok.status_code, 201)

    def test_matching_art_party_overlap_repetition_and_retry(self):
        # Attempt 0: art inside party (invalid)
        # Attempt 1: take part in without separate part (invalid) -> fails after 1 retry
        mc_fail = ScriptedModelClient(
            lambda idx, m: (
                {"paragraph": "We went to a party and take part in games.", "translation": "我们去聚会并参与了游戏。"}
                if idx == 0
                else {"paragraph": "We take part in the party.", "translation": "我们参加了那场聚会。"}
            )
        )
        app = self._create_app(mc_fail)
        client = app.test_client()
        self._register(client, "match_u")
        w_art = self._add_word(client, "art")
        w_part = self._add_word(client, "part")
        w_phrase = self._add_word(client, "take part in")

        res_fail = client.post(
            "/listening/exercises",
            json={
                "mode": "cloze",
                "level": "CET4",
                "selection": "manual",
                "word_ids": [w_art, w_part, w_phrase],
                "use_personal": False,
            },
        )
        self.assertEqual(res_fail.status_code, 502)
        self.assertEqual(res_fail.get_json()["error_code"], "GENERATION_FAILED")
        self.assertEqual(len(mc_fail.calls), 2)
        # Nothing leaked into DB
        self.assertEqual(client.get("/listening/exercises/current").get_json(), {"exercise": None})
        mat_count = app.extensions["db"].fetchone("SELECT COUNT(*) AS c FROM listening_materials")["c"]
        self.assertEqual(mat_count, 0)

        # Now attempt 0 fails (missing separate part), attempt 1 succeeds with repeated 'art' too!
        mc_retry_ok = ScriptedModelClient(
            lambda idx, m: (
                {"paragraph": "We take part in the art show.", "translation": "我们参加了艺术展。"}
                if idx == 0
                else {
                    "paragraph": "We take part in the first part of the Art and art festival.",
                    "translation": "我们参加了艺术节第一部分的活动。",
                }
            )
        )
        app2 = self._create_app(mc_retry_ok)
        client2 = app2.test_client()
        self._register(client2, "match_u2")
        w2_art = self._add_word(client2, "art")
        w2_part = self._add_word(client2, "part")
        w2_phrase = self._add_word(client2, "take part in")

        res_ok = client2.post(
            "/listening/exercises",
            json={
                "mode": "cloze",
                "level": "CET4",
                "selection": "manual",
                "word_ids": [w2_art, w2_part, w2_phrase],
                "use_personal": False,
            },
        )
        self.assertEqual(res_ok.status_code, 201)
        self.assertEqual(len(mc_retry_ok.calls), 2)
        ex = res_ok.get_json()["exercise"]
        # 4 blanks: take part in, part, Art, art (all occurrences blanked, zero leakage!)
        blanks = [s for s in ex["segments"] if s["type"] == "blank"]
        self.assertEqual(len(blanks), 4)
        for seg in ex["segments"]:
            self.assertNotIn("answer", seg)
            if seg["type"] == "text":
                self.assertNotIn("art", seg["text"].casefold())
                self.assertNotIn("part", seg["text"].casefold())

    def test_draft_check_case_whitespace_reset_and_examples_reveal(self):
        mc = ScriptedModelClient(
            lambda idx, m: (
                {"paragraph": "Please Deposit the budget on campus.", "translation": "请在校园内妥善存放预算资金。"}
                if idx == 0
                else {
                    "sentences": [
                        {"text": "We will deposit the check.", "translation": "我们会把支票存起来。"},
                        {"text": "Please deposit it now.", "translation": "请现在就把它存好。"},
                        {"text": "A deposit is required.", "translation": "这里需要预先缴纳押金。"},
                    ]
                }
            )
        )
        app = self._create_app(mc)
        client = app.test_client()
        self._register(client, "flow_user")
        w_dep = self._add_word(client, "deposit")
        w_bud = self._add_word(client, "budget")

        # Create cloze
        r_cloze = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w_dep, w_bud], "use_personal": False},
        )
        self.assertEqual(r_cloze.status_code, 201)
        ex_id = r_cloze.get_json()["exercise"]["id"]

        # Save draft
        r_draft = client.patch(
            f"/listening/exercises/{ex_id}/draft",
            json={"answers": {"1": "  deposit  ", "2": "wrong"}},
        )
        self.assertEqual(r_draft.status_code, 200)
        self.assertEqual(r_draft.get_json()["exercise"]["answers"], {"1": "  deposit  ", "2": "wrong"})

        # Restore via GET current
        r_cur = client.get("/listening/exercises/current")
        self.assertEqual(r_cur.get_json()["exercise"]["answers"], {"1": "  deposit  ", "2": "wrong"})
        self.assertIsNone(r_cur.get_json()["exercise"]["results"])

        # Check (case-insensitive + whitespace normalized; inflection/wrong rejected)
        r_check = client.post(
            f"/listening/exercises/{ex_id}/check",
            json={"answers": {"1": "  DEPOSIT ", "2": "budgets"}},
        )
        self.assertEqual(r_check.status_code, 200)
        results = r_check.get_json()["exercise"]["results"]
        self.assertTrue(results["1"]["correct"])
        self.assertEqual(results["1"]["answer"], "Deposit")
        self.assertFalse(results["2"]["correct"])
        self.assertEqual(results["2"]["answer"], "budget")

        # Reset does not regenerate
        calls_before_reset = len(mc.calls)
        r_reset = client.post(f"/listening/exercises/{ex_id}/reset")
        self.assertEqual(r_reset.status_code, 200)
        self.assertEqual(len(mc.calls), calls_before_reset)
        self.assertEqual(r_reset.get_json()["exercise"]["answers"], {})
        self.assertIsNone(r_reset.get_json()["exercise"]["results"])

        # Examples mode + reveal
        r_ex = client.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET6", "selection": "manual", "word_ids": [w_dep], "use_personal": False},
        )
        self.assertEqual(r_ex.status_code, 201)
        ex2 = r_ex.get_json()["exercise"]
        self.assertEqual(len(ex2["items"]), 3)
        for item in ex2["items"]:
            self.assertNotIn("transcript", item)
            self.assertNotIn("translation", item)
            self.assertTrue(item["has_translation"])

        # Reveal item 2 ONLY returns {id, transcript}
        r_rev = client.post(f"/listening/exercises/{ex2['id']}/reveal/2")
        self.assertEqual(r_rev.status_code, 200)
        self.assertEqual(r_rev.get_json(), {"id": 2, "transcript": "Please deposit it now."})

        # GET current restores revealed item 2 only
        r_cur2 = client.get("/listening/exercises/current")
        items_cur = r_cur2.get_json()["exercise"]["items"]
        self.assertNotIn("transcript", items_cur[0])
        self.assertEqual(items_cur[1]["transcript"], "Please deposit it now.")
        self.assertNotIn("transcript", items_cur[2])
        for item in items_cur:
            self.assertNotIn("translation", item)

    def test_public_pool_reuse_and_personal_isolation(self):
        call_counter = {"n": 0}

        def handler(idx, m):
            call_counter["n"] += 1
            return {
                "paragraph": f"Paragraph #{call_counter['n']}: deposit and budget are important.",
                "translation": f"第 {call_counter['n']} 段：押金和预算都很重要。",
            }

        mc = ScriptedModelClient(handler)
        app = self._create_app(mc)
        client_a = app.test_client()
        client_b = app.test_client()
        self._register(client_a, "pool_a")
        self._register(client_b, "pool_b")

        a_dep = self._add_word(client_a, "deposit", personal_meaning="私人押金")
        a_bud = self._add_word(client_a, "budget")
        b_dep = self._add_word(client_b, "deposit")
        b_bud = self._add_word(client_b, "budget")

        # User A has personal_meaning on deposit, but use_personal=False -> public scope!
        r_a1 = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [a_dep, a_bud], "use_personal": False},
        )
        self.assertEqual(r_a1.status_code, 201)
        self.assertEqual(len(mc.calls), 1)

        # User B selects in reverse order -> hits the SAME public pool with 0 new model calls!
        r_b1 = client_b.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [b_bud, b_dep], "use_personal": False},
        )
        self.assertEqual(r_b1.status_code, 201)
        self.assertEqual(len(mc.calls), 1)
        self.assertEqual(r_b1.get_json()["exercise"]["segments"], r_a1.get_json()["exercise"]["segments"])

        # User A uses personal meaning -> scope='user', generates new material (does NOT hit public pool)
        r_a_priv = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [a_dep, a_bud], "use_personal": True},
        )
        self.assertEqual(r_a_priv.status_code, 201)
        self.assertEqual(len(mc.calls), 2)

        # User A changes personal meaning -> does NOT reuse old personal meaning's material
        client_a.patch(f"/listening/words/{a_dep}", json={"personal_meaning": "完全不同的私人释义"})
        r_a_priv2 = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [a_dep, a_bud], "use_personal": True},
        )
        self.assertEqual(r_a_priv2.status_code, 201)
        self.assertEqual(len(mc.calls), 3)

        # User B cannot access User A's exercise
        ex_a_id = r_a_priv.get_json()["exercise"]["id"]
        self.assertEqual(client_b.post(f"/listening/exercises/{ex_a_id}/next").status_code, 404)
        self.assertEqual(client_b.patch(f"/listening/exercises/{ex_a_id}/draft", json={"answers": {}}).status_code, 404)
        self.assertEqual(client_b.post(f"/listening/exercises/{ex_a_id}/check", json={"answers": {}}).status_code, 404)
        self.assertEqual(client_b.post(f"/listening/exercises/{ex_a_id}/reset").status_code, 404)

    def test_next_partial_fill_per_sentence_validation_and_deleted_word_snapshot(self):
        # Test examples:
        # Call 0 (User A initial): 3 sentences
        # Call 1 (User B initial): User B has not seen any of User A's 3, so User B reuses all 3 -> 0 calls!
        # Wait: let's test partial fill ("缺多少补多少"):
        # If User A generates 3, then User A calls /next -> needs 3 new, let's say Call 1 returns 2 valid + 1 invalid (missing word),
        # so retry (Call 2) only asks for 1 more!
        # And if User A deletes the word from user_words, User A can STILL call /next using the snapshot!
        responses = [
            {
                "sentences": [
                    {"text": "First deposit sentence.", "translation": "第一条存钱例句。"},
                    {"text": "Second deposit sentence.", "translation": "第二条存钱例句。"},
                    {"text": "Third deposit sentence.", "translation": "第三条存钱例句。"},
                ]
            },
            {
                "sentences": [
                    {"text": "Fourth deposit sentence.", "translation": "第四条存钱例句。"},
                    {"text": "Invalid sentence without target word.", "translation": "无效例句。"},
                    {"text": "Fifth deposit sentence.", "translation": "第五条存钱例句。"},
                ]
            },
            {
                "sentences": [
                    {"text": "Sixth deposit sentence.", "translation": "第六条存钱例句。"},
                ]
            },
            {
                "sentences": [
                    {"text": "Seventh deposit sentence.", "translation": "第七条存钱例句。"},
                    {"text": "Eighth deposit sentence.", "translation": "第八条存钱例句。"},
                    {"text": "Ninth deposit sentence.", "translation": "第九条存钱例句。"},
                ]
            },
        ]
        mc = ScriptedModelClient(lambda idx, m: responses[idx])
        app = self._create_app(mc)
        client_a = app.test_client()
        self._register(client_a, "next_a")
        w_id = self._add_word(client_a, "deposit")

        # Initial 3
        r1 = client_a.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [w_id], "use_personal": False},
        )
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(len(mc.calls), 1)
        ex1_id = r1.get_json()["exercise"]["id"]

        # Next: attempt 1 gives 2 valid + 1 invalid; retry asks for 1 remaining sentence!
        r2 = client_a.post(f"/listening/exercises/{ex1_id}/next")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(len(mc.calls), 3)
        self.assertIn("Generate 1 distinct sentence", mc.calls[2]["messages"][1]["content"])
        ex2_id = r2.get_json()["exercise"]["id"]

        # Delete the original word from user_words
        self.assertEqual(client_a.delete(f"/listening/words/{w_id}").status_code, 204)

        # Next still works via snapshot!
        r3 = client_a.post(f"/listening/exercises/{ex2_id}/next")
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(len(r3.get_json()["exercise"]["items"]), 3)

    def test_p1_db_upgrades_cleanly_to_p2(self):
        # Create a DB with P1 tables only
        legacy_db = DB(str(self.db_path))
        p1_ddls = [
            "CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'student', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE profiles (user_id INTEGER PRIMARY KEY, exam_level TEXT, exam_date TEXT, display_name TEXT, avatar_color TEXT, avatar_url TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE exam_papers (id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER, month INTEGER, exam_level TEXT, set_no INTEGER DEFAULT 1, title TEXT NOT NULL, pdf_path TEXT, mineru_task_id TEXT, raw_markdown TEXT, status TEXT NOT NULL DEFAULT 'draft', error_message TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE questions (id INTEGER PRIMARY KEY AUTOINCREMENT, paper_id INTEGER, exam_level TEXT NOT NULL, module TEXT NOT NULL, sub_type TEXT NOT NULL, year INTEGER, month INTEGER, set_no INTEGER DEFAULT 1, title TEXT NOT NULL, topic TEXT, content_json TEXT NOT NULL, answer_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, module TEXT NOT NULL, title TEXT NOT NULL, active_question_id INTEGER, draft_answer_json TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE auth_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, session_id TEXT NOT NULL UNIQUE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, expires_at TIMESTAMP NOT NULL)",
            "CREATE TABLE practice_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id INTEGER NOT NULL, session_id INTEGER, user_answers_json TEXT, score REAL, total REAL, is_completed INTEGER DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE user_words (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, word TEXT NOT NULL, norm_word TEXT NOT NULL, term_key TEXT, personal_meaning TEXT, meaning_source TEXT, is_public INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, norm_word))",
        ]
        for ddl in p1_ddls:
            legacy_db.execute(ddl)
        legacy_db.close()

        mc = ScriptedModelClient(lambda i, m: {})
        app = self._create_app(mc)
        migrated_db = app.extensions["db"]
        for tbl in ("listening_materials", "listening_exercises", "listening_material_history"):
            row = migrated_db.fetchone(
                "SELECT name FROM sqlite_master WHERE type='table' AND name = ?",
                (tbl,),
            )
            self.assertIsNotNone(row, f"Missing upgraded table: {tbl}")

    def test_unlisted_private_word_isolation(self):
        call_counter = {"n": 0}

        def handler(idx, m):
            call_counter["n"] += 1
            return {
                "sentences": [
                    {"text": f"Call {call_counter['n']} sentence one with zephyrx.", "translation": f"第 {call_counter['n']} 次调用第一句翻译。"},
                    {"text": f"Call {call_counter['n']} sentence two with zephyrx.", "translation": f"第 {call_counter['n']} 次调用第二句翻译。"},
                    {"text": f"Call {call_counter['n']} sentence three with zephyrx.", "translation": f"第 {call_counter['n']} 次调用第三句翻译。"},
                ]
            }

        mc = ScriptedModelClient(handler)
        app = self._create_app(mc)
        client_a = app.test_client()
        client_b = app.test_client()
        self._register(client_a, "priv_a")
        self._register(client_b, "priv_b")

        a_word = self._add_word(client_a, "zephyrx")
        b_word = self._add_word(client_b, "zephyrx")

        r_a = client_a.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [a_word], "use_personal": False},
        )
        self.assertEqual(r_a.status_code, 201)
        self.assertEqual(len(mc.calls), 1)

        # User B adds the exact same unlisted word with use_personal=False -> still private scope, no reuse!
        r_b = client_b.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [b_word], "use_personal": False},
        )
        self.assertEqual(r_b.status_code, 201)
        self.assertEqual(len(mc.calls), 2)

        mats = app.extensions["db"].fetchall("SELECT scope, owner_user_id FROM listening_materials ORDER BY id ASC")
        self.assertEqual(len(mats), 6)
        self.assertTrue(all(m["scope"] == "user" and m["owner_user_id"] is not None for m in mats))
        self.assertEqual(len({m["owner_user_id"] for m in mats}), 2)

    def test_examples_pool_partial_fill_reuse(self):
        responses = [
            {
                "sentences": [
                    {"text": "Pool deposit sentence 1.", "translation": "例句一翻译。"},
                    {"text": "Pool deposit sentence 2.", "translation": "例句二翻译。"},
                    {"text": "Pool deposit sentence 3.", "translation": "例句三翻译。"},
                ]
            },
            {
                "sentences": [
                    {"text": "Pool deposit sentence 5.", "translation": "例句五翻译。"},
                    {"text": "Pool deposit sentence 6.", "translation": "例句六翻译。"},
                ]
            },
        ]
        mc = ScriptedModelClient(lambda idx, m: responses[idx])
        app = self._create_app(mc)
        client_a = app.test_client()
        self._register(client_a, "partial_a")
        w_id = self._add_word(client_a, "deposit")

        r1 = client_a.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [w_id], "use_personal": False},
        )
        self.assertEqual(r1.status_code, 201)
        ex1_id = r1.get_json()["exercise"]["id"]

        # Seed a 4th unseen public sentence for the same target_key in the pool
        db = app.extensions["db"]
        ex_row = db.fetchone("SELECT target_key FROM listening_exercises WHERE id = ?", (ex1_id,))
        fourth_text = "Pool deposit sentence 4."
        fourth_hash = hashlib.sha256(" ".join(fourth_text.casefold().split()).encode("utf-8")).hexdigest()
        db.execute(
            """
            INSERT INTO listening_materials (
                scope, owner_user_id, mode, level, rule_version, target_key, content_json, content_hash
            )
            VALUES ('public', NULL, 'examples', 'CET4', 2, ?, ?, ?)
            """,
            (
                ex_row["target_key"],
                json.dumps(
                    {
                        "transcript": fourth_text,
                        "word": "deposit",
                        "translation": "池中第四条例句的中文翻译。",
                    },
                    ensure_ascii=False,
                ),
                fourth_hash,
            ),
        )

        # Now pool has 4 sentences and user has seen 3 -> /next must reuse the 1 unseen and request only 2!
        r2 = client_a.post(f"/listening/exercises/{ex1_id}/next")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(len(mc.calls), 2)
        self.assertIn("Generate 2 distinct sentence", mc.calls[1]["messages"][1]["content"])

        ex2 = r2.get_json()["exercise"]
        revealed = [
            client_a.post(f"/listening/exercises/{ex2['id']}/reveal/{item['id']}").get_json()["transcript"]
            for item in ex2["items"]
        ]
        self.assertEqual(
            revealed,
            ["Pool deposit sentence 4.", "Pool deposit sentence 5.", "Pool deposit sentence 6."],
        )

    def test_mode_and_checked_state_boundaries(self):
        mc = ScriptedModelClient(
            lambda idx, m: (
                {"paragraph": "We deposit the budget today.", "translation": "我们今天存入预算。"}
                if idx == 0
                else {
                    "sentences": [
                        {"text": "Deposit one.", "translation": "例句一翻译。"},
                        {"text": "Deposit two.", "translation": "例句二翻译。"},
                        {"text": "Deposit three.", "translation": "例句三翻译。"},
                    ]
                }
            )
        )
        app = self._create_app(mc)
        client = app.test_client()
        self._register(client, "bound_u")
        w_dep = self._add_word(client, "deposit")
        w_bud = self._add_word(client, "budget")

        # Cloze: check -> draft returns 409; reset -> draft succeeds
        r_cloze = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w_dep, w_bud], "use_personal": False},
        )
        self.assertEqual(r_cloze.status_code, 201)
        cloze_id = r_cloze.get_json()["exercise"]["id"]

        r_check = client.post(f"/listening/exercises/{cloze_id}/check", json={"answers": {"1": "deposit", "2": "budget"}})
        self.assertEqual(r_check.status_code, 200)

        r_draft_after_check = client.patch(f"/listening/exercises/{cloze_id}/draft", json={"answers": {"1": "late"}})
        self.assertEqual(r_draft_after_check.status_code, 409)
        self.assertEqual(r_draft_after_check.get_json()["error_code"], "EXERCISE_ALREADY_CHECKED")

        self.assertEqual(client.post(f"/listening/exercises/{cloze_id}/reset").status_code, 200)
        self.assertEqual(
            client.patch(f"/listening/exercises/{cloze_id}/draft", json={"answers": {"1": "deposit"}}).status_code,
            200,
        )

        # Examples: draft/check/reset/translation all return 400 INVALID_EXERCISE_MODE
        r_ex = client.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [w_dep], "use_personal": False},
        )
        self.assertEqual(r_ex.status_code, 201)
        ex_id = r_ex.get_json()["exercise"]["id"]

        for method, path, payload in (
            ("patch", f"/listening/exercises/{ex_id}/draft", {"answers": {}}),
            ("post", f"/listening/exercises/{ex_id}/check", {"answers": {}}),
            ("post", f"/listening/exercises/{ex_id}/reset", None),
            ("post", f"/listening/exercises/{ex_id}/translation", None),
        ):
            resp = getattr(client, method)(path, json=payload) if payload is not None else getattr(client, method)(path)
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.get_json()["error_code"], "INVALID_EXERCISE_MODE")

        # Cloze: reveal item translation returns 400 INVALID_EXERCISE_MODE
        r_cloze_item_tr = client.post(f"/listening/exercises/{cloze_id}/reveal/1/translation")
        self.assertEqual(r_cloze_item_tr.status_code, 400)
        self.assertEqual(r_cloze_item_tr.get_json()["error_code"], "INVALID_EXERCISE_MODE")

    def test_translation_generation_validation_retry_and_leak_prevention(self):
        responses = [
            # Cloze attempt 0: missing translation -> rejected
            {"paragraph": "We deposit the budget now."},
            # Cloze attempt 1: leaks target word in Chinese -> rejected (fail)
            {"paragraph": "We deposit the budget now.", "translation": "我们现在存放 deposit 和预算。"},
            # Cloze #2 attempt 0: clean bilingual
            {"paragraph": "We deposit the budget carefully.", "translation": "我们谨慎地存放这笔预算。"},
            # Examples attempt 0: 1 valid + 1 missing translation + 1 leaking target word
            {
                "sentences": [
                    {"text": "Deposit one works well.", "translation": "第一条有效中文翻译。"},
                    {"text": "Deposit two misses translation."},
                    {"text": "Deposit three leaks.", "translation": "这条翻译夹带了 deposit 原词。"},
                ]
            },
            # Examples attempt 1: retry supplies remaining 2 valid items
            {
                "sentences": [
                    {"text": "Deposit two fixed cleanly.", "translation": "第二条补全的中文翻译。"},
                    {"text": "Deposit three fixed cleanly.", "translation": "第三条补全的中文翻译。"},
                ]
            },
        ]
        mc = ScriptedModelClient(lambda idx, m: responses[idx])
        app = self._create_app(mc)
        client_a = app.test_client()
        client_b = app.test_client()
        self._register(client_a, "trans_a")
        self._register(client_b, "trans_b")

        w_dep = self._add_word(client_a, "deposit")
        w_bud = self._add_word(client_a, "budget")

        # 1. Cloze missing/leaking translation fails after retry -> 502 and nothing stored
        r_fail = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w_dep, w_bud], "use_personal": False},
        )
        self.assertEqual(r_fail.status_code, 502)
        self.assertEqual(r_fail.get_json()["error_code"], "GENERATION_FAILED")
        self.assertEqual(client_a.get("/listening/exercises/current").get_json(), {"exercise": None})

        # 2. Cloze valid bilingual succeeds, does NOT leak translation before reveal
        r_cloze = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w_dep, w_bud], "use_personal": False},
        )
        self.assertEqual(r_cloze.status_code, 201)
        ex_c = r_cloze.get_json()["exercise"]
        self.assertTrue(ex_c["has_translation"])
        self.assertNotIn("translation", ex_c)

        cur_c = client_a.get("/listening/exercises/current").get_json()["exercise"]
        self.assertTrue(cur_c["has_translation"])
        self.assertNotIn("translation", cur_c)

        # Cross-user access denied
        self.assertEqual(client_b.post(f"/listening/exercises/{ex_c['id']}/translation").status_code, 404)

        # Reveal cloze translation -> returned and persisted across GET /current
        r_tr = client_a.post(f"/listening/exercises/{ex_c['id']}/translation")
        self.assertEqual(r_tr.status_code, 200)
        self.assertEqual(r_tr.get_json(), {"translation": "我们谨慎地存放这笔预算。"})

        cur_c2 = client_a.get("/listening/exercises/current").get_json()["exercise"]
        self.assertEqual(cur_c2["translation"], "我们谨慎地存放这笔预算。")

        # Reset collapses cloze translation again
        r_reset = client_a.post(f"/listening/exercises/{ex_c['id']}/reset")
        self.assertEqual(r_reset.status_code, 200)
        ex_reset = r_reset.get_json()["exercise"]
        self.assertTrue(ex_reset["has_translation"])
        self.assertNotIn("translation", ex_reset)

        # 3. Examples partial retry & independent transcript/translation reveal
        r_ex = client_a.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [w_dep], "use_personal": False},
        )
        self.assertEqual(r_ex.status_code, 201)
        ex_e = r_ex.get_json()["exercise"]
        self.assertEqual(len(ex_e["items"]), 3)
        for it in ex_e["items"]:
            self.assertTrue(it["has_translation"])
            self.assertNotIn("transcript", it)
            self.assertNotIn("translation", it)

        # Cross-user item translation denied
        self.assertEqual(client_b.post(f"/listening/exercises/{ex_e['id']}/reveal/2/translation").status_code, 404)

        # Reveal ONLY translation of item 2 -> transcript of item 2 stays hidden, items 1 & 3 unaffected
        r_item2_tr = client_a.post(f"/listening/exercises/{ex_e['id']}/reveal/2/translation")
        self.assertEqual(r_item2_tr.status_code, 200)
        self.assertEqual(r_item2_tr.get_json(), {"id": 2, "translation": "第二条补全的中文翻译。"})

        # Reveal ONLY transcript of item 1 -> translation of item 1 stays hidden
        r_item1_txt = client_a.post(f"/listening/exercises/{ex_e['id']}/reveal/1")
        self.assertEqual(r_item1_txt.status_code, 200)
        self.assertEqual(r_item1_txt.get_json(), {"id": 1, "transcript": "Deposit one works well."})

        cur_e = client_a.get("/listening/exercises/current").get_json()["exercise"]
        items_e = cur_e["items"]
        self.assertEqual(items_e[0].get("transcript"), "Deposit one works well.")
        self.assertNotIn("translation", items_e[0])
        self.assertNotIn("transcript", items_e[1])
        self.assertEqual(items_e[1].get("translation"), "第二条补全的中文翻译。")
        self.assertNotIn("transcript", items_e[2])
        self.assertNotIn("translation", items_e[2])

    def test_rule_version_2_isolates_legacy_v1_pool_and_upgrades_old_db(self):
        # Create a P2/P3 legacy DB missing translation columns
        legacy_db = DB(str(self.db_path))
        p2_ddls = [
            "CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'student', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE profiles (user_id INTEGER PRIMARY KEY, exam_level TEXT, exam_date TEXT, display_name TEXT, avatar_color TEXT, avatar_url TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE exam_papers (id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER, month INTEGER, exam_level TEXT, set_no INTEGER DEFAULT 1, title TEXT NOT NULL, pdf_path TEXT, mineru_task_id TEXT, raw_markdown TEXT, status TEXT NOT NULL DEFAULT 'draft', error_message TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE questions (id INTEGER PRIMARY KEY AUTOINCREMENT, paper_id INTEGER, exam_level TEXT NOT NULL, module TEXT NOT NULL, sub_type TEXT NOT NULL, year INTEGER, month INTEGER, set_no INTEGER DEFAULT 1, title TEXT NOT NULL, topic TEXT, content_json TEXT NOT NULL, answer_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, module TEXT NOT NULL, title TEXT NOT NULL, active_question_id INTEGER, draft_answer_json TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE auth_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, session_id TEXT NOT NULL UNIQUE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, expires_at TIMESTAMP NOT NULL)",
            "CREATE TABLE practice_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id INTEGER NOT NULL, session_id INTEGER, user_answers_json TEXT, score REAL, total REAL, is_completed INTEGER DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE user_words (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, word TEXT NOT NULL, norm_word TEXT NOT NULL, term_key TEXT, personal_meaning TEXT, meaning_source TEXT, is_public INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, norm_word))",
            "CREATE TABLE listening_materials (id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, owner_user_id INTEGER, mode TEXT NOT NULL, level TEXT NOT NULL, rule_version INTEGER NOT NULL DEFAULT 1, target_key TEXT NOT NULL, content_json TEXT NOT NULL, content_hash TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE listening_exercises (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, mode TEXT NOT NULL, level TEXT NOT NULL, scope TEXT NOT NULL, rule_version INTEGER NOT NULL DEFAULT 1, target_key TEXT NOT NULL, targets_snapshot_json TEXT NOT NULL, material_ids_json TEXT NOT NULL, segments_json TEXT NOT NULL DEFAULT '[]', items_json TEXT NOT NULL DEFAULT '[]', answers_json TEXT NOT NULL DEFAULT '{}', revealed_item_ids_json TEXT NOT NULL DEFAULT '[]', results_json TEXT DEFAULT NULL, is_current INTEGER NOT NULL DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE listening_material_history (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, material_id INTEGER NOT NULL, played_at TIMESTAMP DEFAULT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, material_id))",
            "CREATE TABLE audio_assets (id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, owner_user_id INTEGER, synthesis_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'pending', object_key TEXT, mime_type TEXT, audio_format TEXT NOT NULL, model TEXT NOT NULL, voice TEXT NOT NULL, speed REAL NOT NULL DEFAULT 1.0, byte_size INTEGER, error_message TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
        ]
        for ddl in p2_ddls:
            legacy_db.execute(ddl)
        legacy_db.close()

        mc = ScriptedModelClient(
            lambda i, m: {
                "paragraph": "Fresh v2 paragraph with deposit and budget.",
                "translation": "带有两个目标词的全新版本中文翻译。",
            }
        )
        app = self._create_app(mc)
        db = app.extensions["db"]
        cols = {c["name"] for c in db.fetchall("PRAGMA table_info(listening_exercises)")}
        self.assertIn("translation", cols)
        self.assertIn("translation_revealed", cols)
        self.assertIn("revealed_translation_ids_json", cols)

        client = app.test_client()
        self._register(client, "v2_user")
        w_dep = self._add_word(client, "deposit")
        w_bud = self._add_word(client, "budget")

        # Create a v2 exercise first to inspect target_key, then verify an older v1 material with the SAME target_key is NOT reused
        r1 = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w_dep, w_bud], "use_personal": False},
        )
        self.assertEqual(r1.status_code, 201)
        ex1_id = r1.get_json()["exercise"]["id"]
        target_key = db.fetchone("SELECT target_key FROM listening_exercises WHERE id = ?", (ex1_id,))["target_key"]

        # Insert an unseen v1 material with the same target_key
        legacy_text = "Legacy v1 paragraph with deposit and budget."
        legacy_hash = hashlib.sha256(" ".join(legacy_text.casefold().split()).encode("utf-8")).hexdigest()
        db.execute(
            """
            INSERT INTO listening_materials (scope, owner_user_id, mode, level, rule_version, target_key, content_json, content_hash)
            VALUES ('public', NULL, 'cloze', 'CET4', 1, ?, ?, ?)
            """,
            (target_key, json.dumps({"segments": [{"type": "text", "text": legacy_text}], "full_text": legacy_text}), legacy_hash),
        )

        # Second user requests the same words -> gets v2 pool material (1 model call total), NOT the v1 material!
        client_b = app.test_client()
        self._register(client_b, "v2_user_b")
        wb_dep = self._add_word(client_b, "deposit")
        wb_bud = self._add_word(client_b, "budget")
        r_b = client_b.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [wb_dep, wb_bud], "use_personal": False},
        )
        self.assertEqual(r_b.status_code, 201)
        self.assertTrue(r_b.get_json()["exercise"]["has_translation"])
        self.assertEqual(len(mc.calls), 1)

        # Simulate restoring an in-progress v1 exercise row (no translation)
        user_id = db.fetchone("SELECT id FROM users WHERE username = 'v2_user'")["id"]
        db.execute("UPDATE listening_exercises SET is_current = 0 WHERE user_id = ?", (user_id,))
        v1_ex_id = db.lastrowid(
            """
            INSERT INTO listening_exercises (
                user_id, mode, level, scope, rule_version, target_key,
                targets_snapshot_json, material_ids_json, segments_json, items_json,
                answers_json, revealed_item_ids_json, results_json, is_current
            )
            VALUES (?, 'examples', 'CET4', 'public', 1, ?, '[]', '[]', '[]', ?, '{}', '[]', NULL, 1)
            """,
            (user_id, target_key, json.dumps([{"id": 1, "material_id": 1, "transcript": "Legacy sentence with deposit."}])),
        )
        cur_legacy = client.get("/listening/exercises/current").get_json()["exercise"]
        self.assertEqual(cur_legacy["id"], v1_ex_id)
        self.assertFalse(cur_legacy["has_translation"])
        self.assertFalse(cur_legacy["items"][0]["has_translation"])

        r_no_tr = client.post(f"/listening/exercises/{v1_ex_id}/reveal/1/translation")
        self.assertEqual(r_no_tr.status_code, 404)
        self.assertEqual(r_no_tr.get_json()["error_code"], "TRANSLATION_NOT_FOUND")

        indexes = {
            r["name"]
            for r in db.fetchall("SELECT name FROM sqlite_master WHERE type='index'")
        }
        self.assertIn("idx_listening_exercises_user_list", indexes)
        self.assertIn("idx_listening_exercises_user_mode_list", indexes)

    def test_exercise_records_list_filter_detail_delete_and_anti_leakage(self):
        cloze_calls = {"n": 0}

        def handler(idx, messages):
            user_msg = messages[1]["content"]
            if "distinct sentence" in user_msg.lower():
                return {
                    "sentences": [
                        {"text": "We deposit cash at the bank.", "translation": "我们在银行存款。"},
                        {"text": "Please deposit your key here.", "translation": "请把钥匙存在这里。"},
                        {"text": "She made a deposit today.", "translation": "她今天存了一笔钱。"},
                    ]
                }
            cloze_calls["n"] += 1
            return {
                "paragraph": f"Version {cloze_calls['n']}: deposit and budget matter.",
                "translation": f"第 {cloze_calls['n']} 版：存款和预算很重要。",
            }

        mc = ScriptedModelClient(handler)
        app = self._create_app(mc)
        client_a = app.test_client()
        client_b = app.test_client()
        self._register(client_a, "hist_a")
        self._register(client_b, "hist_b")

        w_dep = self._add_word(client_a, "deposit")
        w_bud = self._add_word(client_a, "budget")
        wb_dep = self._add_word(client_b, "deposit")

        # User A creates cloze #1, next cloze #2, and examples #3; User B creates 1 examples exercise
        r_c1 = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w_dep, w_bud], "use_personal": False},
        )
        self.assertEqual(r_c1.status_code, 201)
        c1_id = r_c1.get_json()["exercise"]["id"]

        r_c2 = client_a.post(f"/listening/exercises/{c1_id}/next")
        self.assertEqual(r_c2.status_code, 200)
        c2_id = r_c2.get_json()["exercise"]["id"]
        self.assertEqual(r_c2.get_json()["summary"]["id"], c2_id)

        r_ex = client_a.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET6", "selection": "manual", "word_ids": [w_dep], "use_personal": False},
        )
        self.assertEqual(r_ex.status_code, 201)
        ex_id = r_ex.get_json()["exercise"]["id"]

        r_b = client_b.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [wb_dep], "use_personal": False},
        )
        self.assertEqual(r_b.status_code, 201)
        b_id = r_b.get_json()["exercise"]["id"]

        # List pagination + strict user isolation + reverse chronological order
        p1 = client_a.get("/listening/exercises?limit=2&offset=0")
        self.assertEqual(p1.status_code, 200)
        p1_data = p1.get_json()
        self.assertEqual(p1_data["total"], 3)
        self.assertTrue(p1_data["has_more"])
        self.assertEqual([it["id"] for it in p1_data["items"]], [ex_id, c2_id])

        p2 = client_a.get("/listening/exercises?limit=2&offset=2")
        self.assertEqual(p2.status_code, 200)
        p2_data = p2.get_json()
        self.assertFalse(p2_data["has_more"])
        self.assertEqual([it["id"] for it in p2_data["items"]], [c1_id])

        # Mode filtering & invalid mode
        only_cloze = client_a.get("/listening/exercises?mode=cloze").get_json()
        self.assertEqual([it["id"] for it in only_cloze["items"]], [c2_id, c1_id])
        only_ex = client_a.get("/listening/exercises?mode=examples").get_json()
        self.assertEqual([it["id"] for it in only_ex["items"]], [ex_id])
        self.assertEqual(client_a.get("/listening/exercises?mode=bad").status_code, 400)

        # Anti-leakage: unchecked cloze hides target_words & never leaks segments/answers/translation
        c2_summary = only_cloze["items"][0]
        self.assertEqual(c2_summary["status"], "in_progress")
        self.assertEqual(c2_summary["word_count"], 2)
        self.assertIsNone(c2_summary["target_words"])
        for forbidden_key in ("segments", "answers", "translation", "items", "results"):
            self.assertNotIn(forbidden_key, c2_summary)

        # Examples summary exposes target_words & counts, never transcript or translation
        ex_summary = only_ex["items"][0]
        self.assertEqual(ex_summary["target_words"], ["deposit"])
        self.assertEqual(ex_summary["item_count"], 3)
        self.assertEqual(ex_summary["revealed_count"], 0)
        self.assertNotIn("items", ex_summary)

        # Reveal item 2 updates revealed_count in list; check cloze reveals target_words; reset hides again
        self.assertEqual(client_a.post(f"/listening/exercises/{ex_id}/reveal/2").status_code, 200)
        self.assertEqual(client_a.get("/listening/exercises?mode=examples").get_json()["items"][0]["revealed_count"], 1)

        chk = client_a.post(f"/listening/exercises/{c2_id}/check", json={"answers": {"1": "deposit", "2": "wrong"}})
        self.assertEqual(chk.status_code, 200)
        self.assertEqual(chk.get_json()["summary"]["status"], "checked")
        self.assertEqual(chk.get_json()["summary"]["correct_count"], 1)
        self.assertEqual(chk.get_json()["summary"]["target_words"], ["deposit", "budget"])

        rst = client_a.post(f"/listening/exercises/{c2_id}/reset")
        self.assertEqual(rst.status_code, 200)
        self.assertEqual(rst.get_json()["summary"]["status"], "in_progress")
        self.assertIsNone(rst.get_json()["summary"]["target_words"])

        # Detail endpoint + cross-user isolation
        det = client_a.get(f"/listening/exercises/{c1_id}")
        self.assertEqual(det.status_code, 200)
        self.assertEqual(det.get_json()["exercise"]["id"], c1_id)
        self.assertEqual(det.get_json()["summary"]["id"], c1_id)
        self.assertEqual(client_b.get(f"/listening/exercises/{c1_id}").status_code, 404)
        self.assertEqual(client_a.get(f"/listening/exercises/{b_id}").status_code, 404)

        # Delete current exercise promotes newest remaining to is_current without deleting materials
        db = app.extensions["db"]
        materials_before = db.fetchone("SELECT COUNT(*) AS c FROM listening_materials")["c"]
        self.assertEqual(client_b.delete(f"/listening/exercises/{ex_id}").status_code, 404)
        self.assertEqual(client_a.delete(f"/listening/exercises/{ex_id}").status_code, 204)
        self.assertEqual(client_a.get(f"/listening/exercises/{ex_id}").status_code, 404)

        cur_after_del = client_a.get("/listening/exercises/current").get_json()["exercise"]
        self.assertIsNotNone(cur_after_del)
        self.assertEqual(cur_after_del["id"], c2_id)
        materials_after = db.fetchone("SELECT COUNT(*) AS c FROM listening_materials")["c"]
        self.assertEqual(materials_after, materials_before)


if __name__ == "__main__":
    unittest.main()
