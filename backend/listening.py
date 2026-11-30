from __future__ import annotations

import sqlite3
from flask import Blueprint, g, jsonify, request, send_file

from db import DB
from services.dictionary import (
    DictionaryService,
    DictionaryUnavailableError,
    normalize_display_word,
    normalize_word,
)
from services.listening_audio import AudioAccessError, ListeningAudioService
from services.listening_exercises import (
    ExerciseValidationError,
    GenerationFailedError,
    check_exercise,
    create_exercise,
    delete_exercise,
    get_current_exercise,
    get_exercise_detail,
    get_exercise_summary_by_id,
    list_exercises,
    next_exercise,
    reset_exercise,
    reveal_exercise_item,
    reveal_exercise_item_translation,
    reveal_exercise_translation,
    save_exercise_draft,
)
from services.mimo_tts import TTSSynthesisError, TTSUnavailableError

listening_bp = Blueprint("listening", __name__, url_prefix="/listening")

MAX_WORD_LENGTH = 120
MAX_MEANING_LENGTH = 500


def _serialize_user_word(row: dict, terms: dict | None = None) -> dict:
    if terms is None:
        terms = _resolve_terms([row])
    term = terms.get(row.get('term_key'), {})
    return {
        "id": row["id"],
        "word": row["word"],
        "dictionary_meaning": term.get("meaning"),
        "personal_meaning": row.get("personal_meaning"),
        "meaning_source": row.get("meaning_source"),
        "is_public": bool(row.get("is_public")),
        "lemma": term.get("lemma"),
    }


def _resolve_terms(rows: list[dict]) -> dict:
    keys = [r['term_key'] for r in rows if r.get('term_key')]
    try:
        return g.dictionary_service.resolve_saved_terms(keys)
    except DictionaryUnavailableError:
        # The notebook and its private glosses remain accessible offline.
        return {}


def _fetch_user_word(db: DB, word_id: int, user_id: int) -> dict | None:
    return db.fetchone(
        """
        SELECT *
        FROM user_words
        WHERE id = ? AND user_id = ?
        """,
        (word_id, user_id),
    )


def _generate_ai_meaning(model_client, word: str) -> str:
    messages = [
        {
            "role": "system",
            "content": (
                "你是英语四六级词汇助手。请为给定的英文单词或短语提供简洁准确的中文释义（含常见词性），"
                "只返回释义本身，不要输出多余解释、例句或 Markdown 格式。"
            ),
        },
        {
            "role": "user",
            "content": f"请给出英文词条「{word}」的中文参考释义：",
        },
    ]
    result = model_client.chat_completion(messages)
    cleaned = (result or "").strip()
    if not cleaned:
        raise ValueError("Empty AI meaning response")
    return cleaned[:MAX_MEANING_LENGTH]


@listening_bp.get("/terms")
def search_terms():
    q = request.args.get("q", "")
    if not q or not q.strip():
        return jsonify(items=[])

    dict_service: DictionaryService = g.dictionary_service
    try:
        items = dict_service.search_terms(q)
    except DictionaryUnavailableError as exc:
        return jsonify(error_code="DICTIONARY_UNAVAILABLE", message=str(exc)), 503

    return jsonify(items=items)


