import { useCallback, useEffect, useRef, useState } from "react";
import { Check, Eye, ListChecks, Loader2, RefreshCw, RotateCcw, Shuffle, Volume2, Wand2 } from "lucide-react";
import * as api from "../api/listening";
import type { Answers, AudioReady, Exercise, Level, Mode, NotebookWord, Selection } from "../api/listening";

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
  return <form onSubmit={e => { e.preventDefault(); if (!busy && valid) onStart({ mode, level,
    selection: pick ? "manual" : "auto", word_ids: pick ? selected : [], use_personal: personal }); }}>
    <fieldset className="exercise-settings" disabled={busy}>
      <legend>新练习</legend>
      {words.length === 1 && (
        <p className="exercise-hint">当前生词本仅有 1 个词，已自动切换为「单词多语境精听」；再收藏 1 个生词即可使用「段落填空」。</p>
      )}
      <div className="exercise-options">
        <label>练习类型 <select value={mode} onChange={e => {
          const nextMode = e.target.value as Mode;
          setMode(nextMode);
          setSelected(words.length === 1 && nextMode === "examples" ? [words[0].id] : []);
        }}>
          <option value="cloze" disabled={words.length < 2}>段落填空</option><option value="examples">多语境例句</option></select></label>
        <label>难度 <select value={level} onChange={e => setLevel(e.target.value as Level)}><option value="CET4">四级</option><option value="CET6">六级</option></select></label>
        {mode === "cloze" && <label>选词 <select value={manual ? "manual" : "auto"} onChange={e => {
          const isManual = e.target.value === "manual";
          setManual(isManual);
          if (!isManual) setSelected([]);
        }}>
          <option value="auto">自动选 {Math.min(words.length, 5)} 个</option><option value="manual">手动选 2–6 个</option></select></label>}
      </div>
      {pick && <fieldset className="exercise-words"><legend>{mode === "examples" ? "选一个词" : `已选 ${selected.length} / 6`}</legend>
        {words.map(w => <label key={w.id}><input type={mode === "examples" ? "radio" : "checkbox"} name="exercise-word" checked={selected.includes(w.id)}
          disabled={mode === "cloze" && selected.length >= 6 && !selected.includes(w.id)} onChange={() => setSelected(ids => mode === "examples" ? [w.id]
            : ids.includes(w.id) ? ids.filter(id => id !== w.id) : [...ids, w.id])} /> <span lang="en">{w.word}</span></label>)}
      </fieldset>}
      <label className="exercise-personal-toggle"><input type="checkbox" checked={personal} onChange={e => setPersonal(e.target.checked)} /> 优先按我的释义练</label>
      <div className="exercise-submit-row"><button disabled={!valid} className="m3-btn-filled"><Wand2 size={16} />{busy ? "生成中…" : "生成练习"}</button></div>
    </fieldset>
  </form>;
}

