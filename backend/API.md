# CET Web Agent 后端接口文档

> 框架：Flask 3.0 + Waitress | 数据库：SQLite 3 | 认证：Cookie Session | 流式：SSE

---

## 0. 运行配置

后端运行时配置统一来自 `backend/.env`。

启动前：

1. 复制 `backend/.env.example` 为 `backend/.env`
2. 填写 SQLite 路径、模型、会话密钥，以及可选的词库路径（`CET_DICTIONARY_PATH`）、音频目录（`CET_AUDIO_DIR`）与 MiMo TTS（`CET_MIMO_API_KEY`、`CET_MIMO_TTS_MODEL=mimo-v2.5-tts` 等）环境变量
3. 首次使用听力生词本前运行 `python3 backend/scripts/build_ecdict.py` 构建只读词库索引

当前不再依赖 `config.yaml` 或 `config.yaml.example` 作为运行时配置源。

### Docker Compose 启动

如果使用双容器部署：

1. 复制项目根目录 `.env.docker.example` 为 `.env`
2. 填写模型、会话及可选 MiMo TTS 环境变量，并在宿主机准备好 `data/dictionary/ecdict.sqlite`
3. 在项目根目录执行 `docker compose up -d --build`

部署后浏览器只需要访问前端入口：`http://localhost:8080`。
前端静态资源由 nginx 提供，`/auth`、`/profile`、`/sessions`、`/questions`、`/listening/`、`/admin`、`/health`、`/uploads` 会由 nginx 反向代理到后端容器；音频文件保存在非公开持久化卷 `backend_audio:/app/audio`，只能经鉴权接口访问。

---

## 1. 接口总览

| # | 方法 | 路径 | 需要认证 | 模块文件 | 说明 |
|---|------|------|---------|---------|------|
| 1 | `GET` | `/health` | 否 | `app.py:70` | 健康检查 |
| 2 | `POST` | `/auth/register` | 否 | `auth.py:55` | 注册 |
| 3 | `POST` | `/auth/login` | 否 | `auth.py:92` | 登录 |
| 4 | `POST` | `/auth/logout` | 否 | `auth.py:119` | 登出 |
| 5 | `GET` | `/profile` | 是 | `profile.py:9` | 获取用户档案 |
| 6 | `PUT` | `/profile` | 是 | `profile.py:25` | 更新用户档案 |
| 7 | `POST` | `/sessions` | 是 | `sessions.py:10` | 创建学习会话 |
| 8 | `GET` | `/sessions` | 是 | `sessions.py:28` | 会话列表（按模块分组） |
| 9 | `GET` | `/sessions/{id}` | 是 | `sessions.py:53` | 会话详情 + 历史消息 |
| 10 | `POST` | `/sessions/{id}/messages` | 是 | `messages.py:54` | 发送消息（SSE 流式） |
| 11 | `GET` | `/listening/terms` | 是 | `listening.py` | 听力词典前缀/精确检索 |
| 12 | `GET` | `/listening/words` | 是 | `listening.py` | 获取当前用户生词本列表 |
| 13 | `POST` | `/listening/words` | 是 | `listening.py` | 收藏生词（含词典命中与去重） |
| 14 | `PATCH` | `/listening/words/{id}` | 是 | `listening.py` | 更新生词个人释义 |
| 15 | `DELETE` | `/listening/words/{id}` | 是 | `listening.py` | 移除生词 |
| 16 | `POST` | `/listening/words/{id}/ai-meaning` | 是 | `listening.py` | 为未收录词生成 AI 参考释义 |
| 17 | `GET` | `/listening/exercises` | 是 | `listening.py` | 分页获取当前用户听力练习记录摘要列表 |
| 18 | `POST` | `/listening/exercises` | 是 | `listening.py` | 生成或复用听力练习（段落听写 / 例句精听） |
| 19 | `GET` | `/listening/exercises/current` | 是 | `listening.py` | 获取当前进行中的听力练习 |
| 20 | `GET` | `/listening/exercises/{id}` | 是 | `listening.py` | 获取指定听力练习详情及摘要 |
| 21 | `DELETE` | `/listening/exercises/{id}` | 是 | `listening.py` | 删除指定听力练习记录（不影响素材缓存） |
| 22 | `POST` | `/listening/exercises/{id}/next` | 是 | `listening.py` | 同组词/难度/义项换题（优先未分配素材） |
| 23 | `PATCH` | `/listening/exercises/{id}/draft` | 是 | `listening.py` | 保存听写草稿答案 |
| 24 | `POST` | `/listening/exercises/{id}/check` | 是 | `listening.py` | 提交听写答案并逐空核对 |
| 25 | `POST` | `/listening/exercises/{id}/reset` | 是 | `listening.py` | 清空作答与核对结果并重做同题 |
| 26 | `POST` | `/listening/exercises/{id}/translation` | 是 | `listening.py` | 按需展开段落听写的整段中文翻译 |
| 27 | `POST` | `/listening/exercises/{id}/reveal/{item_id}` | 是 | `listening.py` | 逐句揭晓例句原文 |
| 28 | `POST` | `/listening/exercises/{id}/reveal/{item_id}/translation` | 是 | `listening.py` | 逐句按需展开例句中文翻译 |
| 29 | `POST` | `/listening/exercises/{id}/audio` | 是 | `listening.py` | 按需合成或复用段落听写整段音频元数据 |
| 30 | `GET` | `/listening/exercises/{id}/audio` | 是 | `listening.py` | 流式播放段落听写整段音频（按需合成并记录已听） |
| 31 | `POST` | `/listening/exercises/{id}/items/{item_id}/audio` | 是 | `listening.py` | 按需合成或复用精听单句音频元数据 |
| 32 | `GET` | `/listening/exercises/{id}/items/{item_id}/audio` | 是 | `listening.py` | 流式播放精听单句音频（不揭晓原文并记录已听） |
| 33 | `POST` | `/listening/exercises/{id}/played` | 是 | `listening.py` | 显式记录练习或指定例句已听状态 |

