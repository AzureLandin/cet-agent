import { useEffect, useRef, useState } from "react";
import { BookmarkPlus, Check, Pencil, Search, Sparkles, Trash2, X } from "lucide-react";
import * as api from "../api/listening";
import type { NotebookWord, Term } from "../api/listening";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { ListeningPractice } from "./ListeningPractice";
import "../styles/listening.css";

const message = (err: unknown) => err instanceof Error ? err.message : "请求失败，请重试";
const normalize = (s: string) => s.trim().replace(/\s+/g, " ").toLowerCase();
const gloss = (s?: string | null) => s?.replace(/\\n/g, "\n").trim();

function WordSearch({ onAdd, disabled }: { onAdd: (word: string) => Promise<boolean>; disabled: boolean }) {
  const [input, setInput] = useState("");
  const [retry, setRetry] = useState(0);
  const [result, setResult] = useState<{ q: string; items: Term[]; error?: string } | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const query = normalize(input);
  const current = result?.q === query ? result : null;
  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const { items } = await api.searchTerms(query, controller.signal);
        if (!controller.signal.aborted) setResult({ q: query, items });
      } catch (err) {
        if (!controller.signal.aborted) setResult({ q: query, items: [], error: message(err) });
      }
    }, 180);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [query, retry]);

  const save = async (word: string) => {
    if (disabled || !word.trim()) return;
    if (await onAdd(word.trim())) { setInput(""); setResult(null); }
    field.current?.focus();
  };
  const exact = current?.items.find(t => normalize(t.word) === query);
  return <section aria-label="搜索词库">
    <form className="listening-search" onSubmit={e => { e.preventDefault(); if (!current?.error) void save(input); }}>
      <label htmlFor="listen-query"><Search size={17} /> 搜索词库</label>
      <div className="listening-actions">
        <input ref={field} id="listen-query" className="m3-input" placeholder="单词或短语" autoComplete="off"
          value={input} readOnly={disabled} onChange={e => setInput(e.target.value)} />
        <button type="submit" className="m3-btn-filled" disabled={disabled || !query || !!current?.error}>
          <BookmarkPlus size={16} /> 收藏输入词
        </button>
      </div>
    </form>
    {query && (!current ? <p role="status">正在检索…</p> : current.error ? <div role="alert">
      <p>{current.error}</p><button className="m3-btn-outlined m3-btn-sm" onClick={() => { setResult(null); setRetry(n => n + 1); }}>重新检索</button>
    </div> : <>
      {!exact && <p className="listening-note">未精确匹配；可按当前拼写收藏为个人词条。</p>}
      <ul className="listening-list">{current.items.map(t => <li key={t.word}>
        <div><strong lang="en">{t.word}</strong>{t.lemma && t.lemma !== t.word && <small>原形：{t.lemma}</small>}
          <p>{gloss(t.meaning) || "暂无词典释义"}</p></div>
        <button className="m3-icon-btn" title={`收藏 ${t.word}`} aria-label={`收藏 ${t.word}`} disabled={disabled} onClick={() => void save(t.word)}><BookmarkPlus size={18} /></button>
      </li>)}</ul>
    </>)}
  </section>;
}

