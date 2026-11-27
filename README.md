# CET Agent

CET Agent 是一个面向大学英语四、六级（CET-4 / CET-6）备考的 Web 学习助手。应用提供写作批改、阅读精读、翻译训练三大模块，支持内置真题题库、MinerU 云端 PDF 真题解析、左题右聊分栏工作台，以及具备 Tool Calling 能力的 AI 教练。

## 功能概览

- 用户注册、登录、登出，基于 Cookie 的 7 天服务端认证会话（支持 `student` 与 `admin` 角色：首位注册用户或 `CET_ADMIN_USERNAMES` 名单内用户自动授予 `admin`）。
- 用户档案管理：考试级别（CET4/CET6）、考试日期、昵称、头像底色、头像图片上传与删除。
- **真题题库（Question Bank）**：按考试级别、模块（写作/阅读/翻译）、子题型、年份、主题筛选，内置 4 道精选真题样例，支持客观题自动判分与练习记录保存。
- **左题右聊分栏工作台**：支持选题绑定到会话、草稿自动保存、SSE 流式对话与 `tool_call` / `question_loaded` 实时联动。
- **Agent Tool Calling**：模型可通过 `search_questions`、`start_question_practice`、`get_answer_key`、`record_practice_result` 主动抽题、核对答案并记录练习成绩。
- **Admin Studio 与 MinerU 云端解析**：管理员可上传 PDF 或 Markdown 真题试卷，调用 MinerU Cloud API v4 提取 Markdown，并通过 LLM 智能拆分为结构化题目草稿，审校后一键发布入库。
- 零外部数据库依赖：采用 Python 内置 `sqlite3`（WAL 模式），开箱即用。

## 听力生词本

登录后从首页或侧栏进入，完整支持：

- **查词与收藏**：基于本地只读 ECDICT SQLite 索引（770,611 词条），支持精确/前缀检索、键盘连续收藏、词形原形提示、个人覆盖释义与移除；词典未收录词条可保存为个人词条并按需生成「AI 参考」释义。
- **两种听力练习**：
  - **多词段落听写**：手选 2–6 个生词或自动随机抽词，生成覆盖全部目标词形的四/六级英文段落，作答时收起选词列表，支持整段音频朗读、草稿自动保存、刷新恢复、逐空核对与清空重做。
  - **单词多语境精听**：选 1 个生词生成 3 条不同场景例句，支持逐句独立播放与反复重听，初始响应不含原文，点击哪句「查看原文」仅返回该句，支持「同词换一组」优先分配未听素材。
- **按需语音合成与持久化缓存**：通过 Xiaomi MiMo TTS（默认 `mimo-v2.5-tts`）服务端按需合成音频并原子写入本地非公开目录（Docker 使用命名卷 `backend_audio:/app/audio`），支持按共享范围隔离的缓存复用、并发去重、单句失败独立重试，无需 COS 账号。详细规则参见[第一版设计](planning/listening/design.md)和[分阶段实施计划](planning/listening/implementation-plan.md)。

### 1. 准备本地词库索引

首次使用前，在项目根目录准备固定版本的 ECDICT（已有 `data/dictionary/ecdict.sqlite` 时可跳过）：

```bash
mkdir -p data/ecdict-validation
base=https://raw.githubusercontent.com/skywind3000/ECDICT/39cfb9672c0906b63569e0453c2e6abfb9ab182a
curl -fL "$base/ecdict.csv" -o data/ecdict-validation/ecdict.csv
curl -fL "$base/LICENSE" -o data/ecdict-validation/LICENSE
python3 backend/scripts/build_ecdict.py
```

脚本会校验 CSV SHA-256 摘要并生成只读查询索引 `data/dictionary/ecdict.sqlite`（同时保留上游 `LICENSE`），不修改业务数据库。本地可用 `CET_DICTIONARY_PATH` 指定其他索引路径；Docker Compose 默认只读挂载 `./data/dictionary`，可用 `CET_DICTIONARY_HOST_DIR` 更换宿主机目录。

### 2. 配置 MiMo TTS（可选，启用语音播放）

在 `backend/.env`（本地开发）或项目根目录 `.env`（Docker Compose）中配置：

```env
CET_AUDIO_DIR=../data/audio          # Docker 中为 /app/audio（挂载 backend_audio 卷）
CET_MIMO_API_KEY=your_mimo_key       # 仅服务端持有，严禁提交到仓库或暴露给前端
CET_MIMO_BASE_URL=https://api.xiaomimimo.com/v1
CET_MIMO_TTS_MODEL=mimo-v2.5-tts
CET_MIMO_TTS_VOICE=mimo_default
CET_MIMO_TTS_FORMAT=mp3              # 可选 mp3 / wav
CET_MIMO_TTS_SPEED=1.0               # 范围 0.5 ~ 2.0
CET_MIMO_TTS_TIMEOUT=60.0
```

未配置 `CET_MIMO_API_KEY` 时应用仍可正常启动，生词本与文本练习不受影响，仅点击播放时提示语音服务未配置（HTTP `503`）。

