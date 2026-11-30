from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import app as app_module  # noqa: E402
from config import load_config  # noqa: E402
from db import DB  # noqa: E402
from scripts.build_ecdict import build_dictionary  # noqa: E402
from services.audio_storage import LocalAudioStorage  # noqa: E402
from services.mimo_tts import MiMoTTSClient, TTSSynthesisError, TTSUnavailableError  # noqa: E402

SAMPLE_CSV = (
    "word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio\n"
    'deposit,di\'pɒzit,"n. money","n. 存款, 定金",n,2,1,cet4 cet6,3000,2500,d:deposited/s:deposits,,\n'
    'budget,,,"n. 预算",,,,,0,0,,,\n'
    'campus,,,"n. 校园",,,,,0,0,,,\n'
)


def _write_sample_csv(dirpath: Path) -> tuple[Path, str]:
    csv_path = dirpath / "ecdict.csv"
    csv_path.write_text(SAMPLE_CSV, encoding="utf-8")
    (dirpath / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    sha = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    return csv_path, sha


class ScriptedModelClient:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def chat_completion(self, messages, response_format=None):
        self.calls.append({"messages": messages, "response_format": response_format})
        idx = len(self.calls) - 1
        result = self.handler(idx, messages)
        if isinstance(result, dict):
            return json.dumps(result, ensure_ascii=False)
        return result


class FakeTTSClient:
    def __init__(self, handler=None, *, model="mimo-v2.5-tts", voice="mimo_default", speed=1.0, fmt="mp3"):
        self.handler = handler
        self.model = model
        self.voice = voice
        self.speed = speed
        self.format = fmt
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def synthesize(self, text: str) -> tuple[bytes, str]:
        with self._lock:
            idx = len(self.calls)
            self.calls.append(text)
        if self.handler is not None:
            result = self.handler(idx, text)
            if isinstance(result, Exception):
                raise result
            return result
        mime = "audio/mpeg" if self.format == "mp3" else "audio/wav"
        return f"FAKE-AUDIO:{text}".encode("utf-8"), mime


class ConfigAndAdapterUnitTests(unittest.TestCase):
    def _base_env(self) -> dict[str, str]:
        return {
            "CET_MODEL_BASE_URL": "https://api.example.com/v1",
            "CET_MODEL_API_KEY": "model-secret",
            "CET_MODEL_NAME": "gpt-4o-mini",
            "CET_SESSION_SECRET_KEY": "session-secret",
        }

    def test_config_tts_defaults_and_validation(self):
        with patch.dict(os.environ, self._base_env(), clear=True):
            cfg = load_config()
            self.assertEqual(cfg["tts"]["api_key"], "")
            self.assertEqual(cfg["tts"]["base_url"], "https://api.xiaomimimo.com/v1")
            self.assertEqual(cfg["tts"]["model"], "mimo-v2.5-tts")
            self.assertEqual(cfg["tts"]["voice"], "mimo_default")
            self.assertEqual(cfg["tts"]["format"], "mp3")
            self.assertEqual(cfg["tts"]["speed"], 1.0)
            self.assertEqual(cfg["tts"]["timeout"], 60.0)
            self.assertTrue(cfg["audio"]["dir"].endswith(os.path.join("data", "audio")))

        bad_fmt = {**self._base_env(), "CET_MIMO_TTS_FORMAT": "ogg"}
        with patch.dict(os.environ, bad_fmt, clear=True):
            with self.assertRaises(ValueError):
                load_config()

        bad_speed = {**self._base_env(), "CET_MIMO_TTS_SPEED": "2.5"}
        with patch.dict(os.environ, bad_speed, clear=True):
            with self.assertRaises(ValueError):
                load_config()

        bad_timeout = {**self._base_env(), "CET_MIMO_TTS_TIMEOUT": "0"}
        with patch.dict(os.environ, bad_timeout, clear=True):
            with self.assertRaises(ValueError):
                load_config()

    def test_local_audio_storage_path_traversal_and_atomic_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = LocalAudioStorage(tmp)
            with self.assertRaises(ValueError):
                storage.put_bytes("../escape.mp3", b"abc")
            with self.assertRaises(ValueError):
                storage.put_bytes("/abs/escape.mp3", b"abc")
            with self.assertRaises(ValueError):
                storage.get_file_path("a\\b.mp3")

            storage.put_bytes("public/shared/ok.mp3", b"hello-audio")
            self.assertTrue(storage.exists("public/shared/ok.mp3"))
            self.assertEqual(storage.read_bytes("public/shared/ok.mp3"), b"hello-audio")

            # Simulate leftover temp file
            leftover = Path(tmp) / "public" / "shared" / ".tmp.deadbeef"
            leftover.write_bytes(b"partial")
            self.assertEqual(storage.cleanup_temp_files(), 1)
            self.assertFalse(leftover.exists())

    def test_mimo_tts_client_payload_decoding_and_secret_redaction(self):
        unconfigured = MiMoTTSClient({"api_key": ""})
        with self.assertRaises(TTSUnavailableError):
            unconfigured.synthesize("Hello world.")

        secret_key = "mimo-super-secret-key-999"
        captured = {}

        class FakeResponse:
            def __init__(self, status_code, body):
                self.status_code = status_code
                self._body = body

            def json(self):
                return self._body

        class FakeHttpxClient:
            def __init__(self, mode="ok"):
                self.mode = mode

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, url, headers=None, json=None):
                captured["url"] = url
                captured["headers"] = headers
                captured["json"] = json
                if self.mode == "error_with_key":
                    raise RuntimeError(f"Connection failed for {secret_key}")
                if self.mode == "bad_status":
                    return FakeResponse(500, {"error": "upstream"})
                raw = base64.b64encode(b"MP3-BINARY-DATA").decode("ascii")
                return FakeResponse(
                    200,
                    {"choices": [{"message": {"audio": {"data": raw}}}]},
                )

        client = MiMoTTSClient(
            {
                "api_key": secret_key,
                "base_url": "https://api.xiaomimimo.com/v1/",
                "model": "mimo-v2.5-tts",
                "voice": "mimo_default",
                "format": "mp3",
                "speed": 1.0,
            }
        )
        with patch("services.mimo_tts.create_httpx_client", return_value=FakeHttpxClient("ok")):
            audio_bytes, mime = client.synthesize("We deposit cash today.")

        self.assertEqual(audio_bytes, b"MP3-BINARY-DATA")
        self.assertEqual(mime, "audio/mpeg")
        self.assertEqual(captured["url"], "https://api.xiaomimimo.com/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], f"Bearer {secret_key}")
        self.assertEqual(captured["json"]["model"], "mimo-v2.5-tts")
        self.assertEqual(captured["json"]["messages"][0]["role"], "user")
        self.assertEqual(captured["json"]["messages"][1], {"role": "assistant", "content": "We deposit cash today."})
        self.assertEqual(captured["json"]["audio"], {"format": "mp3", "voice": "mimo_default"})

        with patch("services.mimo_tts.create_httpx_client", return_value=FakeHttpxClient("error_with_key")):
            with self.assertRaises(TTSSynthesisError) as ctx:
                client.synthesize("Hello.")
            self.assertNotIn(secret_key, str(ctx.exception))
            self.assertIn("[REDACTED]", str(ctx.exception))


class ListeningAudioTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        src_dir = self.root / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        csv_path, sha = _write_sample_csv(src_dir)
        self.dict_path = self.root / "dict" / "ecdict.sqlite"
        build_dictionary(csv_path, self.dict_path, expected_sha256=sha)
        self.db_path = self.root / "app.db"
        self.audio_dir = self.root / "audio"

    def tearDown(self):
        self.tmpdir.cleanup()

    def _create_app(self, model_client, tts_client=None, *, mimo_api_key="test-mimo-key"):
        env = {
            "CET_DB_PATH": str(self.db_path),
            "CET_DICTIONARY_PATH": str(self.dict_path),
            "CET_AUDIO_DIR": str(self.audio_dir),
            "CET_MODEL_BASE_URL": "https://api.example.com/v1",
            "CET_MODEL_API_KEY": "test-key",
            "CET_MODEL_NAME": "test-model",
            "CET_SESSION_SECRET_KEY": "test-secret",
            "CET_MIMO_API_KEY": mimo_api_key,
        }
        if tts_client is None:
            tts_client = FakeTTSClient()
        with patch.dict(os.environ, env, clear=False), patch.object(
            app_module, "ModelClient", return_value=model_client
        ), patch.object(app_module, "MiMoTTSClient", return_value=tts_client):
            app = app_module.create_app()
            app.config["TESTING"] = True
            return app

    def _register(self, client, username: str):
        resp = client.post("/auth/register", json={"username": username, "password": "secret123"})
        self.assertEqual(resp.status_code, 201)
        return resp.get_json()["user_id"]

    def _add_word(self, client, word: str, personal_meaning: str | None = None) -> int:
        body = {"word": word}
        if personal_meaning is not None:
            body["personal_meaning"] = personal_meaning
        resp = client.post("/listening/words", json=body)
        self.assertIn(resp.status_code, (200, 201))
        return resp.get_json()["item"]["id"]

    def _default_model(self):
        def handler(idx, messages):
            user_msg = messages[1]["content"]
            if "distinct sentence" in user_msg.lower():
                return {
                    "sentences": [
                        {"text": "We deposit money at the bank.", "translation": "我们在银行存钱。"},
                        {"text": "Please deposit your key here.", "translation": "请把你的钥匙存放在这里。"},
                        {"text": "She made a deposit today.", "translation": "她今天存入了一笔钱。"},
                    ]
                }
            return {
                "paragraph": "Our budget helps us deposit funds on campus.",
                "translation": "我们的预算有助于在校园里存放资金。",
            }

        return ScriptedModelClient(handler)

    def test_auth_mode_not_found_unconfigured_and_cross_account_isolation(self):
        # Unconfigured TTS returns 503 TTS_NOT_CONFIGURED while app still starts cleanly
        real_unconfigured = MiMoTTSClient({"api_key": ""})
        app = self._create_app(self._default_model(), tts_client=real_unconfigured, mimo_api_key="")
        client_a = app.test_client()
        client_b = app.test_client()

        # Unauthenticated
        self.assertEqual(client_a.post("/listening/exercises/1/audio").status_code, 401)
        self.assertEqual(client_a.get("/listening/exercises/1/audio").status_code, 401)
        self.assertEqual(client_a.post("/listening/exercises/1/items/1/audio").status_code, 401)
        self.assertEqual(client_a.get("/listening/exercises/1/items/1/audio").status_code, 401)
        self.assertEqual(client_a.post("/listening/exercises/1/played", json={}).status_code, 401)

        self._register(client_a, "audio_a")
        self._register(client_b, "audio_b")

        w_priv = self._add_word(client_a, "customphrase", personal_meaning="私人短语")
        r_ex = client_a.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [w_priv], "use_personal": True},
        )
        # Model needs to include customphrase; let's use public words for standard test and private below
        self.assertEqual(r_ex.status_code, 502)

        w_dep = self._add_word(client_a, "deposit")
        w_bud = self._add_word(client_a, "budget")
        r_cloze = client_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w_dep, w_bud], "use_personal": False},
        )
        self.assertEqual(r_cloze.status_code, 201)
        cloze_id = r_cloze.get_json()["exercise"]["id"]

        # Mode mismatch -> 400 INVALID_EXERCISE_MODE
        bad_mode = client_a.post(f"/listening/exercises/{cloze_id}/items/1/audio")
        self.assertEqual(bad_mode.status_code, 400)
        self.assertEqual(bad_mode.get_json()["error_code"], "INVALID_EXERCISE_MODE")

        # Missing TTS key -> 503 TTS_NOT_CONFIGURED
        no_key = client_a.post(f"/listening/exercises/{cloze_id}/audio")
        self.assertEqual(no_key.status_code, 503)
        self.assertEqual(no_key.get_json()["error_code"], "TTS_NOT_CONFIGURED")

        # Cross-account cannot access user A's exercise audio
        other_post = client_b.post(f"/listening/exercises/{cloze_id}/audio")
        self.assertEqual(other_post.status_code, 404)
        self.assertEqual(other_post.get_json()["error_code"], "EXERCISE_NOT_FOUND")
        other_get = client_b.get(f"/listening/exercises/{cloze_id}/audio")
        self.assertEqual(other_get.status_code, 404)

    def test_cloze_first_synthesis_replay_cache_no_leak_and_played_at(self):
        tts = FakeTTSClient()
        app = self._create_app(self._default_model(), tts_client=tts)
        client = app.test_client()
        user_id = self._register(client, "cloze_user")

        w1 = self._add_word(client, "deposit")
        w2 = self._add_word(client, "budget")
        ex_resp = client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w1, w2], "use_personal": False},
        )
        self.assertEqual(ex_resp.status_code, 201)
        ex_id = ex_resp.get_json()["exercise"]["id"]

        # First POST synthesizes once
        p1 = client.post(f"/listening/exercises/{ex_id}/audio")
        self.assertEqual(p1.status_code, 200)
        body1 = p1.get_json()
        self.assertEqual(body1["status"], "ready")
        self.assertEqual(body1["audio_url"], f"/listening/exercises/{ex_id}/audio")
        self.assertFalse(body1["cached"])
        self.assertEqual(len(tts.calls), 1)
        self.assertEqual(tts.calls[0], "Our budget helps us deposit funds on campus.")
        # Response must not leak transcript or answers
        self.assertNotIn("campus", p1.get_data(as_text=True))

        # Second POST & GET replay hit cache -> 0 new TTS calls
        p2 = client.post(f"/listening/exercises/{ex_id}/audio")
        self.assertEqual(p2.status_code, 200)
        self.assertTrue(p2.get_json()["cached"])
        self.assertEqual(len(tts.calls), 1)

        g1 = client.get(f"/listening/exercises/{ex_id}/audio")
        self.assertEqual(g1.status_code, 200)
        self.assertEqual(g1.headers.get("Cache-Control"), "private, no-store")
        self.assertEqual(g1.data, b"FAKE-AUDIO:Our budget helps us deposit funds on campus.")
        self.assertEqual(len(tts.calls), 1)

        # Verify played_at is updated in DB
        db = DB(str(self.db_path))
        hist = db.fetchall("SELECT * FROM listening_material_history WHERE user_id = ?", (user_id,))
        self.assertEqual(len(hist), 1)
        self.assertIsNotNone(hist[0]["played_at"])

    def test_concurrent_double_click_synthesizes_once(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_tts(idx, text):
            entered.set()
            release.wait(timeout=5.0)
            return f"CONCURRENT:{text}".encode("utf-8"), "audio/mpeg"

        tts = FakeTTSClient(handler=slow_tts)
        app = self._create_app(self._default_model(), tts_client=tts)
        setup_client = app.test_client()
        self._register(setup_client, "concurrent_user")
        w1 = self._add_word(setup_client, "deposit")
        w2 = self._add_word(setup_client, "budget")
        ex_id = setup_client.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w1, w2], "use_personal": False},
        ).get_json()["exercise"]["id"]

        cookie_header = setup_client.get_cookie("session_id").value
        results: list[tuple[int, bytes]] = []
        barrier = threading.Barrier(2)

        def worker():
            c = app.test_client()
            c.set_cookie("session_id", cookie_header)
            barrier.wait(timeout=5.0)
            resp = c.get(f"/listening/exercises/{ex_id}/audio")
            results.append((resp.status_code, resp.data))

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()

        self.assertTrue(entered.wait(timeout=5.0))
        release.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        self.assertEqual(len(tts.calls), 1)
        self.assertEqual(len(results), 2)
        for status, data in results:
            self.assertEqual(status, 200)
            self.assertEqual(data, b"CONCURRENT:Our budget helps us deposit funds on campus.")

    def test_single_sentence_failure_retry_does_not_regenerate_others_or_reveal(self):
        fail_once = {"done": False}

        def flaky_tts(idx, text):
            if "key here" in text and not fail_once["done"]:
                fail_once["done"] = True
                raise TTSSynthesisError("simulated timeout")
            return f"EX:{text}".encode("utf-8"), "audio/mpeg"

        tts = FakeTTSClient(handler=flaky_tts)
        app = self._create_app(self._default_model(), tts_client=tts)
        client = app.test_client()
        user_id = self._register(client, "retry_user")
        w1 = self._add_word(client, "deposit")

        ex_resp = client.post(
            "/listening/exercises",
            json={"mode": "examples", "level": "CET4", "selection": "manual", "word_ids": [w1], "use_personal": False},
        )
        self.assertEqual(ex_resp.status_code, 201)
        ex_id = ex_resp.get_json()["exercise"]["id"]

        # Item 1 succeeds
        r1 = client.get(f"/listening/exercises/{ex_id}/items/1/audio")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.data, b"EX:We deposit money at the bank.")
        self.assertEqual(len(tts.calls), 1)

        # Item 2 fails -> 502, no partial file, played_at stays NULL for item 2
        r2_fail = client.get(f"/listening/exercises/{ex_id}/items/2/audio")
        self.assertEqual(r2_fail.status_code, 502)
        self.assertEqual(r2_fail.get_json()["error_code"], "TTS_SYNTHESIS_FAILED")
        self.assertEqual(len(tts.calls), 2)

        db = DB(str(self.db_path))
        ex_row = db.fetchone("SELECT material_ids_json FROM listening_exercises WHERE id = ?", (ex_id,))
        mids = json.loads(ex_row["material_ids_json"])
        h2 = db.fetchone(
            "SELECT played_at FROM listening_material_history WHERE user_id = ? AND material_id = ?",
            (user_id, mids[1]),
        )
        self.assertIsNone(h2["played_at"])

        # Retry item 2 -> succeeds! Item 1 & 3 not re-synthesized
        r2_ok = client.get(f"/listening/exercises/{ex_id}/items/2/audio")
        self.assertEqual(r2_ok.status_code, 200)
        self.assertEqual(r2_ok.data, b"EX:Please deposit your key here.")
        self.assertEqual(len(tts.calls), 3)

        # Item 1 replay uses cache -> still 3 TTS calls
        r1_again = client.get(f"/listening/exercises/{ex_id}/items/1/audio")
        self.assertEqual(r1_again.status_code, 200)
        self.assertEqual(len(tts.calls), 3)

        # Transcript was never auto-revealed!
        cur = client.get("/listening/exercises/current").get_json()["exercise"]
        for item in cur["items"]:
            self.assertNotIn("transcript", item)

        # Explicit /played endpoint works
        p_resp = client.post(f"/listening/exercises/{ex_id}/played", json={"item_id": 3})
        self.assertEqual(p_resp.status_code, 200)
        self.assertEqual(p_resp.get_json(), {"ok": True})
        h3 = db.fetchone(
            "SELECT played_at FROM listening_material_history WHERE user_id = ? AND material_id = ?",
            (user_id, mids[2]),
        )
        self.assertIsNotNone(h3["played_at"])

    def test_public_pool_reuse_vs_private_scope_isolation(self):
        tts = FakeTTSClient()
        mc = ScriptedModelClient(
            lambda i, m: {
                "paragraph": "Our budget helps us deposit funds on campus.",
                "translation": "我们的预算有助于在校园里存放资金。",
            }
        )
        app = self._create_app(mc, tts_client=tts)
        c_a = app.test_client()
        c_b = app.test_client()
        self._register(c_a, "pub_a")
        self._register(c_b, "pub_b")

        # Both users use public dictionary meanings -> share 1 TTS synthesis
        a1 = self._add_word(c_a, "deposit")
        a2 = self._add_word(c_a, "budget")
        b1 = self._add_word(c_b, "deposit")
        b2 = self._add_word(c_b, "budget")

        ex_a = c_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [a1, a2], "use_personal": False},
        ).get_json()["exercise"]["id"]
        ex_b = c_b.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [b1, b2], "use_personal": False},
        ).get_json()["exercise"]["id"]

        self.assertEqual(c_a.get(f"/listening/exercises/{ex_a}/audio").status_code, 200)
        self.assertEqual(len(tts.calls), 1)
        self.assertEqual(c_b.get(f"/listening/exercises/{ex_b}/audio").status_code, 200)
        self.assertEqual(len(tts.calls), 1)

        # Now user A practices with personal meaning -> private scope, even with identical transcript!
        c_a.patch(f"/listening/words/{a1}", json={"personal_meaning": "我的私人存款义项"})
        ex_a_priv = c_a.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [a1, a2], "use_personal": True},
        ).get_json()["exercise"]["id"]
        self.assertEqual(c_a.get(f"/listening/exercises/{ex_a_priv}/audio").status_code, 200)
        # Must NOT reuse public cache -> 2nd TTS call
        self.assertEqual(len(tts.calls), 2)

        # User B also practices with personal meaning -> isolated from User A's private cache!
        c_b.patch(f"/listening/words/{b1}", json={"personal_meaning": "我的私人存款义项"})
        ex_b_priv = c_b.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [b1, b2], "use_personal": True},
        ).get_json()["exercise"]["id"]
        self.assertEqual(c_b.get(f"/listening/exercises/{ex_b_priv}/audio").status_code, 200)
        # Must NOT reuse User A's private cache -> 3rd TTS call
        self.assertEqual(len(tts.calls), 3)

    def test_restart_recovery_and_persistent_replay_cache(self):
        tts1 = FakeTTSClient()
        app1 = self._create_app(self._default_model(), tts_client=tts1)
        c1 = app1.test_client()
        self._register(c1, "persist_user")
        w1 = self._add_word(c1, "deposit")
        w2 = self._add_word(c1, "budget")
        ex_id = c1.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w1, w2], "use_personal": False},
        ).get_json()["exercise"]["id"]

        self.assertEqual(c1.get(f"/listening/exercises/{ex_id}/audio").status_code, 200)
        self.assertEqual(len(tts1.calls), 1)

        # Insert a simulated crashed pending record and leftover temp file
        db = DB(str(self.db_path))
        db.execute(
            """
            INSERT INTO audio_assets (scope, owner_user_id, synthesis_key, status, audio_format, model, voice, speed)
            VALUES ('public', NULL, 'crashed-key-123', 'pending', 'mp3', 'mimo-v2.5-tts', 'mimo_default', 1.0)
            """
        )
        stale_tmp = self.audio_dir / "public" / "shared" / ".tmp.stale"
        stale_tmp.parent.mkdir(parents=True, exist_ok=True)
        stale_tmp.write_bytes(b"half-written")

        # Simulate container restart with a fresh create_app() and fresh FakeTTSClient
        tts2 = FakeTTSClient()
        app2 = self._create_app(self._default_model(), tts_client=tts2)
        c2 = app2.test_client()
        c2.post("/auth/login", json={"username": "persist_user", "password": "secret123"})

        # Stale pending recovered to failed & temp file cleaned
        crashed = db.fetchone("SELECT status FROM audio_assets WHERE synthesis_key = 'crashed-key-123'")
        self.assertEqual(crashed["status"], "failed")
        self.assertFalse(stale_tmp.exists())

        # Replay after restart hits persistent cache -> 0 TTS calls
        replay = c2.get(f"/listening/exercises/{ex_id}/audio")
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.data, b"FAKE-AUDIO:Our budget helps us deposit funds on campus.")
        self.assertEqual(len(tts2.calls), 0)

    def test_p2_legacy_db_upgrade_to_p3(self):
        legacy_db_path = self.root / "legacy_p2.db"
        conn = sqlite3.connect(legacy_db_path)
        conn.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'student', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE profiles (user_id INTEGER PRIMARY KEY, exam_level TEXT, exam_date TEXT, display_name TEXT, avatar_color TEXT, avatar_url TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE exam_papers (id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER, month INTEGER, exam_level TEXT, set_no INTEGER DEFAULT 1, title TEXT NOT NULL, pdf_path TEXT, mineru_task_id TEXT, raw_markdown TEXT, status TEXT NOT NULL DEFAULT 'draft', error_message TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE questions (id INTEGER PRIMARY KEY AUTOINCREMENT, paper_id INTEGER, exam_level TEXT NOT NULL, module TEXT NOT NULL, sub_type TEXT NOT NULL, year INTEGER, month INTEGER, set_no INTEGER DEFAULT 1, title TEXT NOT NULL, topic TEXT, content_json TEXT NOT NULL, answer_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, module TEXT NOT NULL, title TEXT NOT NULL, active_question_id INTEGER, draft_answer_json TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE auth_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, session_id TEXT NOT NULL UNIQUE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, expires_at TIMESTAMP NOT NULL);
            CREATE TABLE practice_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id INTEGER NOT NULL, session_id INTEGER, user_answers_json TEXT, score REAL, total REAL, is_completed INTEGER DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE user_words (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, word TEXT NOT NULL, norm_word TEXT NOT NULL, term_key TEXT, personal_meaning TEXT, meaning_source TEXT, is_public INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, norm_word));
            CREATE TABLE listening_materials (id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, owner_user_id INTEGER, mode TEXT NOT NULL, level TEXT NOT NULL, rule_version INTEGER NOT NULL DEFAULT 1, target_key TEXT NOT NULL, content_json TEXT NOT NULL, content_hash TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE listening_exercises (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, mode TEXT NOT NULL, level TEXT NOT NULL, scope TEXT NOT NULL, rule_version INTEGER NOT NULL DEFAULT 1, target_key TEXT NOT NULL, targets_snapshot_json TEXT NOT NULL, material_ids_json TEXT NOT NULL, segments_json TEXT NOT NULL DEFAULT '[]', items_json TEXT NOT NULL DEFAULT '[]', answers_json TEXT NOT NULL DEFAULT '{}', revealed_item_ids_json TEXT NOT NULL DEFAULT '[]', results_json TEXT DEFAULT NULL, is_current INTEGER NOT NULL DEFAULT 1, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE listening_material_history (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, material_id INTEGER NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, material_id));
            """
        )
        conn.close()

        self.db_path = legacy_db_path
        app = self._create_app(self._default_model(), tts_client=FakeTTSClient())
        self.assertIsNotNone(app)

        db = DB(str(legacy_db_path))
        tables = {
            next(iter(r.values()))
            for r in db.fetchall("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.assertIn("audio_assets", tables)
        cols = {c["name"] for c in db.fetchall("PRAGMA table_info(listening_material_history)")}
        self.assertIn("played_at", cols)

    def test_dictionary_and_tts_outages_preserve_existing_notebook_and_exercise(self):
        # 1. Start with healthy dictionary & TTS, save words, create cloze exercise & draft
        tts = FakeTTSClient()
        app1 = self._create_app(self._default_model(), tts_client=tts)
        c1 = app1.test_client()
        self._register(c1, "resilient_user")
        w_dep = self._add_word(c1, "deposit")
        w_bud = self._add_word(c1, "budget")

        ex = c1.post(
            "/listening/exercises",
            json={"mode": "cloze", "level": "CET4", "selection": "manual", "word_ids": [w_dep, w_bud], "use_personal": False},
        ).get_json()["exercise"]
        ex_id = ex["id"]
        self.assertEqual(
            c1.patch(f"/listening/exercises/{ex_id}/draft", json={"answers": {"1": "budget"}}).status_code,
            200,
        )
        app1.extensions["db"].close()

        # 2. Restart with BOTH dictionary missing AND MiMo TTS failing / unconfigured
        missing_dict = self.root / "missing_ecdict.sqlite"
        failing_tts = FakeTTSClient(handler=lambda _idx, _t: TTSSynthesisError("upstream 503"))
        env = {
            "CET_DB_PATH": str(self.db_path),
            "CET_DICTIONARY_PATH": str(missing_dict),
            "CET_AUDIO_DIR": str(self.audio_dir),
            "CET_MODEL_BASE_URL": "https://api.example.com/v1",
            "CET_MODEL_API_KEY": "test-key",
            "CET_MODEL_NAME": "test-model",
            "CET_SESSION_SECRET_KEY": "test-secret",
        }
        with patch.dict(os.environ, env, clear=False), patch.object(
            app_module, "ModelClient", return_value=self._default_model()
        ), patch.object(app_module, "MiMoTTSClient", return_value=failing_tts):
            app2 = app_module.create_app()
            app2.config["TESTING"] = True

        try:
            c2 = app2.test_client()
            self.assertEqual(
                c2.post("/auth/login", json={"username": "resilient_user", "password": "secret123"}).status_code,
                200,
            )

            # Dictionary search & new add fail cleanly with 503, not corrupting state
            self.assertEqual(c2.get("/listening/terms?q=dep").status_code, 503)
            self.assertEqual(c2.post("/listening/words", json={"word": "campus"}).status_code, 503)

            # Existing notebook words remain readable and intact
            words_res = c2.get("/listening/words")
            self.assertEqual(words_res.status_code, 200)
            saved_words = {item["word"] for item in words_res.get_json()["items"]}
            self.assertEqual(saved_words, {"deposit", "budget"})

            # TTS fails with 502, yet current exercise & draft remain completely intact and gradable
            self.assertEqual(c2.post(f"/listening/exercises/{ex_id}/audio").status_code, 502)
            cur = c2.get("/listening/exercises/current")
            self.assertEqual(cur.status_code, 200)
            self.assertEqual(cur.get_json()["exercise"]["id"], ex_id)
            self.assertEqual(cur.get_json()["exercise"]["answers"], {"1": "budget"})

            chk = c2.post(f"/listening/exercises/{ex_id}/check", json={"answers": {"1": "budget", "2": "deposit"}})
            self.assertEqual(chk.status_code, 200)
            results = chk.get_json()["exercise"]["results"]
            self.assertTrue(results["1"]["correct"] and results["2"]["correct"])
        finally:
            app2.extensions["db"].close()

    def test_docker_and_nginx_audio_deployment_boundaries(self):
        repo_root = Path(BACKEND_DIR).parent
        compose_text = (repo_root / "docker-compose.yml").read_text(encoding="utf-8")
        nginx_text = (repo_root / "frontend" / "nginx.conf").read_text(encoding="utf-8")
        dockerfile_text = (repo_root / "backend" / "Dockerfile").read_text(encoding="utf-8")

        self.assertIn("backend_audio:/app/audio", compose_text)
        self.assertIn(":/app/dictionary:ro", compose_text)
        self.assertIn("CET_AUDIO_DIR:", compose_text)
        self.assertIn("CET_MIMO_API_KEY:", compose_text)
        self.assertIn("location /listening/", nginx_text)
        self.assertNotIn("location /audio", nginx_text)
        self.assertIn("/app/audio", dockerfile_text)


if __name__ == "__main__":
    unittest.main()