@listening_bp.get("/words")
def list_words():
    db: DB = g.db
    user_id = g.user_id
    rows = db.fetchall(
        """
        SELECT *
        FROM user_words
        WHERE user_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (user_id,),
    )
    terms = _resolve_terms(rows)
    return jsonify(items=[_serialize_user_word(row, terms) for row in rows])


@listening_bp.post("/words")
def add_word():
    db: DB = g.db
    user_id = g.user_id
    data = request.get_json(silent=True) or {}

    raw_word = data.get("word") if isinstance(data, dict) else None
    if not isinstance(raw_word, str):
        return jsonify(error_code="INVALID_WORD", message="请输入有效的单词或短语。"), 400

    clean_word = normalize_display_word(raw_word)
    norm_word = normalize_word(clean_word)
    if not norm_word or len(clean_word) > MAX_WORD_LENGTH:
        return jsonify(error_code="INVALID_WORD", message="单词或短语不能为空，且长度不能超过 120 个字符。"), 400

    raw_personal = data.get("personal_meaning")
    if raw_personal is not None and not isinstance(raw_personal, str):
        return jsonify(error_code="INVALID_MEANING", message="个人释义格式不正确。"), 400
    personal_meaning = raw_personal.strip() if isinstance(raw_personal, str) else None
    if personal_meaning == "":
        personal_meaning = None
    if personal_meaning and len(personal_meaning) > MAX_MEANING_LENGTH:
        return jsonify(error_code="INVALID_MEANING", message="个人释义长度不能超过 500 个字符。"), 400

    existing = db.fetchone(
        """
        SELECT *
        FROM user_words
        WHERE user_id = ? AND norm_word = ?
        """,
        (user_id, norm_word),
    )
    if existing:
        return jsonify(item=_serialize_user_word(existing), created=False), 200

    dict_service: DictionaryService = g.dictionary_service
    try:
        term = dict_service.lookup_exact(clean_word)
    except DictionaryUnavailableError as exc:
        return jsonify(error_code="DICTIONARY_UNAVAILABLE", message=str(exc)), 503

    if term is not None:
        saved_word = term["word"]
        term_key = term["term_key"]
        is_public = 1
        meaning_source = "user" if personal_meaning is not None else "dictionary"
    else:
        saved_word = clean_word
        term_key = None
        is_public = 0
        meaning_source = "user" if personal_meaning is not None else None

    try:
        word_id = db.lastrowid(
            """
            INSERT INTO user_words (
                user_id, word, norm_word, term_key,
                personal_meaning, meaning_source, is_public, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (
                user_id,
                saved_word,
                norm_word,
                term_key,
                personal_meaning,
                meaning_source,
                is_public,
            ),
        )
    except sqlite3.IntegrityError:
        existing = db.fetchone(
            """
            SELECT *
            FROM user_words
            WHERE user_id = ? AND norm_word = ?
            """,
            (user_id, norm_word),
        )
        if existing:
            return jsonify(item=_serialize_user_word(existing), created=False), 200
        raise

    created_row = _fetch_user_word(db, word_id, user_id)
    return jsonify(item=_serialize_user_word(created_row), created=True), 201


@listening_bp.patch("/words/<int:word_id>")
def update_word(word_id: int):
    db: DB = g.db
    user_id = g.user_id
    row = _fetch_user_word(db, word_id, user_id)
    if not row:
        return jsonify(error_code="WORD_NOT_FOUND", message="生词不存在或无权访问。"), 404

    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or "personal_meaning" not in data:
        return jsonify(error_code="INVALID_MEANING", message="请提供个人释义内容。"), 400

    raw_personal = data.get("personal_meaning")
    if raw_personal is not None and not isinstance(raw_personal, str):
        return jsonify(error_code="INVALID_MEANING", message="个人释义格式不正确。"), 400

    personal_meaning = raw_personal.strip() if isinstance(raw_personal, str) else None
    if personal_meaning == "":
        personal_meaning = None
    if personal_meaning and len(personal_meaning) > MAX_MEANING_LENGTH:
        return jsonify(error_code="INVALID_MEANING", message="个人释义长度不能超过 500 个字符。"), 400

    if personal_meaning is not None:
        meaning_source = "user"
    elif row.get("is_public"):
        meaning_source = "dictionary"
    else:
        meaning_source = None

    db.execute(
        """
        UPDATE user_words
        SET personal_meaning = ?, meaning_source = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND user_id = ?
        """,
        (personal_meaning, meaning_source, word_id, user_id),
    )
    updated = _fetch_user_word(db, word_id, user_id)
    return jsonify(item=_serialize_user_word(updated))


@listening_bp.delete("/words/<int:word_id>")
def delete_word(word_id: int):
    db: DB = g.db
    user_id = g.user_id
    deleted = db.execute(
        "DELETE FROM user_words WHERE id = ? AND user_id = ?",
        (word_id, user_id),
    )
    if not deleted:
        return jsonify(error_code="WORD_NOT_FOUND", message="生词不存在或无权访问。"), 404
    return "", 204


@listening_bp.post("/words/<int:word_id>/ai-meaning")
def generate_word_ai_meaning(word_id: int):
    db: DB = g.db
    user_id = g.user_id
    row = _fetch_user_word(db, word_id, user_id)
    if not row:
        return jsonify(error_code="WORD_NOT_FOUND", message="生词不存在或无权访问。"), 404

    if row.get("is_public"):
        return (
            jsonify(
                error_code="AI_MEANING_UNLISTED_ONLY",
                message="公共词库已收录该词，仅未收录词支持生成 AI 参考释义。",
            ),
            400,
        )

    try:
        generated = _generate_ai_meaning(g.model_client, row["word"])
    except Exception:
        return (
            jsonify(
                error_code="AI_MEANING_FAILED",
                message="生成参考释义失败，请稍后重试。",
            ),
            502,
        )

    db.execute(
        """
        UPDATE user_words
        SET personal_meaning = ?, meaning_source = 'ai', updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND user_id = ?
        """,
        (generated, word_id, user_id),
    )
    updated = _fetch_user_word(db, word_id, user_id)
    return jsonify(item=_serialize_user_word(updated))


def _parse_answers_payload(data: dict) -> dict[str, str] | None:
    if not isinstance(data, dict) or "answers" not in data:
        return None
    raw_answers = data.get("answers")
    if not isinstance(raw_answers, dict):
        return None
    cleaned: dict[str, str] = {}
    for k, v in raw_answers.items():
        if not isinstance(k, str) or not isinstance(v, str):
            return None
        cleaned[k] = v
    return cleaned


@listening_bp.post("/exercises")
def create_listening_exercise():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error_code="INVALID_REQUEST", message="请求体格式不正确。"), 400

    mode = data.get("mode")
    if mode not in ("cloze", "examples"):
        return jsonify(error_code="INVALID_MODE", message="练习模式必须为 cloze 或 examples。"), 400

    level = data.get("level")
    if level not in ("CET4", "CET6"):
        return jsonify(error_code="INVALID_LEVEL", message="难度必须为 CET4 或 CET6。"), 400

    selection = data.get("selection")
    if selection not in ("auto", "manual"):
        return jsonify(error_code="INVALID_SELECTION", message="选词方式必须为 auto 或 manual。"), 400

    use_personal = data.get("use_personal", False)
    if not isinstance(use_personal, bool):
        return jsonify(error_code="INVALID_USE_PERSONAL", message="use_personal 必须为布尔值。"), 400

    word_ids = data.get("word_ids")

    try:
        exercise = create_exercise(
            db=g.db,
            dictionary_service=g.dictionary_service,
            model_client=g.model_client,
            user_id=g.user_id,
            mode=mode,
            level=level,
            selection=selection,
            word_ids=word_ids,
            use_personal=use_personal,
        )
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    except DictionaryUnavailableError as exc:
        return jsonify(error_code="DICTIONARY_UNAVAILABLE", message=str(exc)), 503
    except GenerationFailedError:
        return (
            jsonify(
                error_code="GENERATION_FAILED",
                message="生成练习素材失败，请稍后重试。",
            ),
            502,
        )

    summary = get_exercise_summary_by_id(g.db, g.user_id, exercise["id"])
    return jsonify(exercise=exercise, summary=summary), 201