## 技术栈

| 层级 | 技术 | 说明 |
|---|---|---|
| 后端 | Flask 3.0 + Waitress | REST API、Cookie Session、SSE 流式响应与 Tool Calling |
| 数据库 | SQLite 3 (`sqlite3`) | 用户、档案、真题题库、练习记录、学习会话与消息记录 |
| 文档解析 | MinerU Cloud API v4 (`httpx`) | PDF 上传、任务轮询、Markdown 下载与 LLM 拆题 |
| 模型接口 | OpenAI Python SDK | 支持 OpenAI 兼容的 `base_url`、`api_key`、`model` 配置 |
| 前端 | React 18 + TypeScript + Vite | Material Design 3 界面、左题右聊工作台与 Admin Studio |
| 部署 | Docker Compose + nginx + Waitress | 后端 + 前端双容器部署，数据卷持久化 |

## 快速开始

### 1. 准备环境变量

在项目根目录复制环境变量示例：

```bash
cp .env.docker.example .env
```

编辑 `.env`，至少配置模型接口与会话密钥：

```env
CET_DB_PATH=/app/data/cet_agent.db
CET_ADMIN_USERNAMES=
CET_MINERU_API_KEY=
CET_MINERU_BASE_URL=https://mineru.net/api/v4

CET_MODEL_BASE_URL=https://api.openai.com/v1
CET_MODEL_API_KEY=your_api_key_here
CET_MODEL_NAME=gpt-4o-mini

CET_SESSION_SECRET_KEY=change_this_session_secret
CET_COOKIE_SECURE=false
CET_AUTH_SESSION_CLEANUP_PROBABILITY=0.01
CET_CORS_ALLOWED_ORIGINS=http://localhost:8080
```

### 2. 启动服务

```bash
docker compose up -d --build
```

启动后访问：

```text
http://localhost:8080
```

Docker Compose 会启动两个服务：

- `backend`：Flask 应用，使用 Waitress 监听 `5000`，通过命名卷挂载 `/app/data`（SQLite 数据库）、`/app/uploads`（头像与试卷文件）与 `/app/audio`（非公开听力音频缓存），只读挂载 `/app/dictionary`（ECDICT 词库索引）。
- `frontend`：nginx 静态站点，监听宿主机 `8080`，并反向代理 `/auth`、`/profile`、`/sessions`、`/questions`、`/listening/`、`/admin`、`/health`、`/uploads` 到后端容器。

### 3. 查看健康状态

```bash
curl http://localhost:8080/health
```

期望返回：

```json
{"status":"ok","db":true}
```

## 本地开发

### 后端本地运行

SQLite 无需安装额外数据库服务，复制 `backend/.env.example` 为 `backend/.env` 后即可直接启动：

```bash
cp backend/.env.example backend/.env
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
python backend/app.py
```

默认后端地址：`http://localhost:5000`。

### 前端本地运行

```bash
cd frontend
npm install
npm run dev
```

## 测试与构建

后端单元测试位于 `backend/tests/`：

```bash
python3 -m unittest discover -s backend/tests
```

前端生产构建：

```bash
cd frontend && npm run build
```

## 故障排查

- **词库搜索或收藏返回 `503 DICTIONARY_UNAVAILABLE`**：确认已执行 `python3 backend/scripts/build_ecdict.py` 生成 `data/dictionary/ecdict.sqlite`，并检查 `CET_DICTIONARY_PATH`（Docker 检查 `CET_DICTIONARY_HOST_DIR` 挂载目录中存在 `ecdict.sqlite`）。词库不可用时不会将词条误记为未收录，也不会破坏已有生词本与进行中的练习。
- **点击播放返回 `503 TTS_NOT_CONFIGURED`**：说明服务端未配置 `CET_MIMO_API_KEY`。请在本地 `backend/.env` 或部署 `.env` 中补充密钥后重启后端即可；未配置不影响文本作答与核对。
- **点击播放返回 `502 TTS_SYNTHESIS_FAILED`**：检查网络是否能访问 `CET_MIMO_BASE_URL`（默认 `https://api.xiaomimimo.com/v1`）、`CET_MIMO_TTS_MODEL` 是否为可用模型（如 `mimo-v2.5-tts`）以及密钥额度；单句失败可直接点击「重试播放」，不会重新出题或丢失草稿。
- **容器重启后音频缓存复用**：确保 `docker-compose.yml` 保留了 `backend_audio:/app/audio` 命名卷与 `backend_data:/app/data`；重启后系统会自动清理未完成临时文件并将残留 `pending` 置为可重试，已合成音频直接命中磁盘缓存零额外调用。
- **登录后接口反复返回 `401`**：纯 HTTP 访问（如 `http://localhost:8080`）需保持 `CET_COOKIE_SECURE=false`，并确认前端通过同源代理（Vite `5173` 或 nginx `8080`）访问后端以自动携带 `HttpOnly` Cookie。

## 项目结构