// Serialize writes per exercise, including across tab switches within the app.
const pendingWrites = new Map<string, Promise<void>>();
function persist(key: string, exerciseId: number, answers: Answers) {
  const payload = JSON.stringify(answers);
  const next = (pendingWrites.get(key) || Promise.resolve()).catch(() => {}).then(async () => {
    if (sessionStorage.getItem(key) !== payload) return;
    await api.saveDraft(exerciseId, answers);
    if (sessionStorage.getItem(key) === payload) sessionStorage.removeItem(key);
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

function ExercisePanel({ ex, username, replace, selectNew }: { ex: Exercise; username: string;
  replace: (e: Exercise) => void; selectNew: () => void }) {
  const storageKey = `cet:listening:draft:${username}:${ex.id}`;
  const [answers, setAnswers] = useState<Answers>(() => {
    try { return (!ex.results && JSON.parse(sessionStorage.getItem(storageKey) || "null")) || ex.answers; }
    catch { return ex.answers; }
  });
  const [error, setError] = useState("");
  const [working, setWorking] = useState("");
  const [saveLabel, setSaveLabel] = useState("");
  const lock = useRef(false);
  const activeAudio = useRef<HTMLAudioElement | null>(null);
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
      persist(storageKey, ex.id, answers).then(() => { if (active) setSaveLabel("已保存"); })
        .catch(err => { if (active) setSaveLabel(`草稿暂存在本页：${msg(err)}`); });
    }, 350);
    return () => { active = false; clearTimeout(timer); };
  }, [answers, ex.id, ex.results, storageKey]);
  async function act(action: string, task: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true; setWorking(action); setError("");
    try {
      if (ex.mode === "cloze" && !ex.results) await persist(storageKey, ex.id, answers);
      await task();
    } catch (err) { setError(msg(err)); }
    finally { lock.current = false; setWorking(""); }
  }
  const score = ex.results && Object.values(ex.results).filter(r => r.correct).length;
  return <section className="exercise-panel" aria-label="当前练习">
    <header><h2>{ex.mode === "cloze" ? "段落填空" : "多语境例句"}</h2><small>{ex.level === "CET4" ? "四级" : "六级"} · 听力练习</small></header>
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
          {!item.transcript && <button disabled={!!working} className="m3-btn-outlined m3-btn-sm"
            onClick={() => void act("reveal", async () => { const result = await api.revealItem(ex.id, item.id);
              replace({ ...ex, items: ex.items.map(it => it.id === item.id ? { ...it, transcript: result.transcript } : it) }); })}><Eye size={16} />查看原文</button>}
        </div>
      </div>
      {item.transcript && <p lang="en">{item.transcript}</p>}
    </li>)}</ol>}
    {error && <p className="exercise-error" role="alert">{error}</p>}
    <div className="exercise-options exercise-actions-bar">
      {ex.mode === "cloze" && (ex.results ? <button disabled={!!working} className="m3-btn-filled" onClick={() => void act("reset", async () => {
        const { exercise } = await api.resetExercise(ex.id); sessionStorage.removeItem(storageKey); setSaveLabel(""); setAnswers(exercise.answers); replace(exercise);
      })}><RotateCcw size={16} />重做</button> : <button disabled={!!working} className="m3-btn-filled" onClick={() => void act("check", async () => {
        replace((await api.checkExercise(ex.id, answers)).exercise); sessionStorage.removeItem(storageKey);
      })}><Check size={16} />核对答案</button>)}
      <button className="m3-btn-outlined" disabled={!!working} onClick={() => void act("next", async () => replace((await api.nextExercise(ex.id)).exercise))}>
        <Shuffle size={16} />{working === "next" ? "换题中…" : "同词换一组"}</button>
      <button className="m3-btn-outlined" disabled={!!working} onClick={() => void act("select", async () => selectNew())}><ListChecks size={16} />重新选词</button>
    </div>
  </section>;
}

export function ListeningPractice(props: Props) {
  const [ex, setEx] = useState<Exercise | null>(null);
  const [setup, setSetup] = useState(false);
  const [retry, setRetry] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [creating, setCreating] = useState(false);
  const lock = useRef(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController(); setLoadError(""); setLoading(true);
    api.currentExercise(controller.signal).then(r => { if (!controller.signal.aborted) setEx(r.exercise); })
      .catch(err => { if (!controller.signal.aborted) setLoadError(msg(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [retry]);
  async function start(options: Selection) {
    if (lock.current) return;
    lock.current = true; setCreating(true); setError("");
    try { setEx((await api.startExercise(options)).exercise); setSetup(false); }
    catch (err) { setError(msg(err)); }
    finally { setCreating(false); lock.current = false; }
  }
  if (loading) return <p className="listening-note" role="status">正在恢复练习…</p>;
  if (loadError) return <div className="exercise-error" role="alert">{loadError} <button className="m3-btn-outlined m3-btn-sm" onClick={() => setRetry(n => n + 1)}>重试</button></div>;
  if (ex && !setup) return <ExercisePanel key={ex.id} ex={ex} username={props.username} replace={setEx} selectNew={() => { setError(""); setSetup(true); }} />;
  return <section className="exercise-setup-wrap">
    {ex && <button disabled={creating} className="m3-btn-outlined exercise-back-btn" onClick={() => setSetup(false)}><RefreshCw size={16} />返回当前练习</button>}
    {props.loadingWords ? <p className="listening-note" role="status">正在读取词表…</p> : props.wordsError ? <p className="exercise-error" role="alert">{props.wordsError} <button className="m3-btn-outlined m3-btn-sm" onClick={props.retryWords}>重试</button></p>
      : !props.words.length ? <p className="listening-note">尚无可练习的词。 <button className="m3-btn-outlined m3-btn-sm" onClick={props.openNotebook}>去收藏</button></p>
      : <Setup words={props.words} defaultLevel={props.defaultLevel} busy={creating} onStart={options => void start(options)} />}
    {error && <p className="exercise-error" role="alert">{error}</p>}
  </section>;
}
