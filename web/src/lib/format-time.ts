/**
 * The one place a time is turned into text for a person (D799).
 *
 * An instant is shown in the viewer's own time zone: the same commitment used to read
 * 02:00 in one panel (viewer's zone) and 10:00 in the next (the fact's original zone).
 * A calendar date (YYYY-MM-DD) keeps its calendar meaning and is never shifted.
 * There are two forms only: short ("11月29日", "11月29日 10:00") and long, with the year.
 * Short falls back to long when the year is not the current one, so no date is ambiguous.
 */
export type TimeForm = "short" | "long";
type Options = { form?: TimeForm; timeZone?: string; now?: Date; empty?: string };

const dayOnly = /^(\d{4})-(\d{2})-(\d{2})$/;
export const DEFAULT_TIME_ZONE = "Asia/Shanghai";

/** Viewer's real IANA zone when available; falls back to Asia/Shanghai on UTC containers (P0-7). */
export function viewerTimeZone(preferred?: string): string | undefined {
  if (preferred) return preferred;
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (zone && zone !== "UTC" && zone !== "Etc/UTC") return zone;
  } catch { /* fall through */ }
  return DEFAULT_TIME_ZONE;
}

function parts(date: Date, timeZone?: string) {
  let format: Intl.DateTimeFormat;
  const fields = { year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" } as const;
  // An unknown zone name falls back to the viewer's zone instead of failing the page.
  try { format = new Intl.DateTimeFormat("zh-CN", { ...fields, timeZone }); } catch { format = new Intl.DateTimeFormat("zh-CN", fields); }
  const found = Object.fromEntries(format.formatToParts(date).map(part => [part.type, part.value]));
  return { year: Number(found.year), month: Number(found.month), day: Number(found.day), hour: Number(found.hour), time: `${found.hour}:${found.minute}` };
}

export function localHour(date: Date, timeZone?: string): number {
  return parts(date, viewerTimeZone(timeZone)).hour;
}

export function weekdayText(date: Date, timeZone?: string): string {
  const resolved = viewerTimeZone(timeZone);
  try { return new Intl.DateTimeFormat("zh-CN", { weekday: "short", timeZone: resolved }).format(date); }
  catch { return new Intl.DateTimeFormat("zh-CN", { weekday: "short" }).format(date); }
}
function dayText(year: number, month: number, day: number, form: TimeForm, currentYear: number) {
  return form === "long" || year !== currentYear ? `${year}年${month}月${day}日` : `${month}月${day}日`;
}

/** A day: "11月29日" or "2026年11月29日". Accepts a calendar date or an instant. */
export function formatDay(value: string | number | Date | null | undefined, options: Options = {}): string {
  const { form = "short", timeZone, now = new Date(), empty = "未定" } = options;
  if (value === null || value === undefined || value === "") return empty;
  const currentYear = parts(now, timeZone).year;
  const calendar = typeof value === "string" ? dayOnly.exec(value) : null;
  if (calendar) return dayText(Number(calendar[1]), Number(calendar[2]), Number(calendar[3]), form, currentYear);
  const date = value instanceof Date ? value : new Date(value);
  if (!Number.isFinite(date.getTime())) return empty;
  const at = parts(date, timeZone);
  return dayText(at.year, at.month, at.day, form, currentYear);
}

/** A day and time: "11月29日 10:00" or "2026年11月29日 10:00". A calendar date shows as a day only. */
export function formatMoment(value: string | number | Date | null | undefined, options: Options = {}): string {
  const { form = "short", timeZone, now = new Date(), empty = "未定" } = options;
  if (value === null || value === undefined || value === "") return empty;
  if (typeof value === "string" && dayOnly.test(value)) return formatDay(value, options);
  const date = value instanceof Date ? value : new Date(value);
  if (!Number.isFinite(date.getTime())) return empty;
  const at = parts(date, timeZone);
  return `${dayText(at.year, at.month, at.day, form, parts(now, timeZone).year)} ${at.time}`;
}