```text
cet-agent/
├── backend/
│   ├── app.py                      # Flask 应用入口、SQLite 初始化/升级、蓝图注册
│   ├── auth.py                     # 注册、登录、登出、角色判定与 Cookie Session
│   ├── config.py                   # 环境变量配置读取（含词库、音频目录与 MiMo TTS）
│   ├── db.py                       # SQLite 连接管理（支持文件与 :memory:）
│   ├── listening.py                # 听力生词本、文本练习与按需音频播放 API
│   ├── messages.py                 # 消息存储、Agent Tool Calling、SSE 流式输出
│   ├── profile.py                  # 用户档案、昵称、头像颜色、头像上传/删除
│   ├── questions.py                # 题库查询/交卷与管理员试卷/题目管理 API
│   ├── scripts/build_ecdict.py     # ECDICT 只读 SQLite 索引构建与校验脚本
│   ├── seed_questions.py           # 内置 4 道四六级精选真题样例
│   ├── sessions.py                 # 学习会话与左侧做题面板工作区绑定
│   ├── schema.sql                  # SQLite 表结构
│   ├── services/
│   │   ├── audio_storage.py        # 音频存储抽象接口与本地原子写入实现
│   │   ├── dictionary.py           # 只读 ECDICT 词库检索服务
│   │   ├── listening_audio.py      # 按需合成、并发去重、缓存复用与已听记录服务
│   │   ├── listening_exercises.py  # 选词、匹配挖空、判分、素材池与练习状态服务
│   │   ├── mimo_tts.py             # Xiaomi MiMo TTS 适配器
│   │   ├── mineru_client.py        # MinerU Cloud API v4 客户端与 LLM 拆题器
│   │   └── model_client.py         # OpenAI 兼容模型客户端（含流式 Tool Calling）
│   ├── prompts/                    # 写作、阅读、翻译模块提示词
│   └── tests/                      # 单元、回归与听力全阶段自动化测试
├── frontend/                       # React 18 + TypeScript + Vite + M3 前端应用
├── planning/listening/             # 听力生词本设计与分阶段实施计划
├── docker-compose.yml              # backend + frontend 容器编排（含音频与词库卷）
├── .env.docker.example             # Docker Compose 环境变量示例
└── backend/.env.example            # 后端本地运行环境变量示例
```

## API 概览

| 方法 | 路径 | 认证 | 说明 |
|---|---|---|---|
| `GET` | `/health` | 否 | 健康检查 |
| `POST` | `/auth/register` | 否 | 注册（返回 `user_id`, `username`, `role`） |
| `POST` | `/auth/login` | 否 | 登录（返回 `user_id`, `username`, `role`） |
| `POST` | `/auth/logout` | 否 | 登出并清除 Cookie |
| `GET` | `/profile` | 是 | 获取用户档案（含 `role`） |
| `PUT` | `/profile` | 是 | 更新考试信息、昵称、头像底色 |
| `POST` | `/profile/avatar` | 是 | 上传头像 |
| `DELETE` | `/profile/avatar` | 是 | 删除头像 |
| `GET` | `/questions` | 是 | 按条件筛选真题列表 |
| `GET` | `/questions/{id}` | 是 | 获取题目详情 |
| `POST` | `/questions/{id}/submit` | 是 | 提交答案并自动判分/记录练习 |
| `POST` | `/sessions` | 是 | 创建会话（可选 `question_id` 绑定真题） |
| `GET` | `/sessions` | 是 | 获取按模块分组的会话列表 |
| `GET` | `/sessions/{id}` | 是 | 获取会话详情、绑定题目与历史消息 |
| `PUT` | `/sessions/{id}/workspace` | 是 | 更新会话绑定题目与草稿答案 |
| `DELETE` | `/sessions/{id}` | 是 | 删除会话 |
| `POST` | `/sessions/{id}/messages` | 是 | 发送消息并流式返回 SSE（`token`/`tool_call`/`question_loaded`/`done`/`error`） |
| `POST` | `/admin/papers/upload` | 管理员 | 上传 PDF 或 Markdown 真题试卷 |
| `GET` | `/admin/papers` | 管理员 | 查看试卷列表 |
| `GET` | `/admin/papers/{id}` | 管理员 | 查看试卷详情与拆出的题目 |
| `POST` | `/admin/papers/{id}/parse` | 管理员 | 轮询 MinerU 结果并调用 LLM 智能拆题 |
| `POST` | `/admin/papers/{id}/publish` | 管理员 | 一键发布试卷及关联题目 |
| `POST/PUT/DELETE` | `/admin/questions` | 管理员 | 单题增删改 |
| `GET` | `/listening/terms` | 是 | 本地 ECDICT 词库精确/前缀检索 |
| `GET/POST/PATCH/DELETE` | `/listening/words` | 是 | 个人听力生词本增删改查及 AI 参考释义 |
| `GET/POST/PATCH` | `/listening/exercises/*` | 是 | 段落听写与多语境例句生成、草稿、核对、重做、换题与逐句揭晓 |
| `GET/POST` | `/listening/exercises/*/audio` | 是 | 按需合成、流式播放整段/单句音频及记录已听状态 |