---

## 2. 基础约定

### 2.1 服务器地址

```
http://localhost:5000
```

### 2.2 认证机制

基于 **Cookie + Session** 认证，无需手动携带 Token。

- 注册/登录成功后，后端通过 `Set-Cookie` 写入 `session_id`（HttpOnly, SameSite=Lax, Max-Age=7天）
- 浏览器会自动在后续请求中携带该 Cookie
- 前端无需在 Header 中写 Authorization（fetch 需设置 `credentials: "include"`）

**前端 fetch 示例：**

```javascript
fetch("http://localhost:5000/profile", {
  credentials: "include",  // 关键：允许跨域携带 Cookie
});
```

**超时/无效 Session：** 任何需要认证的接口返回 `401`：

```json
{
  "error_code": "UNAUTHORIZED",
  "message": "Authentication required."
}
```

### 2.3 统一错误格式

所有错误响应格式一致：

```json
{
  "error_code": "ERROR_CODE_SNAKE_CASE",
  "message": "Human readable message."
}
```

HTTP 状态码用于表示类别：`400` 参数错误、`401` 未认证、`404` 不存在、`409` 冲突。

### 2.4 Content-Type

- 请求：`application/json`
- 响应（非流式）：`application/json`
- 响应（流式，仅第10号接口）：`text/event-stream`

---

## 3. 接口详细设计

### 3.1 健康检查

```
GET /health
```

| 项目 | 内容 |
|------|------|
| **认证** | 否 |
| **请求参数** | 无 |
| **成功响应 (200)** | `{ "status": "ok", "db": true }` |
| **说明** | 可用于前端启动时检查后端是否就绪。`db` 为 `false` 表示数据库连接异常。 |

---

### 3.2 注册

```
POST /auth/register
```

| 项目 | 内容 |
|------|------|
| **认证** | 否 |
| **请求体** | `{ "username": "string", "password": "string" }` |
| **成功响应 (201)** | `{ "user_id": 1, "username": "alice" }` + `Set-Cookie` |
| **错误响应** | 见下表 |

**校验规则：**

| 错误码 | HTTP | 条件 |
|--------|------|------|
| `INVALID_USERNAME` | 400 | 用户名长度 < 3 或 > 50 |
| `INVALID_PASSWORD` | 400 | 密码长度 < 6 |
| `USERNAME_TAKEN` | 409 | 用户名已存在 |

**示例请求：**

