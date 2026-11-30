CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'student',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS profiles (
    user_id INTEGER PRIMARY KEY,
    exam_level TEXT DEFAULT NULL CHECK (exam_level IS NULL OR exam_level IN ('CET4', 'CET6')),
    exam_date TEXT DEFAULT NULL,
    display_name TEXT DEFAULT NULL,
    avatar_color TEXT DEFAULT '#4285f4',
    avatar_url TEXT DEFAULT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS exam_papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    year INTEGER,
    month INTEGER,
    exam_level TEXT,
    set_no INTEGER DEFAULT 1,
    title TEXT NOT NULL,
    pdf_path TEXT,
    mineru_task_id TEXT,
    raw_markdown TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER REFERENCES exam_papers(id) ON DELETE SET NULL,
    exam_level TEXT NOT NULL,
    module TEXT NOT NULL,
    sub_type TEXT NOT NULL,
    year INTEGER,
    month INTEGER,
    set_no INTEGER DEFAULT 1,
    title TEXT NOT NULL,
    topic TEXT,
    content_json TEXT NOT NULL,
    answer_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'published',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    module TEXT NOT NULL CHECK (module IN ('writing', 'reading', 'translation')),
    title TEXT NOT NULL,
    active_question_id INTEGER REFERENCES questions(id) ON DELETE SET NULL,
    draft_answer_json TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    session_id TEXT NOT NULL UNIQUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS practice_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    session_id INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
    user_answers_json TEXT,
    score REAL,
    total REAL,
    is_completed INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    word TEXT NOT NULL,
    norm_word TEXT NOT NULL,
    term_key TEXT,
    personal_meaning TEXT,
    meaning_source TEXT,
    is_public INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, norm_word),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS listening_materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL CHECK (scope IN ('public', 'user')),
    owner_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('cloze', 'examples')),
    level TEXT NOT NULL CHECK (level IN ('CET4', 'CET6')),
    rule_version INTEGER NOT NULL DEFAULT 1,
    target_key TEXT NOT NULL,
    content_json TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS listening_exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('cloze', 'examples')),
    level TEXT NOT NULL CHECK (level IN ('CET4', 'CET6')),
    scope TEXT NOT NULL CHECK (scope IN ('public', 'user')),
    rule_version INTEGER NOT NULL DEFAULT 1,
    target_key TEXT NOT NULL,
    targets_snapshot_json TEXT NOT NULL,
    material_ids_json TEXT NOT NULL,
    segments_json TEXT NOT NULL DEFAULT '[]',
    items_json TEXT NOT NULL DEFAULT '[]',
    answers_json TEXT NOT NULL DEFAULT '{}',
    revealed_item_ids_json TEXT NOT NULL DEFAULT '[]',
    revealed_translation_ids_json TEXT NOT NULL DEFAULT '[]',
    translation TEXT DEFAULT NULL,
    translation_revealed INTEGER NOT NULL DEFAULT 0,
    results_json TEXT DEFAULT NULL,
    is_current INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS listening_material_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    material_id INTEGER NOT NULL,
    played_at TIMESTAMP DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, material_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (material_id) REFERENCES listening_materials(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audio_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL CHECK (scope IN ('public', 'user')),
    owner_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    synthesis_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('pending', 'ready', 'failed')),
    object_key TEXT,
    mime_type TEXT,
    audio_format TEXT NOT NULL,
    model TEXT NOT NULL,
    voice TEXT NOT NULL,
    speed REAL NOT NULL,
    byte_size INTEGER,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_sessions_user_module ON sessions(user_id, module);
CREATE INDEX IF NOT EXISTS idx_sessions_created_at ON sessions(created_at);
CREATE INDEX IF NOT EXISTS idx_messages_session_created ON messages(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_session_id ON auth_sessions(session_id);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires_at ON auth_sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_questions_filter ON questions(exam_level, module, sub_type, year, status);
CREATE INDEX IF NOT EXISTS idx_practice_attempts_user_q ON practice_attempts(user_id, question_id);
CREATE INDEX IF NOT EXISTS idx_user_words_user_created ON user_words(user_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_listening_materials_lookup ON listening_materials(scope, owner_user_id, mode, level, rule_version, target_key);
CREATE INDEX IF NOT EXISTS idx_listening_materials_dedup ON listening_materials(scope, owner_user_id, mode, level, rule_version, target_key, content_hash);
CREATE INDEX IF NOT EXISTS idx_listening_exercises_user_current ON listening_exercises(user_id, is_current, id DESC);
CREATE INDEX IF NOT EXISTS idx_listening_exercises_user_list ON listening_exercises(user_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_listening_exercises_user_mode_list ON listening_exercises(user_id, mode, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_listening_material_history_user ON listening_material_history(user_id, material_id);
CREATE INDEX IF NOT EXISTS idx_audio_assets_scope_owner ON audio_assets(scope, owner_user_id);
