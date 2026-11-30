import { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, Check, ChevronDown, ChevronUp, Eye, FileText, Languages, ListChecks, Loader2, Plus, RotateCcw, Shuffle, Sparkles, Trash2, Volume2, Wand2, X } from "lucide-react";
import * as api from "../api/listening";
import type { Answers, AudioReady, Exercise, ExerciseSummary, Level, Mode, NotebookWord, Selection } from "../api/listening";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { formatRelativeTime } from "../utils/format";

type Props = { words: NotebookWord[]; username: string; defaultLevel: Level; loadingWords: boolean;
  wordsError: string; retryWords: () => void; openNotebook: () => void };
const msg = (err: unknown) => err instanceof Error ? err.message : "请求失败，请重试";

function Setup({ words, defaultLevel, busy, onStart }: Pick<Props, "words" | "defaultLevel"> & {
  busy: boolean; onStart: (config: Selection) => void;
}) {
  const [mode, setMode] = useState<Mode>(words.length === 1 ? "examples" : "cloze");
  const [level, setLevel] = useState<Level>(defaultLevel);
  const [manual, setManual] = useState(false);
  const [selected, setSelected] = useState<number[]>(words.length === 1 ? [words[0].id] : []);
  const [personal, setPersonal] = useState(false);

  useEffect(() => {
    const validIds = new Set(words.map(w => w.id));
    if (words.length === 1) {
      setMode("examples");
      setSelected([words[0].id]);
      return;
    }
    setSelected(prev => prev.filter(id => validIds.has(id)).slice(0, 6));
  }, [words]);

  useEffect(() => {
    setLevel(defaultLevel);
  }, [defaultLevel]);

  const pick = mode === "examples" || manual;
  const valid = mode === "examples" ? selected.length === 1 : !manual || (selected.length >= 2 && selected.length <= 6);
  const selectedWord = mode === "examples" && selected.length === 1 ? words.find(w => w.id === selected[0]) : undefined;
  const levelLabel = level === "CET4" ? "四级 CET-4" : "六级 CET-6";
  const summary = mode === "examples"
    ? (selectedWord ? `${levelLabel} · 多语境例句 · ${selectedWord.word}` : "请从上方选择 1 个生词开始精听")
    : manual
      ? (selected.length < 2 ? `再选 ${2 - selected.length} 个生词即可生成（至少 2 个）` : `${levelLabel} · 段落填空 · 已选 ${selected.length} 词`)
      : `${levelLabel} · 段落填空 · 自动选 ${Math.min(words.length, 5)} 词`;

  return <form onSubmit={e => { e.preventDefault(); if (!busy && valid) onStart({ mode, level,
    selection: pick ? "manual" : "auto", word_ids: pick ? selected : [], use_personal: personal }); }}>
    <div className="setup-card" aria-busy={busy}>
      <div className="setup-header">
        <div className="setup-header-title">
          <span className="setup-icon-badge" aria-hidden="true"><Sparkles size={18} /></span>
          <div>
            <h3>新建听力练习</h3>
            <p>根据生词本定制专属听写段落或精听例句</p>
          </div>
        </div>
        <span className="setup-word-total">词本 {words.length} 词</span>
      </div>

      {words.length === 1 && (
        <p className="exercise-hint">当前生词本仅有 1 个词，已自动切换为「多语境例句」；再收藏 1 个生词即可使用「段落填空」。</p>
      )}

      <div className="setup-section">
        <span className="setup-label">练习类型</span>
        <div className="setup-mode-grid" role="group" aria-label="练习类型">
          <button
            type="button"
            className={`setup-mode-card${mode === "cloze" ? " is-active" : ""}`}
            disabled={busy || words.length < 2}
            aria-pressed={mode === "cloze"}
            onClick={() => {
              if (mode !== "cloze") {
                setMode("cloze");
                setSelected([]);
              }
            }}
          >
            <div className="setup-mode-card-top">
              <span className="setup-mode-icon" aria-hidden="true"><FileText size={18} /></span>
              {mode === "cloze" && <span className="setup-mode-check" aria-hidden="true"><Check size={14} /></span>}
            </div>
            <strong>段落填空</strong>
            <span>{words.length < 2 ? "需至少 2 个生词解锁" : "2–6 个生词串联成篇，听写核对"}</span>
          </button>

          <button
            type="button"
            className={`setup-mode-card${mode === "examples" ? " is-active" : ""}`}
            disabled={busy}
            aria-pressed={mode === "examples"}
            onClick={() => {
              if (mode !== "examples") {
                setMode("examples");
                setSelected(words.length === 1 ? [words[0].id] : []);
              }
            }}
          >
            <div className="setup-mode-card-top">
              <span className="setup-mode-icon" aria-hidden="true"><BookOpen size={18} /></span>
              {mode === "examples" && <span className="setup-mode-check" aria-hidden="true"><Check size={14} /></span>}
            </div>
            <strong>多语境例句</strong>
            <span>围绕 1 个生词生成 3 组真实语境例句</span>
          </button>
        </div>
      </div>

      <div className="setup-controls-row">
        <div className="setup-control-group">
          <span className="setup-label">考试难度</span>
          <div className="setup-segmented" role="group" aria-label="考试难度">
            <button
              type="button"
              className={`setup-seg-btn${level === "CET4" ? " is-active" : ""}`}
              disabled={busy}
              aria-pressed={level === "CET4"}
              onClick={() => setLevel("CET4")}
            >四级 CET-4</button>
            <button
              type="button"
              className={`setup-seg-btn${level === "CET6" ? " is-active" : ""}`}
              disabled={busy}
              aria-pressed={level === "CET6"}
              onClick={() => setLevel("CET6")}
            >六级 CET-6</button>
          </div>
        </div>

        {mode === "cloze" && (
          <div className="setup-control-group">
            <span className="setup-label">选词方式</span>
            <div className="setup-segmented" role="group" aria-label="选词方式">
              <button
                type="button"
                className={`setup-seg-btn${!manual ? " is-active" : ""}`}
                disabled={busy}
                aria-pressed={!manual}
                onClick={() => { setManual(false); setSelected([]); }}
              >自动选 {Math.min(words.length, 5)} 词</button>
              <button
                type="button"
                className={`setup-seg-btn${manual ? " is-active" : ""}`}
                disabled={busy}
                aria-pressed={manual}
                onClick={() => setManual(true)}
              >手动选 2–6 词</button>
            </div>
          </div>
        )}
      </div>

      {pick && (
        <div className="setup-word-picker">
          <div className="setup-word-picker-head">
            <span className="setup-label">{mode === "examples" ? "选择精听生词" : "挑选入题生词"}</span>
            <div className="setup-word-picker-actions">
              <span className={`setup-word-count${valid ? " is-ready" : ""}`}>
                {mode === "examples" ? (selected.length === 1 ? "已选 1 / 1" : "待选 1 词") : `已选 ${selected.length} / 6`}
              </span>
              {mode === "cloze" && selected.length > 0 && (
                <button
                  type="button"
                  className="setup-clear-btn"
                  disabled={busy}
                  onClick={() => setSelected([])}
                ><X size={13} /> 清空</button>
              )}
            </div>
          </div>
          <div className="setup-word-grid" role="group" aria-label="生词选择">
            {words.map(w => {
              const isSelected = selected.includes(w.id);
              const chipDisabled = busy || (mode === "cloze" && selected.length >= 6 && !isSelected);
              return (
                <button
                  key={w.id}
                  type="button"
                  className={`setup-word-chip${isSelected ? " is-selected" : ""}`}
                  disabled={chipDisabled}
                  aria-pressed={isSelected}
                  onClick={() => setSelected(ids => mode === "examples"
                    ? [w.id]
                    : ids.includes(w.id) ? ids.filter(id => id !== w.id) : [...ids, w.id])}
                >
                  {isSelected && <Check size={14} aria-hidden="true" />}
                  <span lang="en">{w.word}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <label className="setup-switch-row">
        <div className="setup-switch-copy">
          <strong>优先按我的释义练</strong>
          <span>优先围绕生词本中你标注的个人释义出题</span>
        </div>
        <span className="setup-switch">
          <input
            type="checkbox"
            checked={personal}
            disabled={busy}
            onChange={e => setPersonal(e.target.checked)}
          />
          <span className="setup-switch-track" aria-hidden="true">
            <span className="setup-switch-thumb" />
          </span>
        </span>
      </label>

      <div className="setup-footer">
        <span className={`setup-summary${!valid ? " is-incomplete" : ""}`}>
          {summary}{valid && personal ? " · 优先个人释义" : ""}
        </span>
        <button type="submit" disabled={busy || !valid} className="m3-btn-filled setup-submit-btn">
          {busy ? <><Loader2 size={16} className="exercise-spin" />生成中…</> : <><Wand2 size={16} />生成练习</>}
        </button>
      </div>
    </div>
  </form>;
}

// Serialize writes per exercise, including across tab switches within the app.
const pendingWrites = new Map<string, Promise<{ exercise: Exercise; summary?: ExerciseSummary } | undefined>>();
function persist(key: string, exerciseId: number, answers: Answers) {
  const payload = JSON.stringify(answers);
  const next = (pendingWrites.get(key) || Promise.resolve(undefined))
    .catch(() => undefined)
    .then(async () => {
      if (sessionStorage.getItem(key) !== payload) return undefined;
      const res = await api.saveDraft(exerciseId, answers);
      if (sessionStorage.getItem(key) === payload) sessionStorage.removeItem(key);
      return res;
    });
  pendingWrites.set(key, next);
  void next.finally(() => { if (pendingWrites.get(key) === next) pendingWrites.delete(key); }).catch(() => {});
  return next;
}

function AudioControl({
  label,
  prepare,
  onPlayed,
  onRegisterPlaying,
  compact = false,
}: {
  label: string;
  prepare: () => Promise<AudioReady>;
  onPlayed: () => void;
  onRegisterPlaying: (el: HTMLAudioElement) => void;
  compact?: boolean;
}) {
  const [status, setStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [error, setError] = useState("");
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const inFlight = useRef(false);
  const mounted = useRef(true);
  const autoPlayPending = useRef(false);
  const playedReported = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      audioRef.current?.pause();
    };
  }, []);

  useEffect(() => {
    if (status === "ready" && audioUrl && autoPlayPending.current && audioRef.current) {
      autoPlayPending.current = false;
      const el = audioRef.current;
      onRegisterPlaying(el);
      void el.play().catch(() => {
        // Browser autoplay policy may require an explicit tap on the audio element.
      });
    }
  }, [status, audioUrl, onRegisterPlaying]);

  async function loadAndPlay() {
    if (inFlight.current) return;
    if (status === "ready" && audioRef.current) {
      const el = audioRef.current;
      onRegisterPlaying(el);
      el.currentTime = 0;
      void el.play().catch(() => {});
      return;
    }
    inFlight.current = true;
    setStatus("loading");
    setError("");
    try {
      const res = await prepare();
      if (!mounted.current) return;
      autoPlayPending.current = true;
      setAudioUrl(res.audio_url);
      setStatus("ready");
    } catch (err) {
      if (!mounted.current) return;
      setError(msg(err));
      setStatus("error");
    } finally {
      inFlight.current = false;
    }
  }

  return (
    <div className={compact ? "exercise-audio-inline" : "exercise-audio-bar"}>
      {status === "ready" && audioUrl ? (
        <div className="exercise-audio-player">
          <audio
            ref={audioRef}
            className="exercise-audio-el"
            controls
            preload="auto"
            src={audioUrl}
            aria-label={label}
            onPlay={(e) => {
              onRegisterPlaying(e.currentTarget);
              if (!playedReported.current) {
                playedReported.current = true;
                onPlayed();
              }
            }}
            onError={() => {
              if (!mounted.current) return;
              setStatus("error");
              setAudioUrl(null);
              setError("音频加载失败，请重试播放。");
            }}
          />
          <button
            type="button"
            className="m3-btn-outlined m3-btn-sm"
            onClick={() => void loadAndPlay()}
          >
            <RotateCcw size={15} />重听
          </button>
        </div>
      ) : (
        <button
          type="button"
          className={compact ? "m3-btn-outlined m3-btn-sm" : "m3-btn-filled"}
          disabled={status === "loading"}
          onClick={() => void loadAndPlay()}
        >
          {status === "loading" ? (
            <><Loader2 size={16} className="exercise-spin" />合成中…</>
          ) : (
            <><Volume2 size={16} />{status === "error" ? "重试播放" : label}</>
          )}
        </button>
      )}
      {status === "error" && error && (
        <p className="exercise-audio-error" role="alert">{error}</p>
      )}
    </div>
  );
}

function ExercisePanel({
  ex,
  username,
  replace,
  onCreatedNext,
  onSummaryUpdated,
  onOpenSetup,
  embedded = false,
}: {
  ex: Exercise;
  username: string;
  replace: (e: Exercise, summary?: ExerciseSummary) => void;
  onCreatedNext: (e: Exercise, summary?: ExerciseSummary) => void;
  onSummaryUpdated?: (summary: ExerciseSummary) => void;
  onOpenSetup: () => void;
  embedded?: boolean;
}) {
  const storageKey = `cet:listening:draft:${username}:${ex.id}`;
  const [answers, setAnswers] = useState<Answers>(() => {
    try { return (!ex.results && JSON.parse(sessionStorage.getItem(storageKey) || "null")) || ex.answers; }
    catch { return ex.answers; }
  });
  const [error, setError] = useState("");
  const [working, setWorking] = useState("");
  const [saveLabel, setSaveLabel] = useState("");
  const [showClozeTranslation, setShowClozeTranslation] = useState(() => Boolean(ex.translation));
  const [openItemTranslations, setOpenItemTranslations] = useState<Record<number, boolean>>(() =>
    Object.fromEntries(ex.items.filter(it => it.translation).map(it => [it.id, true]))
  );
  const lock = useRef(false);
  const activeAudio = useRef<HTMLAudioElement | null>(null);
  const latestRef = useRef({ ex, answers, storageKey, onSummaryUpdated });
  latestRef.current = { ex, answers, storageKey, onSummaryUpdated };
  const registerPlaying = useCallback((el: HTMLAudioElement) => {
    if (activeAudio.current && activeAudio.current !== el) {
      activeAudio.current.pause();
    }
    activeAudio.current = el;
  }, []);
  useEffect(() => {
    if (ex.results || !sessionStorage.getItem(storageKey)) return;
    let active = true;
    const timer = setTimeout(() => {
      persist(storageKey, ex.id, answers)
        .then(res => {
          if (active) setSaveLabel("已保存");
          if (res?.summary) onSummaryUpdated?.(res.summary);
        })
        .catch(err => { if (active) setSaveLabel(`草稿暂存在本页：${msg(err)}`); });
    }, 350);
    return () => { active = false; clearTimeout(timer); };
  }, [answers, ex.id, ex.results, onSummaryUpdated, storageKey]);
  useEffect(() => {
    return () => {
      const cur = latestRef.current;
      if (cur.ex.mode === "cloze" && !cur.ex.results && sessionStorage.getItem(cur.storageKey)) {
        void persist(cur.storageKey, cur.ex.id, cur.answers)
          .then(res => { if (res?.summary) cur.onSummaryUpdated?.(res.summary); })
          .catch(() => {});
      }
    };
  }, []);
  async function act(action: string, task: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true; setWorking(action); setError("");
    try {
      if (ex.mode === "cloze" && !ex.results) {
        const res = await persist(storageKey, ex.id, answers);
        if (res?.summary) onSummaryUpdated?.(res.summary);
      }
      await task();
    } catch (err) { setError(msg(err)); }
    finally { lock.current = false; setWorking(""); }
  }
  const score = ex.results && Object.values(ex.results).filter(r => r.correct).length;
  return <section className={`exercise-panel${embedded ? " is-embedded" : ""}`} aria-label="当前练习">
    {!embedded && <header><h2>{ex.mode === "cloze" ? "段落填空" : "多语境例句"}</h2><small>{ex.level === "CET4" ? "四级" : "六级"} · 听力练习</small></header>}
    {ex.mode === "cloze" ? <>
      <AudioControl
        label="播放段落朗读"
        prepare={() => api.prepareExerciseAudio(ex.id)}
        onPlayed={() => { void api.markPlayed(ex.id).catch(() => {}); }}
        onRegisterPlaying={registerPlaying}
      />
      <div className="exercise-passage" lang="en">{ex.segments.map((s, i) => {
        if (s.type === "text") return s.text;
        const result = ex.results?.[s.id];
        const stateClass = result ? (result.correct ? " is-correct" : " is-wrong") : "";
        return <span key={i} className={`exercise-blank${stateClass}`}>
          <input aria-label={`空 ${s.id}`} autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={120}
            disabled={!!working || !!ex.results} value={answers[s.id] || ""} onChange={e => {
              const updated = { ...answers, [s.id]: e.target.value }; setAnswers(updated);
              sessionStorage.setItem(storageKey, JSON.stringify(updated)); setSaveLabel("待保存");
            }} />{result && <span className="exercise-mark">{result.correct ? "✓" : `✗ ${result.answer}`}</span>}
        </span>;
      })}</div>
      {ex.results ? <p className="exercise-score" role="status">答对 {score} / {Object.keys(ex.results).length} 空</p>
        : saveLabel ? <small className="exercise-status" role="status">{saveLabel}</small> : null}
      {(ex.has_translation || ex.translation) && (
        <div className="exercise-translation-block">
          <button
            type="button"
            className="m3-btn-outlined m3-btn-sm"
            disabled={!ex.translation && !!working}
            onClick={() => {
              if (ex.translation) {
                setShowClozeTranslation(v => !v);
              } else {
                void act("translation", async () => {
                  const res = await api.revealExerciseTranslation(ex.id);
                  replace({ ...ex, translation: res.translation });
                  setShowClozeTranslation(true);
                });
              }
            }}
          >
            <Languages size={15} />
            {working === "translation" ? "加载中…" : showClozeTranslation && ex.translation ? "收起中文" : "查看中文"}
          </button>
          {showClozeTranslation && ex.translation && (
            <p className="exercise-translation" lang="zh-CN">{ex.translation}</p>
          )}
        </div>
      )}
    </> : <ol className="exercise-sentences">{ex.items.map((item, i) => <li key={item.id}>
      <div className="exercise-sentence-head">
        <b>例句 {i + 1}</b>
        <div className="exercise-sentence-actions">
          <AudioControl
            compact
            label="播放例句"
            prepare={() => api.prepareItemAudio(ex.id, item.id)}
            onPlayed={() => { void api.markPlayed(ex.id, item.id).catch(() => {}); }}
            onRegisterPlaying={registerPlaying}
          />
          {(item.has_translation || item.translation) && (
            <button
              type="button"
              disabled={!item.translation && !!working}
              className="m3-btn-outlined m3-btn-sm"
              onClick={() => {
                if (item.translation) {
                  setOpenItemTranslations(prev => ({ ...prev, [item.id]: !prev[item.id] }));
                } else {
                  void act("reveal-translation", async () => {
                    const res = await api.revealItemTranslation(ex.id, item.id);
                    replace({
                      ...ex,
                      items: ex.items.map(it => it.id === item.id ? { ...it, translation: res.translation } : it),
                    });
                    setOpenItemTranslations(prev => ({ ...prev, [item.id]: true }));
                  });
                }
              }}
            >
              <Languages size={15} />
              {openItemTranslations[item.id] && item.translation ? "收起中文" : "查看中文"}
            </button>
          )}
          {!item.transcript && <button disabled={!!working} className="m3-btn-outlined m3-btn-sm"
            onClick={() => void act("reveal", async () => { const result = await api.revealItem(ex.id, item.id);
              replace({ ...ex, items: ex.items.map(it => it.id === item.id ? { ...it, transcript: result.transcript } : it) }); })}><Eye size={16} />查看原文</button>}
        </div>
      </div>
      {item.transcript && <p lang="en">{item.transcript}</p>}
      {openItemTranslations[item.id] && item.translation && (
        <p className="exercise-translation exercise-sentence-translation" lang="zh-CN">{item.translation}</p>
      )}
    </li>)}</ol>}
    {error && <p className="exercise-error" role="alert">{error}</p>}
    <div className="exercise-options exercise-actions-bar">
      {ex.mode === "cloze" && (ex.results ? <button disabled={!!working} className="m3-btn-filled" onClick={() => void act("reset", async () => {
        const res = await api.resetExercise(ex.id); sessionStorage.removeItem(storageKey); setSaveLabel(""); setAnswers(res.exercise.answers); setShowClozeTranslation(false); replace(res.exercise, res.summary);
      })}><RotateCcw size={16} />重做</button> : <button disabled={!!working} className="m3-btn-filled" onClick={() => void act("check", async () => {
        const res = await api.checkExercise(ex.id, answers);
        replace(res.exercise, res.summary);
        sessionStorage.removeItem(storageKey);
      })}><Check size={16} />核对答案</button>)}
      <button className="m3-btn-outlined" disabled={!!working} onClick={() => void act("next", async () => {
        const res = await api.nextExercise(ex.id);
        onCreatedNext(res.exercise, res.summary);
      })}><Shuffle size={16} />{working === "next" ? "换题中…" : "同词换一组"}</button>
      <button className="m3-btn-outlined" disabled={!!working} onClick={() => void act("select", async () => onOpenSetup())}><ListChecks size={16} />重新选词</button>
    </div>
  </section>;
}

function buildFallbackSummary(ex: Exercise): ExerciseSummary {
  const blanks = ex.segments.filter(s => s.type === "blank");
  const filledCount = blanks.filter(s => (ex.answers[String(s.id)] || "").trim()).length;
  const correctCount = ex.results ? Object.values(ex.results).filter(r => r.correct).length : null;
  return {
    id: ex.id,
    mode: ex.mode,
    level: ex.level,
    status: ex.mode === "examples" ? "examples" : ex.results ? "checked" : "in_progress",
    word_count: blanks.length || (ex.items.length ? 1 : 0),
    target_words: null,
    blank_count: blanks.length,
    filled_count: filledCount,
    correct_count: correctCount,
    item_count: ex.items.length,
    revealed_count: ex.items.filter(it => Boolean(it.transcript)).length,
    has_translation: Boolean(ex.has_translation || ex.translation || ex.items.some(it => it.has_translation || it.translation)),
    is_current: true,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };
}

function formatCardTitle(rec: ExerciseSummary): string {
  if (rec.target_words && rec.target_words.length > 0) {
    return rec.target_words.join(" · ");
  }
  return `段落听写 · ${rec.word_count} 个生词`;
}

function formatCardStatus(rec: ExerciseSummary): string {
  if (rec.mode === "examples") {
    return `${rec.item_count} 条例句 · 已看原文 ${rec.revealed_count}/${rec.item_count}`;
  }
  if (rec.status === "checked") {
    return `答对 ${rec.correct_count ?? 0} / ${rec.blank_count} 空`;
  }
  if (rec.filled_count > 0) {
    return `进行中 · 已填 ${rec.filled_count}/${rec.blank_count}`;
  }
  return `待作答 · ${rec.blank_count} 空`;
}

const FILTER_OPTIONS: { value: "all" | Mode; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "cloze", label: "段落填空" },
  { value: "examples", label: "多语境例句" },
];

export function ListeningPractice(props: Props) {
  const expandedKey = `cet:listening:expanded:${props.username}`;
  const [filterMode, setFilterMode] = useState<"all" | Mode>("all");
  const [records, setRecords] = useState<ExerciseSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [listError, setListError] = useState("");
  const [listRetry, setListRetry] = useState(0);

  const [showSetup, setShowSetup] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState("");

  const [expandedId, setExpandedId] = useState<number | null>(() => {
    const raw = sessionStorage.getItem(expandedKey);
    const parsed = raw ? Number(raw) : NaN;
    return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
  });
  const [detailCache, setDetailCache] = useState<Record<number, Exercise>>({});
  const [loadingDetailId, setLoadingDetailId] = useState<number | null>(null);
  const [detailError, setDetailError] = useState("");
  const [detailRetry, setDetailRetry] = useState(0);

  const [deleting, setDeleting] = useState<ExerciseSummary | null>(null);
  const [busyDelete, setBusyDelete] = useState(false);

  const lock = useRef(false);
  const initializedRef = useRef(false);
  const expandedIdRef = useRef(expandedId);
  expandedIdRef.current = expandedId;
  const detailCacheRef = useRef(detailCache);
  detailCacheRef.current = detailCache;

  const setExpanded = useCallback((nextId: number | null) => {
    setExpandedId(nextId);
    if (nextId === null) {
      sessionStorage.removeItem(expandedKey);
    } else {
      sessionStorage.setItem(expandedKey, String(nextId));
    }
  }, [expandedKey]);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingList(true);
    setListError("");
    api.listExercises({ mode: filterMode, limit: 20, offset: 0 }, controller.signal)
      .then(res => {
        if (controller.signal.aborted) return;
        setRecords(res.items);
        setTotal(res.total);
        setHasMore(res.has_more);

        if (!initializedRef.current && filterMode === "all") {
          initializedRef.current = true;
          if (res.items.length === 0) {
            setShowSetup(true);
            setExpanded(null);
          } else {
            const currentExpanded = expandedIdRef.current;
            const hasSaved = currentExpanded !== null && res.items.some(it => it.id === currentExpanded);
            const fallback = res.items.find(it => it.is_current) ?? res.items[0];
            setExpanded(hasSaved ? currentExpanded : fallback.id);
          }
        } else if (expandedIdRef.current !== null && !res.items.some(it => it.id === expandedIdRef.current)) {
          setExpanded(null);
        }
      })
      .catch(err => {
        if (!controller.signal.aborted) setListError(msg(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingList(false);
      });
    return () => controller.abort();
  }, [filterMode, listRetry, setExpanded]);

  useEffect(() => {
    if (expandedId === null) {
      setLoadingDetailId(null);
      setDetailError("");
      return;
    }
    if (detailCacheRef.current[expandedId]) {
      setLoadingDetailId(null);
      setDetailError("");
      return;
    }
    const controller = new AbortController();
    setLoadingDetailId(expandedId);
    setDetailError("");
    api.getExercise(expandedId, controller.signal)
      .then(({ exercise, summary }) => {
        if (controller.signal.aborted) return;
        setDetailCache(prev => ({ ...prev, [exercise.id]: exercise }));
        setRecords(prev => prev.map(r => r.id === summary.id ? summary : r));
      })
      .catch(err => {
        if (!controller.signal.aborted) setDetailError(msg(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingDetailId(curr => curr === expandedId ? null : curr);
        }
      });
    return () => controller.abort();
  }, [expandedId, detailRetry]);

  const handleSummaryUpdated = useCallback((summary: ExerciseSummary) => {
    setRecords(prev => prev.map(r => r.id === summary.id ? summary : r));
  }, []);

  const handleReplaceExercise = useCallback((updatedEx: Exercise, updatedSummary?: ExerciseSummary) => {
    setDetailCache(prev => ({ ...prev, [updatedEx.id]: updatedEx }));
    if (updatedSummary) {
      setRecords(prev => prev.map(r => r.id === updatedSummary.id ? updatedSummary : r));
      return;
    }
    setRecords(prev => prev.map(r => {
      if (r.id !== updatedEx.id) return r;
      if (updatedEx.mode === "examples") {
        const revealedCount = updatedEx.items.filter(it => Boolean(it.transcript)).length;
        return { ...r, revealed_count: revealedCount };
      }
      return r;
    }));
  }, []);

  const handleCreatedOrNext = useCallback((newEx: Exercise, newSummary?: ExerciseSummary) => {
    const summary = newSummary ?? buildFallbackSummary(newEx);
    setDetailCache(prev => ({ ...prev, [newEx.id]: newEx }));
    setExpanded(newEx.id);
    setDetailError("");
    setShowSetup(false);
    if (filterMode !== "all" && filterMode !== newEx.mode) {
      setFilterMode("all");
      return;
    }
    setRecords(prev => {
      const rest = prev.filter(r => r.id !== summary.id).map(r => ({ ...r, is_current: false }));
      return [summary, ...rest];
    });
    setTotal(t => t + 1);
  }, [filterMode, setExpanded]);

  async function start(options: Selection) {
    if (lock.current) return;
    lock.current = true; setCreating(true); setCreateError("");
    try {
      const res = await api.startExercise(options);
      handleCreatedOrNext(res.exercise, res.summary);
    } catch (err) {
      setCreateError(msg(err));
    } finally {
      setCreating(false); lock.current = false;
    }
  }

  async function loadMore() {
    if (loadingMore || !hasMore) return;
    setLoadingMore(true);
    try {
      const res = await api.listExercises({ mode: filterMode, limit: 20, offset: records.length });
      setRecords(prev => {
        const existing = new Set(prev.map(r => r.id));
        return [...prev, ...res.items.filter(it => !existing.has(it.id))];
      });
      setTotal(res.total);
      setHasMore(res.has_more);
    } catch (err) {
      setListError(msg(err));
    } finally {
      setLoadingMore(false);
    }
  }

  async function confirmDelete() {
    if (!deleting || busyDelete) return;
    const target = deleting;
    setBusyDelete(true);
    try {
      await api.deleteExercise(target.id);
      setDeleting(null);
      setRecords(prev => prev.filter(r => r.id !== target.id));
      setTotal(t => Math.max(0, t - 1));
      setDetailCache(prev => {
        if (!(target.id in prev)) return prev;
        const copy = { ...prev };
        delete copy[target.id];
        return copy;
      });
      if (expandedId === target.id) {
        setExpanded(null);
      }
    } catch (err) {
      setListError(msg(err));
    } finally {
      setBusyDelete(false);
    }
  }

  function toggleCard(id: number) {
    setDetailError("");
    if (expandedId === id) {
      setExpanded(null);
    } else {
      setExpanded(id);
    }
  }

  return (
    <div className="practice-page">
      <div className="practice-toolbar">
        <div className="practice-filters" role="group" aria-label="练习类型筛选">
          {FILTER_OPTIONS.map(opt => (
            <button
              key={opt.value}
              type="button"
              className={filterMode === opt.value ? "m3-btn-filled m3-btn-sm" : "m3-btn-outlined m3-btn-sm"}
              aria-pressed={filterMode === opt.value}
              onClick={() => setFilterMode(opt.value)}
            >
              {opt.label}
            </button>
          ))}
          {!loadingList && <small className="practice-total">共 {total} 条</small>}
        </div>
        <button
          type="button"
          className={showSetup ? "m3-btn-outlined m3-btn-sm" : "m3-btn-filled m3-btn-sm"}
          onClick={() => { setCreateError(""); setShowSetup(s => !s); }}
        >
          {showSetup ? <><X size={15} />收起新建</> : <><Plus size={15} />新建练习</>}
        </button>
      </div>

      {showSetup && (
        <section className="exercise-setup-wrap" aria-label="新建听力练习">
          {props.loadingWords ? (
            <p className="listening-note" role="status">正在读取词表…</p>
          ) : props.wordsError ? (
            <p className="exercise-error" role="alert">
              {props.wordsError}{" "}
              <button type="button" className="m3-btn-outlined m3-btn-sm" onClick={props.retryWords}>重试</button>
            </p>
          ) : !props.words.length ? (
            <p className="listening-note">
              尚无可练习的词。{" "}
              <button type="button" className="m3-btn-outlined m3-btn-sm" onClick={props.openNotebook}>去收藏</button>
            </p>
          ) : (
            <Setup words={props.words} defaultLevel={props.defaultLevel} busy={creating} onStart={options => void start(options)} />
          )}
          {createError && <p className="exercise-error" role="alert">{createError}</p>}
        </section>
      )}

      {loadingList ? (
        <p className="listening-note" role="status">正在加载练习记录…</p>
      ) : listError ? (
        <div className="exercise-error" role="alert">
          {listError}{" "}
          <button type="button" className="m3-btn-outlined m3-btn-sm" onClick={() => setListRetry(n => n + 1)}>重试</button>
        </div>
      ) : !records.length ? (
        <p className="listening-note">
          {filterMode === "all"
            ? "还没有听力练习记录，可在上方选择生词生成第一组练习。"
            : `暂无「${filterMode === "cloze" ? "段落填空" : "多语境例句"}」练习记录。`}
        </p>
      ) : (
        <div className="practice-records" aria-label="听力练习记录">
          {records.map(rec => {
            const expanded = expandedId === rec.id;
            const detail = detailCache[rec.id];
            const isLoadingThis = expanded && loadingDetailId === rec.id && !detail;
            const timeLabel = formatRelativeTime(rec.updated_at || rec.created_at || undefined);
            return (
              <article key={rec.id} className={`practice-card${expanded ? " is-expanded" : ""}`}>
                <div className="practice-card-head">
                  <button
                    type="button"
                    className="practice-card-toggle"
                    aria-expanded={expanded}
                    onClick={() => toggleCard(rec.id)}
                  >
                    <div className="practice-card-main">
                      <div className="practice-card-meta">
                        <span className={`practice-badge ${rec.mode === "cloze" ? "is-cloze" : "is-examples"}`}>
                          {rec.mode === "cloze" ? "段落填空" : "多语境例句"}
                        </span>
                        <span className="practice-badge">{rec.level === "CET4" ? "四级" : "六级"}</span>
                        <span className={`practice-badge${rec.status === "checked" ? " is-checked" : ""}`}>
                          {formatCardStatus(rec)}
                        </span>
                        {timeLabel && <span className="practice-card-time">{timeLabel}</span>}
                      </div>
                      <div className="practice-card-title" lang={rec.target_words?.length ? "en" : undefined}>
                        {formatCardTitle(rec)}
                      </div>
                    </div>
                    <span className="practice-card-chevron" aria-hidden="true">
                      {expanded ? <ChevronUp size={18} /> : <ChevronDown size={18} />}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="m3-icon-btn"
                    title="删除练习记录"
                    aria-label={`删除练习 ${formatCardTitle(rec)}`}
                    disabled={busyDelete}
                    onClick={e => {
                      e.stopPropagation();
                      setDeleting(rec);
                    }}
                  >
                    <Trash2 size={16} />
                  </button>
                </div>

                {expanded && (
                  <div className="practice-card-body">
                    {isLoadingThis ? (
                      <p className="listening-note" role="status">正在加载练习内容…</p>
                    ) : detailError && !detail ? (
                      <div className="exercise-error" role="alert">
                        {detailError}{" "}
                        <button type="button" className="m3-btn-outlined m3-btn-sm" onClick={() => setDetailRetry(n => n + 1)}>
                          重试
                        </button>
                      </div>
                    ) : detail ? (
                      <ExercisePanel
                        key={detail.id}
                        ex={detail}
                        username={props.username}
                        embedded
                        replace={handleReplaceExercise}
                        onCreatedNext={handleCreatedOrNext}
                        onSummaryUpdated={handleSummaryUpdated}
                        onOpenSetup={() => {
                          setCreateError("");
                          setShowSetup(true);
                          window.scrollTo({ top: 0, behavior: "smooth" });
                        }}
                      />
                    ) : null}
                  </div>
                )}
              </article>
            );
          })}
          {hasMore && (
            <div className="practice-load-more">
              <button type="button" className="m3-btn-outlined" disabled={loadingMore} onClick={() => void loadMore()}>
                {loadingMore ? "加载中…" : "加载更多"}
              </button>
            </div>
          )}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(deleting)}
        title="删除听力练习记录"
        message={`确定要删除「${deleting ? formatCardTitle(deleting) : ""}」吗？删除后不会影响生词本和公共素材。`}
        confirmLabel={busyDelete ? "删除中…" : "删除"}
        onCancel={() => { if (!busyDelete) setDeleting(null); }}
        onConfirm={() => void confirmDelete()}
      />
    </div>
  );
}