@listening_bp.get("/exercises")
def list_listening_exercises():
    raw_mode = request.args.get("mode")
    mode = raw_mode.strip() if isinstance(raw_mode, str) and raw_mode.strip() else None

    raw_limit = request.args.get("limit", "20")
    raw_offset = request.args.get("offset", "0")
    try:
        limit = int(raw_limit)
        offset = int(raw_offset)
    except ValueError:
        return jsonify(error_code="INVALID_PAGINATION", message="limit 和 offset 必须为整数。"), 400

    try:
        result = list_exercises(g.db, g.user_id, mode=mode, limit=limit, offset=offset)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    return jsonify(result)


@listening_bp.get("/exercises/<int:exercise_id>")
def get_listening_exercise(exercise_id: int):
    try:
        exercise, summary = get_exercise_detail(g.db, g.user_id, exercise_id)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    return jsonify(exercise=exercise, summary=summary)


@listening_bp.delete("/exercises/<int:exercise_id>")
def delete_listening_exercise(exercise_id: int):
    try:
        delete_exercise(g.db, g.user_id, exercise_id)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    return "", 204


@listening_bp.get("/exercises/current")
def get_current_listening_exercise():
    exercise = get_current_exercise(g.db, g.user_id)
    return jsonify(exercise=exercise)