```json
{
  "username": "alice",
  "password": "pass1234"
}
```

**成功后** Cookie `session_id` 已写入，可立即调用其他接口。

---

### 3.3 登录

```
POST /auth/login
```

| 项目 | 内容 |
|------|------|
| **认证** | 否 |
| **请求体** | `{ "username": "string", "password": "string" }` |
| **成功响应 (200)** | `{ "user_id": 1, "username": "alice" }` + `Set-Cookie` |
| **错误响应** | |

**校验规则：**

| 错误码 | HTTP | 条件 |
|--------|------|------|
| `MISSING_CREDENTIALS` | 400 | 用户名或密码为空 |
| `INVALID_CREDENTIALS` | 401 | 用户名或密码错误 |

---

### 3.4 登出

```
POST /auth/logout
```

| 项目 | 内容 |
|------|------|
| **认证** | 否（读取 Cookie） |
| **请求体** | 无 |
| **成功响应 (200)** | `{ "message": "Logged out." }` + 清除 `session_id` Cookie |
| **说明** | 即使没有有效 Session 也返回 200。前端需同步清除本地 Session 状态。 |

---

### 3.5 获取用户档案

```
GET /profile
```

| 项目 | 内容 |
|------|------|
| **认证** | 是 |
| **请求参数** | 无 |
| **成功响应 (200)** | `{ "exam_level": "CET4", "exam_date": "2026-06-20" }` |

**字段说明：**

| 字段 | 类型 | 说明 |
|------|------|------|
| `exam_level` | `"CET4"` \| `"CET6"` \| `null` | 考试级别；未设置时为 `null` |
| `exam_date` | `"YYYY-MM-DD"` \| `null` | 考试日期；未设置时为 `null` |

**错误响应：**

| 错误码 | HTTP | 条件 |
|--------|------|------|
| `PROFILE_NOT_FOUND` | 404 | 数据库异常，极少发生 |
| `UNAUTHORIZED` | 401 | 未登录 |

---

### 3.6 更新用户档案

```
PUT /profile
```

| 项目 | 内容 |
|------|------|
| **认证** | 是 |
| **请求体** | `{ "exam_level": "CET6", "exam_date": "2026-06-20" }` |
| **成功响应 (200)** | `{ "message": "Profile updated." }` |

**参数说明：**

| 字段 | 必填 | 说明 |
|------|------|------|
| `exam_level` | 否 | `"CET4"` 或 `"CET6"`。传 `null` 可清空。 |
| `exam_date` | 否 | ISO 日期 `"YYYY-MM-DD"`。传 `""` 或 `null` 可清空。 |

**校验规则：**

| 错误码 | HTTP | 条件 |
|--------|------|------|
| `INVALID_EXAM_LEVEL` | 400 | 不是 `"CET4"` 或 `"CET6"` |
| `INVALID_DATE` | 400 | 日期格式不符 |

**注意：** `PUT` 是部分更新。可以只传其中一个字段。

---

### 3.7 创建会话

```
POST /sessions
```

| 项目 | 内容 |
|------|------|
| **认证** | 是 |
| **请求体** | `{ "module": "writing" }` |
| **成功响应 (201)** | `{ "id": 42, "module": "writing", "title": "Writing — 2026-05-14 12:34" }` |

**`module` 取值：**

`"writing"` | `"reading"` | `"translation"`

**`title` 格式：** 由后端自动生成，格式为 `"{Module} — {YYYY-MM-DD HH:MM}"`。

| 错误码 | HTTP | 条件 |
|--------|------|------|
| `INVALID_MODULE` | 400 | module 不合法 |

**说明：** 创建会话后，前端路由到对应训练页面，然后调用「发送消息」接口开始对话。

---

### 3.8 会话列表

```
GET /sessions
```

| 项目 | 内容 |
|------|------|
| **认证** | 是 |
| **请求参数** | 无 |
| **成功响应 (200)** | 见下方示例 |

**响应结构：**

```json
{
  "writing": [
    { "id": 42, "title": "Writing — 2026-05-14 12:34", "created_at": "2026-05-14T04:34:00" }
  ],
  "reading": [
    { "id": 43, "title": "Reading — 2026-05-14 13:00", "created_at": "2026-05-14T05:00:00" }
  ],
  "translation": []
}
```

