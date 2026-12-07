"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { adoptRecommendedTemplates, templateNotice } from "@/lib/default-process-template";
import { personalApi, type Api, type CategoryCreateDTO, type CreatedCategory, type Groups } from "./contracts";

export type CategorySeedKey = "auto-tire-inflator" | "bicycle-pump";

type SeedOption = { key: "" | CategorySeedKey; label: string; description: string };
const SEED_OPTIONS: SeedOption[] = [
  { key: "", label: "空白起步", description: "仅填写名称、标识键与品类定位，资料稍后补充" },
  { key: "auto-tire-inflator", label: "汽车充气泵参考资料", description: "预填标准参数、法规、细分场景与品类边界" },
  { key: "bicycle-pump", label: "自行车打气筒参考资料", description: "预填标准参数、法规、细分场景与品类边界" },
];

type SeedPayload = {
  seed_key: CategorySeedKey;
  key: string;
  name: string;
  purpose: string;
  groups: Groups;
};

const KEY_PATTERN = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const EMPTY_GROUPS: Groups = { knowledge: [], parameters: [], snapshot_refs: [] };

/** Turn any category name into a valid lowercase hyphenated slug, falling back cleanly for CJK-only names. */
export function suggestCategoryKey(name: string): string {
  const ascii = name
    .normalize("NFKD")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  if (ascii && KEY_PATTERN.test(ascii)) return ascii;
  const trimmed = name.trim();
  if (!trimmed) return "";
  let hash = 2166136261;
  for (let i = 0; i < trimmed.length; i += 1) {
    hash ^= trimmed.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return `cat-${(hash >>> 0).toString(36)}`;
}

export function ManualCategoryCreateForm({
  api = personalApi,
  onCreated,
  onCancel,
}: {
  api?: Api;
  onCreated: (category: CreatedCategory) => void;
  onCancel?: () => void;
}) {
  const [seedKey, setSeedKey] = useState<"" | CategorySeedKey>("");
  const [seedLoading, setSeedLoading] = useState(false);
  const [seedGroups, setSeedGroups] = useState<Groups>(EMPTY_GROUPS);
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [keyTouched, setKeyTouched] = useState(false);
  const [purpose, setPurpose] = useState("");
  const [allowXiaopai, setAllowXiaopai] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lockRef = useRef(false);
  const activeRef = useRef(true);

  useEffect(() => {
    activeRef.current = true;
    return () => { activeRef.current = false; };
  }, []);

  async function chooseSeed(nextSeed: "" | CategorySeedKey) {
    setSeedKey(nextSeed);
    setError("");
    if (!nextSeed) {
      setSeedGroups(EMPTY_GROUPS);
      return;
    }
    setSeedLoading(true);
    try {
      const data = await api<SeedPayload>(`v1/category-seeds/${nextSeed}`);
      if (!activeRef.current) return;
      setName(data.name);
      setKey(data.key);
      setKeyTouched(true);
      setPurpose(data.purpose);
      setSeedGroups(data.groups ?? EMPTY_GROUPS);
    } catch (failure) {
      if (!activeRef.current) return;
      setSeedGroups(EMPTY_GROUPS);
      setSeedKey("");
      setError(failure instanceof Error ? failure.message : "参考资料暂不可用，可直接空白创建。");
    } finally {
      if (activeRef.current) setSeedLoading(false);
    }
  }

  function handleNameChange(value: string) {
    setName(value);
    if (!keyTouched && !seedKey) setKey(suggestCategoryKey(value));
  }

  const normalizedKey = key.trim().toLowerCase();
  const normalizedName = name.trim();
  const normalizedPurpose = purpose.trim();
  const keyValid = KEY_PATTERN.test(normalizedKey);
  const canCreate = Boolean(normalizedName && keyValid && normalizedPurpose && !busy && !seedLoading);

  async function submitCreate() {
    if (lockRef.current || !canCreate) return;
    lockRef.current = true;
    setBusy(true);
    setError("");
    try {
      const payload: CategoryCreateDTO = {
        key: normalizedKey,
        name: normalizedName,
        purpose: normalizedPurpose,
        groups: seedKey ? seedGroups : EMPTY_GROUPS,
        ...(seedKey ? { seed_key: seedKey } : {}),
        deidentified_confirmed: true,
        ...(allowXiaopai ? { allow_xiaopai: true } : {}),
        idempotency_key: crypto.randomUUID(),
      };
      const receipt = await api<{ id: string; subject_id: string }>("v1/categories", payload);
      if (!activeRef.current) return;
      // P254: the recommended process template comes with the category (best effort).
      const notice = await adoptRecommendedTemplates(api, receipt.subject_id).then(templateNotice, () => "研发流程模板没有启用成功，可在设置 → 研发流程模板里一键启用。");
      if (!activeRef.current) return;
      onCreated({
        id: receipt.subject_id,
        name: normalizedName,
        purpose: normalizedPurpose,
        receiptId: receipt.id,
        templateNotice: notice,
      });
    } catch (failure) {
      if (activeRef.current) setError(failure instanceof Error ? failure.message : "创建品类未完成，请重试。");
    } finally {
      lockRef.current = false;
      if (activeRef.current) setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3"
      onSubmit={event => {
        event.preventDefault();
        void submitCreate();
      }}
    >
      <div className="space-y-1">
        <label htmlFor="manual-category-seed" className="block text-xs font-medium">起步方式</label>
        <select
          id="manual-category-seed"
          className="w-full rounded-md border border-border bg-background px-2.5 py-1.5 text-sm"
          value={seedKey}
          disabled={busy || seedLoading}
          onChange={event => void chooseSeed(event.target.value as "" | CategorySeedKey)}
        >
          {SEED_OPTIONS.map(option => (
            <option key={option.key || "blank"} value={option.key}>{option.label}</option>
          ))}
        </select>
        <p className="text-xs text-muted-foreground">
          {seedLoading
            ? "正在加载官方参考资料…"
            : seedKey
              ? `将随品类一并初始化 ${seedGroups.parameters.length} 项标准参数与 ${seedGroups.knowledge.length} 条品类资料。`
              : SEED_OPTIONS[0].description}
        </p>
      </div>

      <div className="space-y-1">
        <label htmlFor="manual-category-name" className="block text-xs font-medium">品类名称</label>
        <input
          id="manual-category-name"
          type="text"
          required
          maxLength={160}
          disabled={busy}
          placeholder="例如：便携车载充气泵"
          className="w-full rounded-md border border-border bg-background px-2.5 py-1.5 text-sm"
          value={name}
          onChange={event => handleNameChange(event.target.value)}
        />
      </div>

      <div className="space-y-1">
        <label htmlFor="manual-category-key" className="block text-xs font-medium">品类标识键</label>
        <input
          id="manual-category-key"
          type="text"
          required
          disabled={busy || Boolean(seedKey)}
          placeholder="例如：portable-inflator"
          className="w-full rounded-md border border-border bg-background px-2.5 py-1.5 font-mono text-xs"
          value={key}
          onChange={event => {
            setKey(event.target.value.toLowerCase());
            setKeyTouched(true);
          }}
        />
        <p className="text-xs text-muted-foreground">
          {!key
            ? "仅含小写字母、数字和短横线，用于唯一标识此品类。"
            : keyValid
              ? seedKey ? "使用官方参考资料时标识键固定与模板一致。" : "标识键格式有效。"
              : "请使用小写字母、数字与短横线（如 portable-inflator）。"}
        </p>
      </div>

      <div className="space-y-1">
        <label htmlFor="manual-category-purpose" className="block text-xs font-medium">品类定位与主要用途</label>
        <textarea
          id="manual-category-purpose"
          required
          rows={3}
          disabled={busy}
          placeholder="说明纳入哪些产品与使用场景、排除哪些不相关品类。"
          className="w-full rounded-md border border-border bg-background px-2.5 py-1.5 text-sm"
          value={purpose}
          onChange={event => setPurpose(event.target.value)}
        />
      </div>

      <div className="space-y-2 pt-1 text-xs">
        <label className="flex items-start gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={allowXiaopai}
            disabled={busy}
            onChange={event => setAllowXiaopai(event.target.checked)}
          />
          <span>创建后同时授权小Pai 在本品类协助（可稍后在品类设置中开启或收回）</span>
        </label>
        <p className="text-muted-foreground">品类名称与共享资料将对本品类成员可见，请勿填写未脱敏客户身份。</p>
      </div>

      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}

      <div className="flex items-center justify-end gap-2 pt-1">
        {onCancel && <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={onCancel}>取消</Button>}
        <span className="text-xs text-muted-foreground">创建后会同时启用小Pai 按品类推荐的研发流程模板，之后可在设置里更换。</span>
        <Button type="submit" size="sm" disabled={!canCreate}>{busy ? "正在创建…" : "创建品类"}</Button>
      </div>
    </form>
  );
}