@listening_bp.post("/exercises/<int:exercise_id>/next")
def next_listening_exercise(exercise_id: int):
    try:
        exercise = next_exercise(
            db=g.db,
            model_client=g.model_client,
            user_id=g.user_id,
            exercise_id=exercise_id,
        )
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    except GenerationFailedError:
        return (
            jsonify(
                error_code="GENERATION_FAILED",
                message="换题生成失败，请稍后重试。",
            ),
            502,
        )
    summary = get_exercise_summary_by_id(g.db, g.user_id, exercise["id"])
    return jsonify(exercise=exercise, summary=summary)


@listening_bp.patch("/exercises/<int:exercise_id>/draft")
def save_listening_exercise_draft(exercise_id: int):
    data = request.get_json(silent=True) or {}
    answers = _parse_answers_payload(data)
    if answers is None:
        return jsonify(error_code="INVALID_ANSWERS", message="请提供有效的 answers 对象。"), 400

    try:
        exercise = save_exercise_draft(g.db, g.user_id, exercise_id, answers)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    summary = get_exercise_summary_by_id(g.db, g.user_id, exercise["id"])
    return jsonify(exercise=exercise, summary=summary)


@listening_bp.post("/exercises/<int:exercise_id>/check")
def check_listening_exercise(exercise_id: int):
    data = request.get_json(silent=True) or {}
    answers = _parse_answers_payload(data)
    if answers is None:
        return jsonify(error_code="INVALID_ANSWERS", message="请提供有效的 answers 对象。"), 400

    try:
        exercise = check_exercise(g.db, g.user_id, exercise_id, answers)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    summary = get_exercise_summary_by_id(g.db, g.user_id, exercise["id"])
    return jsonify(exercise=exercise, summary=summary)


@listening_bp.post("/exercises/<int:exercise_id>/reset")
def reset_listening_exercise(exercise_id: int):
    try:
        exercise = reset_exercise(g.db, g.user_id, exercise_id)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    summary = get_exercise_summary_by_id(g.db, g.user_id, exercise["id"])
    return jsonify(exercise=exercise, summary=summary)


@listening_bp.post("/exercises/<int:exercise_id>/translation")
def reveal_listening_exercise_translation(exercise_id: int):
    try:
        revealed = reveal_exercise_translation(g.db, g.user_id, exercise_id)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    return jsonify(revealed)


@listening_bp.post("/exercises/<int:exercise_id>/reveal/<int:item_id>")
def reveal_listening_exercise_item(exercise_id: int, item_id: int):
    try:
        revealed = reveal_exercise_item(g.db, g.user_id, exercise_id, item_id)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    return jsonify(revealed)


@listening_bp.post("/exercises/<int:exercise_id>/reveal/<int:item_id>/translation")
def reveal_listening_exercise_item_translation(exercise_id: int, item_id: int):
    try:
        revealed = reveal_exercise_item_translation(g.db, g.user_id, exercise_id, item_id)
    except ExerciseValidationError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    return jsonify(revealed)