**说明：**
- 按模块分组返回，每个模块内按 `updated_at` 降序排列
- `created_at` 为 ISO 8601 时间戳
- 未创建会话的模块返回空数组

---

### 3.9 会话详情

```
GET /sessions/{session_id}
```

| 项目 | 内容 |
|------|------|
| **认证** | 是 |
| **路径参数** | `session_id` (int) |
| **成功响应 (200)** | 见下方示例 |

**响应结构：**

```json
{
  "id": 42,
  "module": "writing",
  "title": "Writing — 2026-05-14 12:34",
  "created_at": "2026-05-14T04:34:00",
  "messages": [
    {
      "id": 1,
      "role": "system",
      "content": "You are a CET writing coach...",
      "created_at": "2026-05-14T04:34:01"
    },
    {
      "id": 2,
      "role": "user",
      "content": "帮我批改这篇作文...",
      "created_at": "2026-05-14T04:34:30"
    },
    {
      "id": 3,
      "role": "assistant",
      "content": "我来分析你的作文...",
      "created_at": "2026-05-14T04:35:00"
    }
  ]
}
```

**`role` 取值：** `"system"` | `"user"` | `"assistant"`

**`messages` 排序：** 按 `created_at` 升序（时间从早到晚）

| 错误码 | HTTP | 条件 |
|--------|------|------|
| `NOT_FOUND` | 404 | 会话不存在或不属于当前用户 |
| `UNAUTHORIZED` | 401 | 未登录 |

**用法：** 前端进入某个历史会话时调用此接口，渲染对话历史。

---

### 3.10 发送消息（SSE 流式）

```
POST /sessions/{session_id}/messages
```

| 项目 | 内容 |
|------|------|
| **认证** | 是 |
| **路径参数** | `session_id` (int) |
| **请求体** | `{ "content": "string" }` |
| **请求头** | `Content-Type: application/json` |
| **响应类型** | `text/event-stream`（Server-Sent Events） |
| **成功响应 (200)** | SSE 事件流 |

**请求校验：**

| 错误码 | HTTP | 条件 |
|--------|------|------|
| `EMPTY_MESSAGE` | 400 | content 为空 |
| `MESSAGE_TOO_LONG` | 400 | content 长度超过 4000 字符 |
| `NOT_FOUND` | 404 | 会话不存在或不属于当前用户 |

**SSE 事件格式：**

每个事件一行 data，格式为：

```
data: {"event":"token","data":"这是"}
data: {"event":"token","data":"AI"}
data: {"event":"token","data":"返回"}
data: {"event":"token","data":"的"}
data: {"event":"token","data":"文本"}
...
data: {"event":"done","data":""}
```

**事件类型：**

| event | data | 说明 |
|-------|------|------|
| `token` | 文本片段 | AI 逐字输出的文本 token，前端需累积拼接显示 |
| `done` | `""` | 流结束。此时 AI 的回话已完整存入数据库 |
| `error` | 错误消息 | 流中断，错误描述在 data 中 |

**前端接收代码示例：**

```javascript
async function sendMessage(sessionId, content) {
  const response = await fetch(
    `http://localhost:5000/sessions/${sessionId}/messages`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({ content }),
    }
  );

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const lines = buffer.split("\n");
    buffer = lines.pop();

    for (const line of lines) {
      if (line.startsWith("data: ")) {
        const payload = JSON.parse(line.slice(6));
        if (payload.event === "token") {
          // 逐字追加到 UI
          appendText(payload.data);
        } else if (payload.event === "done") {
          // 流结束
          onStreamEnd();
        } else if (payload.event === "error") {
          console.error(payload.data);
        }
      }
    }
  }
}
```

**注意事项：**
1. SSE 是**单向流**，浏览器通过 `EventSource` 或 `fetch + ReadableStream` 接收
2. `EventSource` 原生不支持 `POST` + `credentials`，推荐用 `fetch` + `ReadableStream` 方式
3. 收到 `done` 事件后，如需刷新历史消息列表，可调用「会话详情」接口

---

## 4. 前端对接要点

### 4.1 CORS

后端允许的跨域来源（配置于 `config.yaml`）：

```yaml
cors:
  allowed_origins:
    - http://localhost:8080
    - http://127.0.0.1:8080
