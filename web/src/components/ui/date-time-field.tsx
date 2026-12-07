"use client";

import { useState } from "react";
import { ENTRY_TIME_ZONES, viewerTimeZone, zonedInstant, zonedLocal } from "@/lib/format-time";

/**
 * D849: the one way a person enters a moment — a local date-time control and a zone picked by
 * name, never a hand-typed ISO string or IANA zone. `value` and `onChange` carry the stored
 * instant with its offset ("2026-12-08T18:00:00+08:00"), or null when the field is cleared.
 */
export function DateTimeField({ label, value, onChange, zone: initialZone, optional = false, emptyText = "不设", disabled, hint }: {
  label: string;
  value: string | null;
  onChange: (instant: string | null, zone: string) => void;
  zone?: string;
  optional?: boolean;
  emptyText?: string;
  disabled?: boolean;
  hint?: string;
}) {
  const [zone, setZone] = useState(() => viewerTimeZone(initialZone) ?? "Asia/Shanghai");
  const [local, setLocal] = useState(() => zonedLocal(value, zone));
  const zones = ENTRY_TIME_ZONES.some(entry => entry.zone === zone) ? ENTRY_TIME_ZONES : [{ zone, label: zone.split("/").pop()?.replace(/_/g, " ") ?? zone }, ...ENTRY_TIME_ZONES];
  function emit(nextLocal: string, nextZone: string) {
    setLocal(nextLocal); setZone(nextZone);
    onChange(nextLocal ? zonedInstant(nextLocal, nextZone) : null, nextZone);
  }
  return <fieldset className="min-w-0 space-y-1" disabled={disabled}>
    <legend className="text-sm">{label}{optional && <span className="subtle">（选填，留空为{emptyText}）</span>}</legend>
    <div className="flex flex-wrap gap-2">
      <input type="datetime-local" aria-label={`${label}：日期和时间`} value={local} onChange={event => emit(event.target.value, zone)}/>
      <select aria-label={`${label}：时区`} value={zone} onChange={event => emit(local, event.target.value)}>
        {zones.map(entry => <option key={entry.zone} value={entry.zone}>{entry.label}</option>)}
      </select>
    </div>
    {hint && <p className="subtle">{hint}</p>}
  </fieldset>;
}