export function ListeningView({ onToast, username, defaultLevel }: { username: string; defaultLevel: api.Level; onToast: (text: string, type: "error" | "info" | "success") => void }) {
  const [practice, setPractice] = useState(() => location.hash === "#listening-practice");
  function switchTab(value: boolean) {
    history.replaceState(null, "", location.pathname + location.search + (value ? "#listening-practice" : ""));
    setPractice(value);
  }
  const [words, setWords] = useState<NotebookWord[]>([]);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [removing, setRemoving] = useState<NotebookWord | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setLoadError("");
    api.listWords(controller.signal).then(({ items }) => { if (!controller.signal.aborted) setWords(items); })
      .catch(err => { if (!controller.signal.aborted) setLoadError(message(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [retry]);

  const mutate = async (operation: () => Promise<void>) => {
    if (lock.current) return false;
    lock.current = true; setBusy(true);
    try { await operation(); return true; }
    catch (err) { onToast(message(err), "error"); return false; }
    finally { lock.current = false; setBusy(false); }
  };
  const replaceWord = (item: NotebookWord) => setWords(ws => ws.map(w => w.id === item.id ? item : w));
  return <div className="home-container listening-page">
    <h1>听力生词本</h1>
    <div className="listening-actions" aria-label="生词本视图">{[false, true].map(value => <button key={String(value)}
      className={practice === value ? "m3-btn-filled" : "m3-btn-outlined"} aria-pressed={practice === value} onClick={() => switchTab(value)}>
      {value ? "听力练习" : "我的收藏"}</button>)}</div>
    {practice ? <ListeningPractice words={words} username={username} defaultLevel={defaultLevel} loadingWords={loading}
      wordsError={loadError} retryWords={() => setRetry(n => n + 1)} openNotebook={() => switchTab(false)} /> : <>
    <WordSearch disabled={busy || loading || !!loadError} onAdd={word => mutate(async () => {
      const { item, created } = await api.addWord(word);
      setWords(ws => ws.some(w => w.id === item.id) ? ws : [item, ...ws]);
      onToast(created ? `已收藏 ${item.word}` : `${item.word} 已在生词本中`, created ? "success" : "info");
    })} />
    <section aria-label="我的生词"><h2>我的生词 {!loading && !loadError && <small>{words.length}</small>}</h2>
      {loading ? <p role="status">正在读取生词本…</p> : loadError ? <div role="alert"><p>{loadError}</p>
        <button className="m3-btn-outlined m3-btn-sm" onClick={() => setRetry(n => n + 1)}>重新加载</button></div> :
      !words.length ? <p className="listening-note">还没有收藏的生词。</p> : <ul className="listening-list">
        {words.map(w => <li key={w.id}><div className="listening-entry">
          <strong lang="en">{w.word}</strong><small>{w.is_public ? "词库词条" : "个人词条"}{w.lemma && w.lemma !== w.word ? ` · 原形：${w.lemma}` : ""}</small>
          <p>{w.personal_meaning && <b>{w.meaning_source === "ai" ? "AI 参考：" : "个人释义："}</b>}{gloss(w.personal_meaning) || gloss(w.dictionary_meaning) || "待补充释义"}</p>
          {editing === w.id && <form onSubmit={e => { e.preventDefault(); void mutate(async () => {
            replaceWord((await api.editWord(w.id, draft.trim())).item); setEditing(null);
          }); }}>
            <textarea autoFocus className="m3-input" aria-label={`${w.word} 的个人释义`} value={draft} onChange={e => setDraft(e.target.value)} />
            <div className="listening-actions"><button disabled={busy} className="m3-btn-filled m3-btn-sm"><Check size={15} />保存</button>
              <button type="button" disabled={busy} className="m3-btn-outlined m3-btn-sm" onClick={() => setEditing(null)}><X size={15} />取消</button></div>
          </form>}
          {!w.is_public && !w.personal_meaning && editing !== w.id && <button disabled={busy} className="m3-btn-outlined m3-btn-sm" onClick={() => void mutate(async () => {
            replaceWord((await api.generateMeaning(w.id)).item);
          })}><Sparkles size={15} />生成参考释义</button>}
        </div><div className="listening-actions">
          <button disabled={busy} className="m3-icon-btn" title="编辑个人释义" aria-label={`编辑 ${w.word} 的释义`} onClick={() => { setEditing(w.id); setDraft(w.personal_meaning || ""); }}><Pencil size={16} /></button>
          <button disabled={busy} className="m3-icon-btn" title="移除生词" aria-label={`移除 ${w.word}`} onClick={() => setRemoving(w)}><Trash2 size={16} /></button>
        </div></li>)}
      </ul>}
    </section>
    </>}
    <ConfirmDialog open={!!removing} title="移除生词" message={`从生词本移除 ${removing?.word ?? ""}？`} confirmLabel="移除"
      onCancel={() => setRemoving(null)} onConfirm={() => { if (!removing) return; const { id } = removing; setRemoving(null);
        void mutate(async () => { await api.removeWord(id); setWords(ws => ws.filter(w => w.id !== id)); }); }} />
  </div>;
}
