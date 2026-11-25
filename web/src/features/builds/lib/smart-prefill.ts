// D688 (P149): deterministic smart prefill for Build forms from saved sources or pasted messages.
// Never auto-submits or fabricates missing timestamps/quantities; fills the existing form for human review.
import { exactHandoffRef, handoffCapability, handoffPairKey, handoffRefKey, type CoveragePair, type EventDraft, type HandoffRequest, type HandoffSample, type HandoffWorkDraft, type ReadinessCapabilities } from "@/lib/build-handoff-view";
import { resultsLines, resultsPairKey, resultsReference, resultsRefKey, type ObservationSelection, type ResultsPair, type ResultsReport, type ResultsWork } from "@/lib/build-results-view";
import type { DefinitionReference, DefinitionSource } from "@/lib/product-view";
import { blankPromise, localZone, type CommitmentView, type PromiseDraft } from "@/lib/supply-commitments";

export type SmartMaterial = { id: string; name: string; unit?: string | null };

export type SupplyPrefillResult = {
  draft: PromiseDraft;
  matchedMaterialName: string | null;
  matchedCommitmentId: string | null;
  notes: string[];
};

const UNIT_ALIASES: Record<string, string> = {
  ea: "ea", pcs: "pcs", pc: "pcs", set: "set", sets: "set",
  kg: "kg", g: "g", mg: "mg", m: "m", cm: "cm", mm: "mm", l: "L", ml: "mL",
  "台": "台", "套": "套", "件": "件", "个": "个", "只": "只", "片": "片", "批": "批", "卷": "卷", "米": "m", "千克": "kg", "克": "g",
};

function significantTokens(label: string): string[] {
  const clean = label.trim();
  if (!clean) return [];
  const parts = clean.split(/[\s·/()（）,，:：_-]+/).map(item => item.trim()).filter(item => item.length >= 2);
  return [...new Set([clean, ...parts])].sort((a, b) => b.length - a.length);
}

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

/** Formats an IANA zone offset like "+08:00" or "-07:00" for a UTC instant. */
export function zoneOffsetAt(zone: string, probe = new Date()): string {
  if (zone === "UTC" || zone === "Etc/UTC") return "Z";
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: zone, timeZoneName: "longOffset", year: "numeric",
    }).formatToParts(probe);
    const raw = parts.find(part => part.type === "timeZoneName")?.value ?? "";
    const match = /^GMT([+-]\d{2}:\d{2})$/.exec(raw);
    if (match) return match[1];
    if (raw === "GMT" || raw === "UTC") return "Z";
  } catch { /* Fall back below. */ }
  return "+08:00";
}

export function detectIanaZone(text: string, fallback = localZone()): string {
  const match = /\b(UTC|Etc\/UTC|[A-Z][A-Za-z_]+\/[A-Za-z_]+(?:\/[A-Za-z_]+)?)\b/.exec(text);
  if (match) {
    try {
      new Intl.DateTimeFormat("zh-CN", { timeZone: match[1] });
      return match[1] === "Etc/UTC" ? "UTC" : match[1];
    } catch { /* Ignore invalid token like PDF/A. */ }
  }
  return fallback;
}