def _send_audio_response(info: dict):
    response = send_file(
        info["file_path"],
        mimetype=info["mime_type"],
        conditional=True,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@listening_bp.post("/exercises/<int:exercise_id>/audio")
def prepare_cloze_audio(exercise_id: int):
    audio_service: ListeningAudioService = g.listening_audio_service
    try:
        info = audio_service.ensure_cloze_audio(g.user_id, exercise_id)
    except AudioAccessError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    except TTSUnavailableError:
        return jsonify(error_code="TTS_NOT_CONFIGURED", message="语音合成服务尚未配置。"), 503
    except TTSSynthesisError:
        return jsonify(error_code="TTS_SYNTHESIS_FAILED", message="音频合成失败，请稍后重试。"), 502

    return jsonify(
        status="ready",
        audio_url=f"/listening/exercises/{exercise_id}/audio",
        mime_type=info["mime_type"],
        byte_size=info["byte_size"],
        cached=bool(info["cached"]),
    )


@listening_bp.get("/exercises/<int:exercise_id>/audio")
def stream_cloze_audio(exercise_id: int):
    audio_service: ListeningAudioService = g.listening_audio_service
    try:
        info = audio_service.ensure_cloze_audio(g.user_id, exercise_id)
    except AudioAccessError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    except TTSUnavailableError:
        return jsonify(error_code="TTS_NOT_CONFIGURED", message="语音合成服务尚未配置。"), 503
    except TTSSynthesisError:
        return jsonify(error_code="TTS_SYNTHESIS_FAILED", message="音频合成失败，请稍后重试。"), 502

    audio_service.record_material_played(g.user_id, info.get("material_ids", []))
    return _send_audio_response(info)


@listening_bp.post("/exercises/<int:exercise_id>/items/<int:item_id>/audio")
def prepare_item_audio(exercise_id: int, item_id: int):
    audio_service: ListeningAudioService = g.listening_audio_service
    try:
        info = audio_service.ensure_item_audio(g.user_id, exercise_id, item_id)
    except AudioAccessError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    except TTSUnavailableError:
        return jsonify(error_code="TTS_NOT_CONFIGURED", message="语音合成服务尚未配置。"), 503
    except TTSSynthesisError:
        return jsonify(error_code="TTS_SYNTHESIS_FAILED", message="音频合成失败，请稍后重试。"), 502

    return jsonify(
        status="ready",
        item_id=item_id,
        audio_url=f"/listening/exercises/{exercise_id}/items/{item_id}/audio",
        mime_type=info["mime_type"],
        byte_size=info["byte_size"],
        cached=bool(info["cached"]),
    )


@listening_bp.get("/exercises/<int:exercise_id>/items/<int:item_id>/audio")
def stream_item_audio(exercise_id: int, item_id: int):
    audio_service: ListeningAudioService = g.listening_audio_service
    try:
        info = audio_service.ensure_item_audio(g.user_id, exercise_id, item_id)
    except AudioAccessError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code
    except TTSUnavailableError:
        return jsonify(error_code="TTS_NOT_CONFIGURED", message="语音合成服务尚未配置。"), 503
    except TTSSynthesisError:
        return jsonify(error_code="TTS_SYNTHESIS_FAILED", message="音频合成失败，请稍后重试。"), 502

    audio_service.record_material_played(g.user_id, info.get("material_ids", []))
    return _send_audio_response(info)


@listening_bp.post("/exercises/<int:exercise_id>/played")
def mark_listening_played(exercise_id: int):
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify(error_code="INVALID_REQUEST", message="请求体格式不正确。"), 400

    item_id = data.get("item_id")
    if item_id is not None and (isinstance(item_id, bool) or not isinstance(item_id, int)):
        return jsonify(error_code="INVALID_REQUEST", message="item_id 必须为整数。"), 400

    audio_service: ListeningAudioService = g.listening_audio_service
    try:
        audio_service.mark_played(g.user_id, exercise_id, item_id=item_id)
    except AudioAccessError as exc:
        return jsonify(error_code=exc.error_code, message=exc.message), exc.status_code

    return jsonify(ok=True)