```

前端开发时需确保请求 Origin 在白名单内。生产环境需修改 `config.yaml` 添加实际域名。

### 4.2 Cookie 认证流程

```
注册/登录 → 后端 Set-Cookie: session_id
          → 浏览器自动携带
          → 后续请求 fetch({ credentials: "include" })
          → 登出 → 后端清除 Cookie
```

**前端需处理的状态：**
- 收到 401 → 跳转到登录页
- 登录/注册成功后 → 跳转到主页（此时 Cookie 已就绪）

### 4.3 典型页面流程

| 页面 | 调用接口 | 说明 |
|------|---------|------|
| 登录页 | `POST /auth/login` | |
| 注册页 | `POST /auth/register` | |
| 首页/模块选择 | `GET /sessions` → `GET /profile` | 并行加载历史会话和用户档案 |
| 写作/阅读/翻译训练 | `POST /sessions` → 创建 → `POST /sessions/{id}/messages` | SSE 流式对话 |
| 历史记录 | `GET /sessions/{id}` | 加载完整对话历史 |
| 设置页 | `GET /profile` → `PUT /profile` | 读取并更新考试信息 |

### 4.4 Session 生命周期

- Session (auth_sessions 表) 有效期 **7 天**
- 到期后自动失效，后端返回 401
- Session Cookie 设置为 `HttpOnly` + `SameSite=Lax`
  - `HttpOnly`：JS 无法读取（防 XSS）
  - `SameSite=Lax`：跨站 GET 导航可携带，POST/PUT 需同站

### 4.5 消息长度限制

- 单条消息最大 **4000 字符**
- 历史消息窗口 **最近 50 条**（用于构建 AI context）

---

## 5. 数据库表结构（参考）

| 表名 | 用途 |
|------|------|
| `users` | 用户账号：id, username, password_hash, created_at |
| `profiles` | 用户档案：user_id, exam_level, exam_date, updated_at |
| `auth_sessions` | 认证会话：user_id, session_id, expires_at, created_at |
| `sessions` | 学习会话：user_id, module, title, created_at, updated_at |
| `messages` | 对话消息：session_id, role, content, created_at |
| `user_words` | 听力生词本：user_id, word, norm_word, term_key, personal_meaning, meaning_source, is_public。公共释义和原形按 term_key 从只读索引读取。 |
| `listening_materials` | 听力练习素材池：scope (public/user), owner_user_id, mode, level, rule_version, target_key, content_json, content_hash。 |
| `listening_exercises` | 听力个人练习：user_id, mode, level, scope, target_key, targets_snapshot_json, material_ids_json, segments_json, items_json, answers_json, revealed_item_ids_json, revealed_translation_ids_json, translation, translation_revealed, results_json, is_current。 |
| `listening_material_history` | 用户已分配素材记录：user_id, material_id, played_at，用于换题优先未分配与已听状态追踪。 |
| `audio_assets` | 音频元数据缓存：scope, owner_user_id, synthesis_key (UNIQUE), status, object_key, mime_type, audio_format, model, voice, speed, byte_size, error_message。音频文件持久化在非公开目录 `CET_AUDIO_DIR`。 |

---

## 6. 听力生词本接口（P1）

### 6.1 配置与词库准备

- 环境变量 `CET_DICTIONARY_PATH`：只读 ECDICT SQLite 索引路径，本地默认为 `<repo_root>/data/dictionary/ecdict.sqlite`（Docker 中挂载为 `/app/dictionary/ecdict.sqlite`）。
- 索引构建命令（在项目根目录执行）：
  ```bash
  python3 backend/scripts/build_ecdict.py
  ```
  脚本会校验固定 CSV SHA-256（`d1ecbdf9ee2b920afb6f430ca6b6bb9f559588cf0dff86e04bd255f9390843cc`），生成 `data/dictionary/ecdict.sqlite` 并复制上游 `LICENSE`。

### 6.2 搜索词条

`GET /listening/terms?q=...`

- **成功响应 (200)**：`{ "items": [{ "word": "deposit", "meaning": "...", "lemma": null, "tag": "cet4 cet6" }] }`
- **词典不可用 (503)**：`{ "error_code": "DICTIONARY_UNAVAILABLE", "message": "词典索引暂时不可用，请稍后重试。" }`

### 6.3 生词本列表

`GET /listening/words`

- **成功响应 (200)**：`{ "items": [{ "id": 1, "word": "deposited", "dictionary_meaning": "...", "personal_meaning": null, "meaning_source": "dictionary", "is_public": true, "lemma": "deposit" }] }`

### 6.4 收藏生词

`POST /listening/words`

- **请求体**：`{ "word": "deposited", "personal_meaning"?: "..." }`
- **成功响应 (201 / 200)**：`{ "item": { ... }, "created": true }`（同账号忽略大小写及多余空白去重，已存在时返回 `created: false`）
- **词典不可用 (503)**：`{ "error_code": "DICTIONARY_UNAVAILABLE", "message": "..." }`（不降级为未收录）

### 6.5 更新个人释义

`PATCH /listening/words/{id}`

- **请求体**：`{ "personal_meaning": "..." }`
- **成功响应 (200)**：`{ "item": { ... } }`

### 6.6 移除生词

`DELETE /listening/words/{id}`

- **成功响应 (204)**：无响应体

### 6.7 生成 AI 参考释义（仅未收录词）

`POST /listening/words/{id}/ai-meaning`

- **成功响应 (200)**：`{ "item": { ..., "meaning_source": "ai" } }`
- **公共词拒绝 (400)**：`{ "error_code": "AI_MEANING_UNLISTED_ONLY", "message": "公共词库已收录该词，仅未收录词支持生成 AI 参考释义。" }`
- **模型失败 (502)**：`{ "error_code": "AI_MEANING_FAILED", "message": "生成参考释义失败，请稍后重试。" }`（保留原有词条与释义）

---

## 7. 听力文本练习接口（P2）

以下接口均需登录认证（未登录返回 `401 UNAUTHORIZED`），且仅操作当前用户自己的生词与练习。

### 7.1 统一练习对象结构

```json
{
  "exercise": {
    "id": 1,
    "mode": "cloze",
    "level": "CET4",
    "segments": [
      { "type": "text", "text": "Our " },
      { "type": "blank", "id": 1 },
      { "type": "text", "text": " covers the trip." }
    ],
    "items": [],
    "answers": { "1": "budget" },
    "results": null,
    "has_translation": true
  }
}
```

- `cloze` 模式：`segments` 为有序文本/空位片段（**空位不含答案**），`items` 为 `[]`；`has_translation` 为 `true` 时可按需展开整段中文，仅在展开后返回 `translation` 字段。
- `examples` 模式：`segments` 为 `[]`，`items` 为 `{ "id": number, "has_translation": boolean, "transcript"?: string, "translation"?: string }[]`；未揭晓时不含 `transcript` 与 `translation` 字段，且两者相互独立按需返回。
- `results`：未核对或重做后为 `null`；核对后为 `Record<string, { "correct": boolean, "answer": string }>`。

### 7.2 生成或复用练习

`POST /listening/exercises`

- **请求体**：
  ```json
  {
    "mode": "cloze",
    "level": "CET4",
    "selection": "auto",
    "word_ids": [1, 2],
    "use_personal": false
  }
  ```
- **选词与范围规则**：
  - `manual`：`cloze` 需 2–6 个属于本人的生词，`examples` 需 1 个。
  - `auto`：空词本返回 `400 EMPTY_NOTEBOOK`；仅有 1 个词时自动转为 `examples`；2–5 个词全选；超过 5 个随机选 5 个。
  - 共享范围由服务端根据词条来源与实际使用的释义自动决定：含未收录词或使用个人释义时为私有池，全部为公共词典释义时才可复用公共池。
- **成功响应 (201)**：`{ "exercise": { ... } }`
- **错误响应**：`400 INVALID_MODE / INVALID_LEVEL / INVALID_SELECTION / INVALID_WORD_IDS / INVALID_WORD_COUNT / EMPTY_NOTEBOOK`，`404 WORD_NOT_FOUND`，`503 DICTIONARY_UNAVAILABLE`，`502 GENERATION_FAILED`

### 7.3 获取当前练习

`GET /listening/exercises/current`

- **成功响应 (200)**：`{ "exercise": { ... } }` 或无进行中练习时 `{ "exercise": null }`（会恢复草稿 `answers`、核对结果 `results` 及已揭晓的 `transcript`）。

### 7.4 同组换题

`POST /listening/exercises/{id}/next`

- **说明**：沿用原练习的目标词快照、难度与实际释义，优先分配本人未分配过的同组素材；不足时仅补生成缺失部分。原词被删除后仍可正常换题。
- **成功响应 (200)**：`{ "exercise": { ... } }`
- **错误响应**：`404 EXERCISE_NOT_FOUND`，`502 GENERATION_FAILED`

### 7.5 保存作答草稿

`PATCH /listening/exercises/{id}/draft`

- **请求体**：`{ "answers": { "1": "deposit" } }`
- **成功响应 (200)**：`{ "exercise": { ... } }`
- **错误响应**：`400 INVALID_ANSWERS / INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND`，`409 EXERCISE_ALREADY_CHECKED`（仅未核对的 `cloze` 练习可保存草稿）

### 7.6 提交核对

`POST /listening/exercises/{id}/check`

- **请求体**：`{ "answers": { "1": "  DEPOSIT " } }`
- **判分规则**：忽略大小写及多余空白，精确匹配目标词形。
- **成功响应 (200)**：`{ "exercise": { ..., "results": { "1": { "correct": true, "answer": "deposit" } } } }`
- **错误响应**：`400 INVALID_ANSWERS / INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND`

### 7.7 清空重做

`POST /listening/exercises/{id}/reset`

- **说明**：清空 `answers` 与 `results` 并收起已展开的段落中文翻译（不重新出题）。
- **成功响应 (200)**：`{ "exercise": { ..., "answers": {}, "results": null } }`
- **错误响应**：`400 INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND`

### 7.8 逐句揭晓原文

`POST /listening/exercises/{id}/reveal/{item_id}`

- **成功响应 (200)**：`{ "id": 2, "transcript": "..." }`（仅返回该句原文；之后调用 `GET /listening/exercises/current` 可恢复已揭晓项）。
- **错误响应**：`404 EXERCISE_NOT_FOUND / ITEM_NOT_FOUND`

### 7.9 展开段落听写中文翻译

`POST /listening/exercises/{id}/translation`

- **说明**：仅支持 `mode == "cloze"`，按需返回该段落的简体中文翻译并持久化展开状态（刷新可恢复）。
- **成功响应 (200)**：`{ "translation": "..." }`
- **错误响应**：`400 INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND / TRANSLATION_NOT_FOUND`

### 7.10 逐句展开例句中文翻译

`POST /listening/exercises/{id}/reveal/{item_id}/translation`

- **说明**：仅支持 `mode == "examples"`，按需返回指定例句的简体中文翻译（与揭晓英文原文互不捆绑，持久化恢复）。
- **成功响应 (200)**：`{ "id": 2, "translation": "..." }`
- **错误响应**：`400 INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND / ITEM_NOT_FOUND / TRANSLATION_NOT_FOUND`

### 7.11 获取练习记录列表

`GET /listening/exercises?mode=all&limit=20&offset=0`

- **查询参数**：
  - `mode`（可选）：`all`（默认）/ `cloze` / `examples`
  - `limit`（可选）：`1–100`，默认 `20`
  - `offset`（可选）：`>= 0`，默认 `0`
- **成功响应 (200)**：`{ "items": [ExerciseSummary...], "total": 12, "has_more": false }`
  - `ExerciseSummary`：`{ id, mode, level, status ("in_progress" | "checked" | "examples"), word_count, target_words, blank_count, filled_count, correct_count, item_count, revealed_count, has_translation, is_current, created_at, updated_at }`
  - **防泄题约定**：未核对的 `cloze` 练习 `target_words` 返回 `null`（核对后返回目标词数组，重做后重新隐藏）；列表响应永不返回 `segments`、`answers`、未揭晓 `transcript` 或 `translation`。
- **错误响应**：`400 INVALID_MODE / INVALID_PAGINATION`

### 7.12 获取单条练习详情

`GET /listening/exercises/{id}`

- **成功响应 (200)**：`{ "exercise": { ... }, "summary": { ... } }`
- **错误响应**：`404 EXERCISE_NOT_FOUND`

### 7.13 删除单条练习记录

`DELETE /listening/exercises/{id}`

- **说明**：仅删除当前用户的该条练习记录，不影响素材池缓存、音频文件与生词本；若删除的为当前练习，自动将最新剩余练习置为 `is_current = 1`。
- **成功响应 (204)**：无响应体
- **错误响应**：`404 EXERCISE_NOT_FOUND`

---

## 8. 听力音频按需合成与播放接口（P3）

以下接口均需登录认证（未登录返回 `401 UNAUTHORIZED`），并严格校验练习归属（非本人练习统一返回 `404 EXERCISE_NOT_FOUND`）。音频响应均携带 `Cache-Control: private, no-store`，且严禁在响应体或响应头中返回原文或答案。

### 8.1 准备段落听写整段音频

`POST /listening/exercises/{id}/audio`

- **适用模式**：仅 `mode == "cloze"`（否则返回 `400 INVALID_EXERCISE_MODE`）。
- **说明**：按 `(scope, owner_user_id, 完整原文, model, voice, speed, format)` 计算唯一合成键；命中本地缓存时零新增 TTS 调用，未命中时执行并发去重（single-flight）并原子写入本地非公开目录。
- **成功响应 (200)**：
  ```json
  {
    "status": "ready",
    "audio_url": "/listening/exercises/1/audio",
    "mime_type": "audio/mpeg",
    "byte_size": 12345,
    "cached": false
  }
  ```
- **错误响应**：`400 INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND`，`503 TTS_NOT_CONFIGURED`，`502 TTS_SYNTHESIS_FAILED`

### 8.2 流式播放段落听写整段音频

`GET /listening/exercises/{id}/audio`

- **适用模式**：仅 `mode == "cloze"`。
- **说明**：若尚未就绪则按需合成；支持 HTTP Range 条件请求，成功返回时自动更新本人 `listening_material_history.played_at`。
- **成功响应 (200 / 206)**：音频二进制流（`audio/mpeg` 或 `audio/wav`）+ `Cache-Control: private, no-store`。
- **错误响应**：`400 INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND`，`503 TTS_NOT_CONFIGURED`，`502 TTS_SYNTHESIS_FAILED`

### 8.3 准备精听单句音频

`POST /listening/exercises/{id}/items/{item_id}/audio`

- **适用模式**：仅 `mode == "examples"` 且 `item_id` 存在（否则 `400 INVALID_EXERCISE_MODE` 或 `404 ITEM_NOT_FOUND`）。
- **说明**：仅按需合成或复用该句音频，不影响同组其他例句，也不会自动揭晓该句原文。
- **成功响应 (200)**：
  ```json
  {
    "status": "ready",
    "item_id": 1,
    "audio_url": "/listening/exercises/1/items/1/audio",
    "mime_type": "audio/mpeg",
    "byte_size": 4567,
    "cached": true
  }
  ```
- **错误响应**：`400 INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND / ITEM_NOT_FOUND`，`503 TTS_NOT_CONFIGURED`，`502 TTS_SYNTHESIS_FAILED`

### 8.4 流式播放精听单句音频

`GET /listening/exercises/{id}/items/{item_id}/audio`

- **适用模式**：仅 `mode == "examples"` 且 `item_id` 存在。
- **说明**：流式返回该句音频（支持 Range），不揭晓原文，成功返回时更新该句对应 `material_id` 的 `played_at`。
- **成功响应 (200 / 206)**：音频二进制流 + `Cache-Control: private, no-store`。
- **错误响应**：`400 INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND / ITEM_NOT_FOUND`，`503 TTS_NOT_CONFIGURED`，`502 TTS_SYNTHESIS_FAILED`

### 8.5 显式记录已听状态

`POST /listening/exercises/{id}/played`

- **请求体（可选）**：`{ "item_id": 1 }`（`examples` 模式可传 `item_id` 标记单句，省略时标记整题关联素材）。
- **成功响应 (200)**：`{ "ok": true }`
- **错误响应**：`400 INVALID_REQUEST / INVALID_EXERCISE_MODE`，`404 EXERCISE_NOT_FOUND / ITEM_NOT_FOUND`