/** Extracts an already-occurred ISO-8601 timestamp + IANA zone from a line, or null if absent. */
export function extractIsoWithZone(text: string, fallbackZone = localZone()): { occurredAt: string; timezone: string; inferredZone: boolean } | null {
  const explicitZone = /\b(UTC|Etc\/UTC|[A-Z][A-Za-z_]+\/[A-Za-z_]+(?:\/[A-Za-z_]+)?)\b/.exec(text)?.[1];
  let validExplicitZone: string | null = null;
  if (explicitZone) {
    try {
      new Intl.DateTimeFormat("zh-CN", { timeZone: explicitZone });
      validExplicitZone = explicitZone === "Etc/UTC" ? "UTC" : explicitZone;
    } catch { validExplicitZone = null; }
  }
  const isoWithOffset = /(\d{4})-(\d{2})-(\d{2})[T\s](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(Z|[+-]\d{2}:\d{2})/.exec(text);
  if (isoWithOffset) {
    const [, y, m, d, hh, mm, ss, frac, offset] = isoWithOffset;
    const sec = ss ?? "00";
    const tail = frac ? `.${frac}` : "";
    const timezone = validExplicitZone ?? (offset === "Z" ? "UTC" : offset === "+08:00" ? "Asia/Shanghai" : fallbackZone);
    return { occurredAt: `${y}-${m}-${d}T${hh}:${mm}:${sec}${tail}${offset}`, timezone, inferredZone: !validExplicitZone };
  }
  const localDateTime = /(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?[T\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?/.exec(text);
  if (localDateTime) {
    const [, y, m, d, hh, mm, ss] = localDateTime;
    const timezone = validExplicitZone ?? fallbackZone;
    const probe = new Date(`${y}-${pad2(Number(m))}-${pad2(Number(d))}T${pad2(Number(hh))}:${mm}:${ss ?? "00"}Z`);
    const offset = zoneOffsetAt(timezone, Number.isNaN(probe.getTime()) ? new Date() : probe);
    return {
      occurredAt: `${y}-${pad2(Number(m))}-${pad2(Number(d))}T${pad2(Number(hh))}:${mm}:${ss ?? "00"}${offset}`,
      timezone,
      inferredZone: !validExplicitZone,
    };
  }
  return null;
}

function parseLocalDateTimeForInput(text: string, referenceNow = new Date()): { value: string; note?: string } {
  const full = /(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?(?:[T\s]*(\d{1,2})[:：点时](\d{1,2})?)?/.exec(text);
  if (full) {
    const [, y, m, d, hh, mm] = full;
    const month = Number(m), day = Number(d), hour = hh !== undefined ? Number(hh) : 9, minute = mm !== undefined ? Number(mm) : 0;
    if (month >= 1 && month <= 12 && day >= 1 && day <= 31 && hour >= 0 && hour <= 23 && minute >= 0 && minute <= 59) {
      return {
        value: `${y}-${pad2(month)}-${pad2(day)}T${pad2(hour)}:${pad2(minute)}`,
        ...(hh === undefined ? { note: "原文仅含日期，承诺时刻暂填 09:00，请核对。" } : {}),
      };
    }
  }
  const monthDay = /(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号](?:\s*(\d{1,2})\s*(?:[:：点时]\s*(\d{1,2})?)?)?/.exec(text);
  if (monthDay) {
    const [, m, d, hh, mm] = monthDay;
    const year = referenceNow.getFullYear(), month = Number(m), day = Number(d);
    const hour = hh !== undefined ? Number(hh) : 9, minute = mm !== undefined ? Number(mm) : 0;
    if (month >= 1 && month <= 12 && day >= 1 && day <= 31 && hour >= 0 && hour <= 23 && minute >= 0 && minute <= 59) {
      return {
        value: `${year}-${pad2(month)}-${pad2(day)}T${pad2(hour)}:${pad2(minute)}`,
        note: `原文未写年份${hh === undefined ? "与具体时刻" : ""}，已按 ${year} 年${hh === undefined ? " 09:00" : ""}预填，请核对。`,
      };
    }
  }
  return { value: "" };
}

export function prefillSupplyCommitment(
  rawText: string,
  materials: SmartMaterial[],
  commitments: CommitmentView[] = [],
  options: { sourceLabel?: string; currentDraft?: PromiseDraft; referenceNow?: Date } = {},
): SupplyPrefillResult {
  const cleaned = rawText.trim();
  if (!cleaned) throw new Error("请先选择原件或贴入供方消息。");
  const base = options.currentDraft ?? blankPromise();
  const notes: string[] = [];

  // 1. Match material by longest exact name / token match.
  let materialId = base.materialId;
  let matchedMaterialName: string | null = null;
  const lowered = cleaned.toLowerCase();
  const materialScores = materials.map(material => {
    const tokens = significantTokens(material.name);
    let score = 0;
    if (lowered.includes(material.name.toLowerCase())) score += 10 + material.name.length;
    for (const token of tokens) {
      if (lowered.includes(token.toLowerCase())) score = Math.max(score, token.length + 2);
    }
    return { material, score };
  }).filter(entry => entry.score > 0).sort((a, b) => b.score - a.score);
  if (materialScores.length > 0) {
    materialId = materialScores[0].material.id;
    matchedMaterialName = materialScores[0].material.name;
    if (materialScores.length > 1 && materialScores[1].score === materialScores[0].score) {
      notes.push("原文同时命中多个相近物料名称，请确认所选固定需求物料。");
    }
  } else if (!materialId) {
    notes.push("未从原文识别出明确物料名，请手动选择固定需求物料。");
  }

  // 2. Match supplier reference.
  let supplierRef = base.supplierRef;
  const existingSupplier = commitments.find(row => row.body.supplier_ref && cleaned.includes(row.body.supplier_ref))?.body.supplier_ref;
  const labeledSupplier = /(?:供方|供应商|厂家|厂商|Supplier|Vendor)\s*[:：]\s*([^\s,，。；;|\n]{2,60})/i.exec(cleaned)?.[1];
  const codeSupplier = /\b([A-Z]{2,}[A-Z0-9_]*-\d+[A-Z0-9_-]*)\b/.exec(cleaned)?.[1];
  const companySupplier = /([\u4e00-\u9fa5A-Za-z0-9]{2,20}(?:电子|五金|塑胶|模具|科技|精密|材料|实业|机电|光电|半导体|传感器))/.exec(cleaned)?.[1];
  const prefixSpeaker = /^【?([\u4e00-\u9fa5A-Za-z0-9_-]{2,24})】?\s*[:：]/.exec(cleaned)?.[1];
  supplierRef = existingSupplier ?? labeledSupplier ?? codeSupplier ?? companySupplier ?? prefixSpeaker ?? supplierRef;
  if (!supplierRef) notes.push("未识别出外部供方标识，请按来源原样补填。");

  // 3. Match quantity & unit (never inventing numbers or confusing dates with quantities).
  let quantity = "", unit = "";
  const qtyRegex = /(?<!\d[-/年])(\d+(?:\.\d{1,4})?)\s*(ea|pcs|pc|sets?|kg|g|mg|m|cm|mm|l|ml|台|套|件|个|只|片|批|卷|米|千克|克)(?![A-Za-z])/gi;
  const qtyMatch = qtyRegex.exec(cleaned);
  if (qtyMatch) {
    quantity = qtyMatch[1];
    const rawUnit = qtyMatch[2];
    unit = UNIT_ALIASES[rawUnit.toLowerCase()] ?? UNIT_ALIASES[rawUnit] ?? rawUnit;
  } else {
    notes.push("原文未写明确数量与单位，已保持留空（不以 0 代替未知）。");
  }

  // 4. Match promised date/time.
  const dateParsed = parseLocalDateTimeForInput(cleaned, options.referenceNow);
  if (dateParsed.note) notes.push(dateParsed.note);
  if (!dateParsed.value) notes.push("原文未给出明确交货日期，承诺到货时间保持留空。");

  // 5. Check if an open commitment already exists for (materialId, supplierRef).
  const openMatch = commitments.find(item =>
    item.state === "open"
    && (materialId ? item.material_id === materialId : false)
    && (!supplierRef || item.body.supplier_ref === supplierRef),
  );

  const basis = options.sourceLabel ? `依据${options.sourceLabel}预填，本人已核对` : "依据贴入的供方消息原文预填，本人已核对";
  return {
    draft: {
      materialId,
      supplierRef,
      quantity,
      unit,
      promisedLocal: dateParsed.value,
      text: cleaned.slice(0, 4000),
      statement: basis,
    },
    matchedMaterialName,
    matchedCommitmentId: openMatch?.commitment_id ?? null,
    notes,
  };
}

export type ResultsSelectionPrefill = {
  selections: ObservationSelection[];
  matchedCount: number;
  totalPairs: number;
  unmatchedLabels: string[];
  notes: string[];
};

export function prefillResultsSelections(
  report: ResultsReport,
  pairs: ResultsPair[],
  names: Map<string, string>,
): ResultsSelectionPrefill {
  if (!pairs.length) throw new Error("当前运行尚无固定样件/测试项范围。");
  if (!report.lines.length) throw new Error("所选原报告没有可定位行。");

  const uniqueSamples = new Set(pairs.map(pair => pair.sample_id)).size;
  const uniqueItems = new Set(pairs.map(pair => pair.item_id)).size;

  type CandidateScore = { line: number; pair: ResultsPair; score: number };
  const candidates: CandidateScore[] = [];

  for (const row of report.lines) {
    const text = row.fragment.trim();
    if (!text) continue;
    const lower = text.toLowerCase();
    const hasDigits = /\d/.test(text);

    for (const pair of pairs) {
      const sampleLabel = (names.get(pair.sample_id) ?? "").trim();
      const itemFeature = (names.get(pair.item_id) ?? "").trim();
      let sampleScore = 0;
      if (sampleLabel && lower.includes(sampleLabel.toLowerCase())) sampleScore = 5;
      else if (lower.includes(pair.sample_id.toLowerCase())) sampleScore = 5;
      else {
        for (const token of significantTokens(sampleLabel)) {
          if (lower.includes(token.toLowerCase())) { sampleScore = Math.max(sampleScore, 3); }
        }
      }

      let itemScore = 0;
      if (itemFeature && lower.includes(itemFeature.toLowerCase())) itemScore = 5;
      else if (lower.includes(pair.item_id.toLowerCase())) itemScore = 5;
      else {
        for (const token of significantTokens(itemFeature)) {
          if (lower.includes(token.toLowerCase())) { itemScore = Math.max(itemScore, 3); }
        }
      }

      const bothMatched = sampleScore > 0 && itemScore > 0;
      const singleSampleFallback = uniqueSamples === 1 && itemScore >= 3;
      const singleItemFallback = uniqueItems === 1 && sampleScore >= 3;
      const singlePairDataLine = pairs.length === 1 && hasDigits && (/raw_value|value|pass|fail|结果|实测|读数/i.test(text) || report.lines.filter(l => l.fragment.trim()).length === 1);

      if (bothMatched || singleSampleFallback || singleItemFallback || singlePairDataLine) {
        const score = sampleScore * 2 + itemScore * 2 + (bothMatched ? 6 : 0) + (hasDigits ? 1 : 0);
        candidates.push({ line: row.original_line, pair, score });
      }
    }
  }

  candidates.sort((a, b) => b.score - a.score || a.line - b.line);
  const usedLines = new Set<number>();
  const usedPairs = new Set<string>();
  const selections: ObservationSelection[] = [];

  for (const candidate of candidates) {
    const key = resultsPairKey(candidate.pair);
    if (usedLines.has(candidate.line) || usedPairs.has(key)) continue;
    usedLines.add(candidate.line);
    usedPairs.add(key);
    selections.push({ line: candidate.line, sample_id: candidate.pair.sample_id, item_id: candidate.pair.item_id });
  }

  selections.sort((a, b) => a.line - b.line);
  const unmatchedLabels = pairs
    .filter(pair => !usedPairs.has(resultsPairKey(pair)))
    .map(pair => `${names.get(pair.sample_id) ?? pair.sample_id} · ${names.get(pair.item_id) ?? pair.item_id}`);
  const notes: string[] = [];
  if (unmatchedLabels.length > 0) {
    notes.push(`尚有 ${unmatchedLabels.length} 对范围未在原报告片段中唯一命中（${unmatchedLabels.slice(0, 3).join("、")}${unmatchedLabels.length > 3 ? "等" : ""}），请手动核对或补充。`);
  }
  return {
    selections,
    matchedCount: selections.length,
    totalPairs: pairs.length,
    unmatchedLabels,
    notes,
  };
}

export type ResultsEventsPrefill = {
  patch: Partial<ResultsWork>;
  notes: string[];
};

export function prefillResultsEventsFromSource(
  source: DefinitionSource,
  currentWork: ResultsWork,
  fallbackZone = localZone(),
): ResultsEventsPrefill {
  if (source.status !== "active") throw new Error("请选择当前有效原文。");
  const lines = resultsLines(source.content);
  const addedRefs: DefinitionReference[] = [];
  const notes: string[] = [];

  let returned = currentWork.returned;
  let ended = currentWork.ended;
  let finalFlag = currentWork.final;

  lines.forEach((raw, index) => {
    const trimmed = raw.trim();
    if (!trimmed) return;
    const parsedTime = extractIsoWithZone(trimmed, fallbackZone);
    if (!parsedTime) return;
    const ref = resultsReference(source, index + 1, trimmed);
    addedRefs.push(ref);
    if (parsedTime.inferredZone) {
      notes.push(`第 ${index + 1} 行未写 IANA 时区名，已按 ${parsedTime.timezone} 预填，请核对发生地时区。`);
    }
    const isEnd = /结束|完测|完成测试|测试完成|finish|ended|actual_end/i.test(trimmed);
    const isReturn = /返回|报告|出具|送达|提交结果|return|report/i.test(trimmed);
    if (isEnd && !ended.reference) {
      ended = { occurredAt: parsedTime.occurredAt, timezone: parsedTime.timezone, reference: ref };
      finalFlag = true;
    }
    if ((isReturn || !returned.reference) && !(isEnd && returned.reference)) {
      returned = { occurredAt: parsedTime.occurredAt, timezone: parsedTime.timezone, reference: ref };
    }
  });

  if (!addedRefs.length) {
    const firstNonEmpty = lines.findIndex(line => !!line.trim());
    if (firstNonEmpty >= 0) {
      const ref = resultsReference(source, firstNonEmpty + 1, lines[firstNonEmpty].trim());
      addedRefs.push(ref);
      notes.push("原文未检出带日期时刻的行，仅保留了首条精确出处；发生时间须按真实记录手填，不默认当前时间。");
    }
  }

  const mergedRefs = [...new Map([...currentWork.references, ...addedRefs].map(ref => [resultsRefKey(ref), ref])).values()];
  return {
    patch: {
      references: mergedRefs,
      returned,
      ended,
      final: finalFlag,
      importReason: currentWork.importReason || `依据《${source.title}》预填结果返回事实，本人已核对`,
    },
    notes: [...new Set(notes)],
  };
}

export type HandoffPrefillResult = {
  patch: Partial<HandoffWorkDraft>;
  notes: string[];
};

export function prefillHandoffFromSource(
  source: DefinitionSource,
  currentDraft: HandoffWorkDraft,
  samples: HandoffSample[],
  request: HandoffRequest,
  sampleCapsBySample: Record<string, ReadinessCapabilities>,
  remainingPairs: CoveragePair[],
  pairAllowed: (pair: CoveragePair) => boolean,
  fallbackZone = localZone(),
): HandoffPrefillResult {
  if (source.status !== "active") throw new Error("请选择当前有效原文。");
  const lines = source.content.split(/\r?\n/);
  const addedRefs: DefinitionReference[] = [];
  const notes: string[] = [];

  let readiness = { ...currentDraft.readiness };
  let action = currentDraft.action;
  let handoffEventDraft: EventDraft = { ...currentDraft.event };
  const matchedSamples = new Set<string>();
  const matchedItems = new Set<string>();

  lines.forEach((raw, index) => {
    const trimmed = raw.trim();
    if (!trimmed) return;
    const lower = trimmed.toLowerCase();

    const lineSamples = samples.filter(sample =>
      (sample.label && lower.includes(sample.label.toLowerCase())) || lower.includes(sample.id.toLowerCase()),
    );
    const lineItems = request.items.filter(item =>
      (item.feature && lower.includes(item.feature.toLowerCase()))
      || significantTokens(item.feature).some(tok => lower.includes(tok.toLowerCase())),
    );
    lineSamples.forEach(s => matchedSamples.add(s.id));
    lineItems.forEach(i => matchedItems.add(i.id));

    const readyMatch = /就绪|可交样|齐备|ready/i.test(trimmed);
    const holdMatch = /暂缓|挂起|隔离|待定|hold/i.test(trimmed);
    const offerMatch = /交样|送样|送检|提交测试|offer/i.test(trimmed);
    const acceptMatch = /接收|签收|收样|accept/i.test(trimmed);
    const returnMatch = /退回|退缺项|拒收|return/i.test(trimmed);
    const parsedTime = extractIsoWithZone(trimmed, fallbackZone);

    if (lineSamples.length || lineItems.length || readyMatch || holdMatch || offerMatch || acceptMatch || returnMatch || parsedTime) {
      const ref = exactHandoffRef(source, index + 1, raw);
      addedRefs.push(ref);
      if (parsedTime?.inferredZone) {
        notes.push(`第 ${index + 1} 行未写 IANA 时区名，已按 ${parsedTime.timezone} 预填，请核对。`);
      }

      // Sample readiness prefill (requires full-line exact quote).
      const targetSample = lineSamples[0] ?? (samples.length === 1 ? samples[0] : undefined);
      if (targetSample && (readyMatch || holdMatch)) {
        const desiredState: "ready" | "hold" = holdMatch ? "hold" : "ready";
        const caps = sampleCapsBySample[targetSample.id] ?? {};
        const stateAllowed = handoffCapability(caps, desiredState);
        readiness = {
          sampleId: targetSample.id,
          state: stateAllowed ? desiredState : "unknown",
          purpose: request.purpose,
          event: parsedTime
            ? { occurredAt: parsedTime.occurredAt, timezone: parsedTime.timezone, reference: ref }
            : { ...readiness.event, reference: ref },
          references: [ref],
          reason: readiness.reason || `依据《${source.title}》第 ${index + 1} 行预填实物状态，本人已核对`,
        };
        if (!stateAllowed) {
          notes.push(`样件 ${targetSample.label} 当前尚未开放“${desiredState === "ready" ? "就绪" : "暂缓"}”权限或缺前置事实，状态保留待核对。`);
        }
        if (!parsedTime) {
          notes.push(`第 ${index + 1} 行未识别出具体发生时刻，请补填样件状态的真实发生时间。`);
        }
      }

      // Handoff action & event prefill.
      if (acceptMatch || returnMatch || offerMatch) {
        const detectedAction: "offer" | "accept" | "return" = returnMatch ? "return" : acceptMatch ? "accept" : "offer";
        if (handoffCapability(request.capabilities, `handoff_${detectedAction}`)) {
          action = detectedAction;
        }
        handoffEventDraft = parsedTime
          ? { occurredAt: parsedTime.occurredAt, timezone: parsedTime.timezone, reference: ref }
          : { ...handoffEventDraft, reference: ref };
      } else if (parsedTime && !handoffEventDraft.reference) {
        handoffEventDraft = { occurredAt: parsedTime.occurredAt, timezone: parsedTime.timezone, reference: ref };
      }
    }
  });

  if (!addedRefs.length && lines.some(line => !!line.trim())) {
    const idx = lines.findIndex(line => !!line.trim());
    addedRefs.push(exactHandoffRef(source, idx + 1, lines[idx]));
    notes.push("未在原文中定位到样件标识或交接动作关键词，仅加入首行依据供手动选用。");
  }

  // Pair selection prefill within legal choicePairs.
  const choicePairs: CoveragePair[] = action === "offer"
    ? samples.flatMap(sample => request.items.map(item => ({ sample_id: sample.id, item_id: item.id })))
    : remainingPairs;
  let pairs = currentDraft.pairs;
  if (matchedSamples.size > 0 || matchedItems.size > 0) {
    const filtered = choicePairs.filter(pair => {
      const sOk = matchedSamples.size === 0 ? samples.length === 1 : matchedSamples.has(pair.sample_id);
      const iOk = matchedItems.size === 0 ? true : matchedItems.has(pair.item_id);
      return sOk && iOk && (action !== "accept" || pairAllowed(pair));
    });
    if (filtered.length > 0) {
      const seen = new Set<string>();
      pairs = filtered.filter(pair => {
        const key = handoffPairKey(pair);
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      });
    }
  }

  const mergedRefs = [...new Map([...currentDraft.references, ...addedRefs].map(ref => [handoffRefKey(ref), ref])).values()];
  return {
    patch: {
      references: mergedRefs,
      readiness,
      action,
      pairs,
      event: handoffEventDraft,
      reason: currentDraft.reason || `依据《${source.title}》预填交接事实，本人已核对`,
    },
    notes: [...new Set(notes)],
  };
}
