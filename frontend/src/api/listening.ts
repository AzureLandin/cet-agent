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
  items: { id: number; has_translation?: boolean; transcript?: string; translation?: string }[];
  answers: Answers;
  results: Record<string, { correct: boolean; answer: string }> | null;
  has_translation?: boolean;
  translation?: string;
}
export interface ExerciseSummary {
  id: number;
  mode: Mode;
  level: Level;
  status: "in_progress" | "checked" | "examples";
  word_count: number;
  target_words: string[] | null;
  blank_count: number;
  filled_count: number;
  correct_count: number | null;
  item_count: number;
  revealed_count: number;
  has_translation: boolean;
  is_current: boolean;
  created_at: string | null;
  updated_at: string | null;
}
export interface ExerciseListResponse {
  items: ExerciseSummary[];
  total: number;
  has_more: boolean;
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
export const listExercises = (
  params: { mode?: "all" | Mode; limit?: number; offset?: number } = {},
  signal?: AbortSignal,
) => {
  const qs = new URLSearchParams();
  if (params.mode && params.mode !== "all") qs.set("mode", params.mode);
  if (params.limit !== undefined) qs.set("limit", String(params.limit));
  if (params.offset !== undefined) qs.set("offset", String(params.offset));
  const query = qs.toString();
  return request<ExerciseListResponse>(`${exercises}${query ? `?${query}` : ""}`, { signal });
};
export const getExercise = (id: number, signal?: AbortSignal) =>
  request<{ exercise: Exercise; summary: ExerciseSummary }>(`${exercises}/${id}`, { signal });
export const deleteExercise = (id: number) => request<void>(`${exercises}/${id}`, { method: "DELETE" });
export const currentExercise = (signal: AbortSignal) => request<{ exercise: Exercise | null }>(`${exercises}/current`, { signal });
export const startExercise = (options: Selection) =>
  request<{ exercise: Exercise; summary?: ExerciseSummary }>(exercises, post(options));
export const nextExercise = (id: number) =>
  request<{ exercise: Exercise; summary?: ExerciseSummary }>(`${exercises}/${id}/next`, post());
export const resetExercise = (id: number) =>
  request<{ exercise: Exercise; summary?: ExerciseSummary }>(`${exercises}/${id}/reset`, post());
export const saveDraft = (id: number, answers: Answers) =>
  request<{ exercise: Exercise; summary?: ExerciseSummary }>(`${exercises}/${id}/draft`, {
    method: "PATCH", body: JSON.stringify({ answers }),
  });
export const checkExercise = (id: number, answers: Answers) =>
  request<{ exercise: Exercise; summary?: ExerciseSummary }>(`${exercises}/${id}/check`, post({ answers }));
export const revealItem = (id: number, item: number) => request<{ id: number; transcript: string }>(`${exercises}/${id}/reveal/${item}`, post());
export const revealExerciseTranslation = (id: number) => request<{ translation: string }>(`${exercises}/${id}/translation`, post());
export const revealItemTranslation = (id: number, item: number) => request<{ id: number; translation: string }>(`${exercises}/${id}/reveal/${item}/translation`, post());
export const prepareExerciseAudio = (id: number) => request<AudioReady>(`${exercises}/${id}/audio`, post());
export const prepareItemAudio = (id: number, item: number) => request<AudioReady>(`${exercises}/${id}/items/${item}/audio`, post());
export const markPlayed = (id: number, itemId?: number) =>
  request<{ ok: boolean }>(`${exercises}/${id}/played`, post(itemId === undefined ? undefined : { item_id: itemId }));
