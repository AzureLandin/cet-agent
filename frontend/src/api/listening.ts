import { request } from "./client";

export interface Term {
  word: string;
  meaning: string;
  lemma: string | null;
  tag: string | null;
}

export interface NotebookWord {
  id: number;
  word: string;
  dictionary_meaning: string | null;
  personal_meaning: string | null;
  meaning_source: string | null;
  is_public: boolean;
  lemma: string | null;
}

export const searchTerms = (q: string, signal: AbortSignal) =>
  request<{ items: Term[] }>(`/listening/terms?q=${encodeURIComponent(q)}`, { signal });
export const listWords = (signal: AbortSignal) => request<{ items: NotebookWord[] }>("/listening/words", { signal });
export const addWord = (word: string) => request<{ item: NotebookWord; created: boolean }>("/listening/words", {
  method: "POST", body: JSON.stringify({ word }),
});
export const editWord = (id: number, meaning: string) => request<{ item: NotebookWord }>(`/listening/words/${id}`, {
  method: "PATCH", body: JSON.stringify({ personal_meaning: meaning }),
});
export const removeWord = (id: number) => request<void>(`/listening/words/${id}`, { method: "DELETE" });
export const generateMeaning = (id: number) => request<{ item: NotebookWord }>(`/listening/words/${id}/ai-meaning`, { method: "POST" });

export type Mode = "cloze" | "examples";
export type Level = "CET4" | "CET6";
export type Answers = Record<string, string>;
export interface Exercise {
  id: number;
  mode: Mode;
  level: Level;
  segments: ({ type: "text"; text: string } | { type: "blank"; id: number })[];
  items: { id: number; transcript?: string }[];
  answers: Answers;
  results: Record<string, { correct: boolean; answer: string }> | null;
}
export interface Selection {
  mode: Mode; level: Level; selection: "auto" | "manual"; word_ids: number[]; use_personal: boolean;
}
export interface AudioReady {
  status: "ready";
  audio_url: string;
  mime_type: string;
  byte_size: number;
  cached: boolean;
  item_id?: number;
}
const exercises = "/listening/exercises";
const post = (body?: unknown): RequestInit =>
  body === undefined ? { method: "POST" } : { method: "POST", body: JSON.stringify(body) };
export const currentExercise = (signal: AbortSignal) => request<{ exercise: Exercise | null }>(`${exercises}/current`, { signal });
export const startExercise = (options: Selection) => request<{ exercise: Exercise }>(exercises, post(options));
export const nextExercise = (id: number) => request<{ exercise: Exercise }>(`${exercises}/${id}/next`, post());
export const resetExercise = (id: number) => request<{ exercise: Exercise }>(`${exercises}/${id}/reset`, post());
export const saveDraft = (id: number, answers: Answers) => request<{ exercise: Exercise }>(`${exercises}/${id}/draft`, {
  method: "PATCH", body: JSON.stringify({ answers }),
});
export const checkExercise = (id: number, answers: Answers) => request<{ exercise: Exercise }>(`${exercises}/${id}/check`, post({ answers }));
export const revealItem = (id: number, item: number) => request<{ id: number; transcript: string }>(`${exercises}/${id}/reveal/${item}`, post());
export const prepareExerciseAudio = (id: number) => request<AudioReady>(`${exercises}/${id}/audio`, post());
export const prepareItemAudio = (id: number, item: number) => request<AudioReady>(`${exercises}/${id}/items/${item}/audio`, post());
export const markPlayed = (id: number, itemId?: number) =>
  request<{ ok: boolean }>(`${exercises}/${id}/played`, post(itemId === undefined ? undefined : { item_id: itemId }));
