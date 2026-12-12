import { useEffect, useState } from "react";

/**
 * 我的工作三块看板的数字 (D794/D796): counted once on the server (GET v1/personal/boards),
 * the same read 小Pai's my_work.read returns. The page headline and the sidebar badge both
 * take their numbers from here, so they cannot disagree with each other or with 小Pai.
 */
export type BoardKey = "decide" | "do" | "wait";
export type BoardKind = "decide" | "receive" | "pai" | "task" | "verify" | "risk" | "external";
export type PersonalBoards = {
  version: "personal-boards/v1"; principal_id: string; as_of: string;
  counts: Record<BoardKey | "reminder" | "late", number>;
  kinds: Record<BoardKind, number>;
  truncated: string[]; unavailable_runs: number;
  /** Which rows sit on which board (P236); `key` is the page's own row id. Absent from an older server. */
  boards?: Record<BoardKey, BoardRow[]>;
  /** The 小Pai runs behind `kinds.pai`, as GET v1/personal/run-decisions returns them; absent from an older server. */
  run_decisions?: unknown;
  /** Already-computed source queues from the same snapshot, so MyWork avoids 10+ duplicate reads. */
  attention?: Record<string, unknown>;
  project_work?: Record<string, unknown>;
  waiting_runs?: unknown;
  work_portfolio?: unknown;
};
export type BoardRow = { key: string; kind: string; title?: string; project?: string | null; due: string | null; late: boolean | null; state: string | null };
export type BoardPlace = { board: BoardKey; due: string | null; late: boolean };
type Api = <T>(path: string) => Promise<T>;

/**
 * Where the server put each row (P236): one row per responsibility, so a task is not listed
 * twice and work I handed in waits on its recipient. `null` when the server
 * sent no usable list; the page then places rows by its own table. A queue the server cut short
 * leaves its kinds `unsure`: a row of such a kind that the list does not name keeps the page's
 * own placement instead of being hidden.
 */
export type BoardPlacement = { placed: Map<string, BoardPlace>; unsure: Set<string> };
const cutKinds: Record<string, string[]> = {
  decide: ["decide"], receive: ["receive"], verify: ["verify"], external: ["external"],
  tasks: ["task"],
  pai: ["pai"], projects: ["task", "risk"],
};
export function boardPlacement(page: Pick<PersonalBoards, "boards" | "truncated"> | null | undefined): BoardPlacement | null {
  const listed = page?.boards;
  if (!page || !record(listed)) return null;
  const placed = new Map<string, BoardPlace>();
  for (const board of ["decide", "do", "wait"] as const) {
    const rows = listed[board];
    if (!Array.isArray(rows)) return null;
    for (const row of rows) {
      if (!record(row) || typeof row.key !== "string") return null;
      placed.set(row.key, { board, due: typeof row.due === "string" ? row.due : null, late: row.late === true });
    }
  }
  const unsure = new Set<string>();
  for (const queue of page.truncated) for (const kind of cutKinds[queue] ?? Object.values(cutKinds).flat()) unsure.add(kind);
  return { placed, unsure };
}

export const personalBoardsPath = "v1/personal/boards";
const countKeys = ["decide", "do", "wait", "reminder", "late"] as const;
const kindKeys: BoardKind[] = ["decide", "receive", "pai", "task", "verify", "risk", "external"];
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const count = (value: unknown): value is number => Number.isInteger(value) && (value as number) >= 0;

/** A foreign, partial or malformed read never shows as a number. */
export function parsePersonalBoards(value: unknown, principalId: string): PersonalBoards {
  if (!record(value) || value.version !== "personal-boards/v1" || value.principal_id !== principalId || typeof value.as_of !== "string"
    || !record(value.counts) || !record(value.kinds) || !Array.isArray(value.truncated) || !count(value.unavailable_runs)) throw new Error("我的工作的数字未完整取得，不能显示。");
  const counts = value.counts, kinds = value.kinds;
  if (!countKeys.every(key => count(counts[key])) || !kindKeys.every(key => count(kinds[key]))
    || !value.truncated.every(item => typeof item === "string")) throw new Error("我的工作的数字未完整取得，不能显示。");
  return value as PersonalBoards;
}

/**
 * One read in flight and one recent value per person, shared by the shell and the page.
 * `key` names a deliberate re-read (the person pressed refresh, or saved something): callers
 * passing the same key share that one read, and a different key never gets an older value.
 */
const recent = new WeakMap<Api, Map<string, { at: number; epoch: number; key?: string; read: Promise<PersonalBoards> }>>();
const lastResolved = new WeakMap<Api, Map<string, { at: number; clearEpoch: number; page: PersonalBoards }>>();
const STALE_BOARDS_MAX_AGE_MS = 5 * 60_000;
let boardsEpoch = 0;
let boardsClearEpoch = 0;
const attachedWindows = new WeakSet<object>();
function ensureBoardsListeners() {
  if (typeof window === "undefined" || typeof window.addEventListener !== "function" || attachedWindows.has(window)) return;
  attachedWindows.add(window);
  window.addEventListener("pdos:read-cache-cleared", () => { boardsEpoch += 1; boardsClearEpoch += 1; });
  window.addEventListener("pdos:read-cache-stale", () => { boardsEpoch += 1; });
}
ensureBoardsListeners();
export const boardsMaxAgeMs = 60000;
export const boardsReadEvent = "pdos:personal-boards-read";
export function invalidatePersonalBoards(api?: Api) {
  ensureBoardsListeners();
  boardsEpoch += 1;
  boardsClearEpoch += 1;
  if (api) { recent.delete(api); lastResolved.delete(api); }
}
/** Last resolved boards snapshot for opt-in initial-mount SWR (wiped on full cache clear / 401 / 403 / manual refresh). */
export function peekStalePersonalBoards(api: Api, principalId: string, now = Date.now()): PersonalBoards | null {
  ensureBoardsListeners();
  const held = lastResolved.get(api)?.get(principalId);
  if (!held || held.clearEpoch !== boardsClearEpoch || held.page.principal_id !== principalId || now - held.at >= STALE_BOARDS_MAX_AGE_MS) return null;
  return held.page;
}
export function peekPersonalBoards(api: Api, principalId: string, options: { key?: string; now?: number } = {}): Promise<PersonalBoards> | null {
  ensureBoardsListeners();
  const now = options.now ?? Date.now();
  const held = recent.get(api)?.get(principalId);
  if (held && held.epoch === boardsEpoch && now - held.at < boardsMaxAgeMs && (options.key === undefined || options.key === held.key)) {
    return held.read;
  }
  return null;
}

export function readPersonalBoards(api: Api, principalId: string, options: { key?: string; now?: number } = {}): Promise<PersonalBoards> {
  ensureBoardsListeners();
  const now = options.now ?? Date.now();
  const epoch = boardsEpoch;
  const clearEpoch = boardsClearEpoch;
  let people = recent.get(api);
  if (!people) recent.set(api, people = new Map());
  const held = people.get(principalId);
  if (held && held.epoch === epoch && now - held.at < boardsMaxAgeMs && (options.key === undefined || options.key === held.key)) return held.read;
  const read = api<unknown>(personalBoardsPath).then(value => parsePersonalBoards(value, principalId));
  const entry = { at: now, epoch, key: options.key, read };
  people.set(principalId, entry);
  read.then(page => {
    if (
      clearEpoch !== boardsClearEpoch
      || entry.epoch !== boardsEpoch
      || recent.get(api) !== people
      || people.get(principalId) !== entry
      || page.principal_id !== principalId
    ) return;
    let resolved = lastResolved.get(api);
    if (!resolved) lastResolved.set(api, resolved = new Map());
    resolved.set(principalId, { at: Date.now(), clearEpoch, page });
  }, () => undefined);
  // A deliberate re-read may have changed the numbers; anything already on screen that shows
  // them (the sidebar badge) hears about it instead of waiting for its own next read.
  // Only the latest active entry in the current epoch may broadcast, so an older slow response
  // arriving out of order never overwrites a newer badge value.
  if (options.key !== undefined) read.then(page => {
    if (
      clearEpoch !== boardsClearEpoch
      || entry.epoch !== boardsEpoch
      || recent.get(api) !== people
      || people.get(principalId) !== entry
      || page.principal_id !== principalId
    ) return;
    if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent(boardsReadEvent, { detail: { principalId, page } }));
  }, () => undefined);
  // A failed read is not kept: the next caller asks again.
  read.catch(() => { if (people.get(principalId) === entry) people.delete(principalId); });
  return read;
}

/**
 * D902: only the sidebar badge's number, for pages that do not show the boards. The server
 * counts it with the same rows as the full read, without reading tasks, projects or 等别人
 * (the full read cost every page about a second of database work for this one number).
 * One read in flight and one recent value per person, dropped with the boards' own.
 */
export const personalReminderPath = "v1/personal/boards?only=reminder";
const reminders = new WeakMap<Api, Map<string, { at: number; epoch: number; read: Promise<number> }>>();
export function parsePersonalReminder(value: unknown, principalId: string): number {
  if (!record(value) || value.version !== "personal-boards/v1" || value.principal_id !== principalId
    || !record(value.counts) || !count(value.counts.reminder) || !Array.isArray(value.truncated)) throw new Error("待处理的数字未完整取得，不能显示。");
  return value.counts.reminder;
}
export function peekPersonalReminder(api: Api, principalId: string, now = Date.now()): Promise<number> | null {
  const held = reminders.get(api)?.get(principalId);
  return held && held.epoch === boardsEpoch && now - held.at < boardsMaxAgeMs ? held.read : null;
}
export function readPersonalReminder(api: Api, principalId: string, now = Date.now()): Promise<number> {
  const held = peekPersonalReminder(api, principalId, now);
  if (held) return held;
  let people = reminders.get(api);
  if (!people) reminders.set(api, people = new Map());
  const entry = { at: now, epoch: boardsEpoch, read: api<unknown>(personalReminderPath).then(value => parsePersonalReminder(value, principalId)) };
  people.set(principalId, entry);
  entry.read.catch(() => { if (people.get(principalId) === entry) people.delete(principalId); });
  return entry.read;
}

export type PersonalBoardsState = { status: "loading" | "ready" | "failed"; page: PersonalBoards | null; error: string };
/** The key a page read uses: none on first load (any recent value will do), then one per refresh. */
export const boardsReadKey = (reload: number, attempt = 0) => reload > 0 || attempt > 0 ? `${reload}:${attempt}` : undefined;
/** `reload` above zero is the person pressing refresh: that read is never served from an earlier value. */
export function usePersonalBoards(api: Api, principalId: string, reload: number): PersonalBoardsState {
  const key = `${principalId}:${reload}`;
  const [stored, setStored] = useState<{ key: string; api: Api; page: PersonalBoards | null; error: string } | null>(() => {
    if (reload !== 0) return null;
    const stale = peekStalePersonalBoards(api, principalId);
    return stale ? { key, api, page: stale, error: "" } : null;
  });
  useEffect(() => {
    let live = true;
    readPersonalBoards(api, principalId, { key: boardsReadKey(reload) }).then(
      page => { if (live) setStored({ key, api, page, error: "" }); },
      failure => { if (live) setStored({ key, api, page: null, error: failure instanceof Error ? failure.message : "我的工作的数字暂不可读。" }); },
    );
    return () => { live = false; };
  }, [api, principalId, reload, key]);
  const current = stored?.key === key && stored.api === api ? stored : null;
  return current ? { status: current.page ? "ready" : "failed", page: current.page, error: current.error } : { status: "loading", page: null, error: "" };
}
