"use client";

import { useEffect, useRef, useState } from "react";
import {
  MagnifyingGlass,
  PencilSimple,
  Plus,
  Trash,
} from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/browser-api";
import {
  newSpecPatches,
  editedSpecContent,
  specUsesBounds,
  type ProposalDrafts,
  type DictionaryParameter,
  type ProposalEditableItem,
  type ProposalPatch,
} from "@/lib/proposal-spec-editor";
import { numericValueText } from "@/lib/spec-bound-values";
import { ProposalSourceInspector } from "./proposal-source-inspector";
import styles from "./proposal-document.module.css";

const statusNames: Record<string, string> = {
  expert_pending: "待专家确认",
  ai_draft: "AI 草稿",
  unknown: "未知",
  confirmed: "人工确认",
};

function SpecRow({
  item: currentItem,
  editable,
  busy,
  mutate,
  drafts = {},
  onDraft,
}: ProposalDrafts & {
  item: ProposalEditableItem;
  editable: boolean;
  busy: boolean;
  mutate: (ops: ProposalPatch[]) => Promise<boolean>;
}) {
  const entry = drafts[currentItem.item_id],
    editing = !!entry;
  const item = entry?.item ?? currentItem,
    content = item.content;
  const first =
    entry?.values.first ??
    String(content.value ?? content.lower ?? content.text_value ?? "");
  const second = entry?.values.second ?? String(content.upper ?? "");
  const condition =
    entry?.values.condition ?? String(content.condition_note ?? "");
  // U16: a spec not linked to the dictionary keeps the customer's wording as its key; the
  // displayed name can be put in our own words, the key and the cited original stay as they are.
  const renamable = !content.parameter_id;
  const name = entry?.values.name ?? String(content.parameter ?? content.key ?? "");
  const change = (key: string, value: string) =>
    onDraft?.(item.item_id, {
      item,
      values: { ...entry?.values, [key]: value },
    });
  const stop = () => onDraft?.(item.item_id, null);
  const stale = editing && item.version !== currentItem.version;
  const bounds = specUsesBounds(content);
  const target =
    content.availability === "unknown"
      ? "待完善"
      : content.availability === "not_applicable"
        ? "不适用"
        : content.value_type === "boolean"
          ? content.text_value === "true"
            ? "是"
            : "否"
          : content.text_value != null
            ? String(content.text_value)
            : numericValueText(
                content.value as string | number | null,
                content.lower as string | number | null,
                content.upper as string | number | null,
              );
  const save = async () => {
    if (
      await mutate([
        {
          op: "upsert",
          item_id: item.item_id,
          base_version: item.version,
          kind: "spec",
          content: { ...editedSpecContent(content, first, second, condition), ...(renamable && name.trim() && name.trim() !== content.parameter ? { parameter: name.trim() } : {}) },
          source_refs: item.source_refs,
        },
      ])
    )
      stop();
  };
  const status = String(content.item_status ?? "unknown");
  const statusName = statusNames[status] ?? "未知";
  const sources = item.source_refs.filter(
    (source): source is Record<string, unknown> =>
      !!source && typeof source === "object" && !Array.isArray(source),
  );
  const unlinked = !content.parameter_version;
  const conditionText = String(content.condition_note ?? "工况未定");
  const unit = String(content.unit ?? "");
  // A spec reads as a tile: name, target and one line of context; opening it shows the
  // full condition, status, sources and the edit actions in place (spans the row).
  return (
    <li className={styles.specItem} data-draft={editing || undefined}>
      <details className={styles.specTile} open={editing || undefined}>
        <summary>
          <span className={styles.specName}>
            <span>{String(content.parameter ?? content.key)}</span>
            <i className={styles.statusDot} data-state={status} role="img" aria-label={statusName} title={statusName} />
          </span>
          <span className={styles.specTarget}>{target}<small>{unit}</small></span>
          {/* P256: dictionary linkage is internal bookkeeping; it shows in the opened detail only. */}
          <span className={styles.specNote}>{conditionText}</span>
        </summary>
        <div className={styles.specDetail}>
          {editing ? (
            <div className={styles.specEdit}>
              {renamable && (
                <input
                  disabled={busy || !editable}
                  aria-label={`${content.parameter}名称`}
                  value={name}
                  maxLength={200}
                  onChange={(event) => change("name", event.target.value)}
                  placeholder="规格名称"
                />
              )}
              <div className={styles.specValue}>
                {content.value_type === "boolean" ? (
                  <select
                    disabled={busy || !editable}
                    aria-label={`${content.parameter}目标值`}
                    value={first}
                    onChange={(event) => change("first", event.target.value)}
                  >
                    <option value="">待完善</option>
                    <option value="true">是</option>
                    <option value="false">否</option>
                  </select>
                ) : (
                  <input
                    disabled={busy || !editable}
                    aria-label={`${content.parameter}${bounds ? "下限" : "目标值"}`}
                    value={first}
                    onChange={(event) => change("first", event.target.value)}
                    placeholder="未确定"
                  />
                )}
                {bounds && (
                  <>
                    <span>–</span>
                    <input
                      disabled={busy || !editable}
                      aria-label={`${content.parameter}上限`}
                      value={second}
                      onChange={(event) => change("second", event.target.value)}
                      placeholder="未确定"
                    />
                  </>
                )}
                {unit && <span>{unit}</span>}
              </div>
              <input
                disabled={busy || !editable}
                aria-label={`${content.parameter}工况`}
                value={condition}
                onChange={(event) => change("condition", event.target.value)}
                placeholder="工况未定"
              />
              {stale && <p className={styles.editorNote}>版本已更新，草稿已保留；取消后重新编辑。</p>}
              <div className={styles.editorActions}>
                <Button size="sm" variant="ghost" disabled={busy} aria-label={`取消编辑${content.parameter}`} onClick={stop}>取消</Button>
                <Button size="sm" disabled={busy || stale} aria-label={`保存${content.parameter}`} onClick={() => void save()}>保存</Button>
              </div>
            </div>
          ) : (
            <>
              <dl>
                <dt>工况</dt>
                <dd>{conditionText}</dd>
                <dt>状态</dt>
                <dd>{statusName}{unlinked ? " · 未关联规格字典" : ""}</dd>
                {content.key != null && String(content.key) !== String(content.parameter ?? content.key) && (
                  <>
                    <dt>原文名称</dt>
                    <dd>{String(content.key)}</dd>
                  </>
                )}
              </dl>
              {sources.length ? (
                <ProposalSourceInspector sources={sources} label="来源" />
              ) : (
                <span className={styles.noSource}>无来源</span>
              )}
              {editable && (
                <div className={styles.specActions}>
                  <Button size="xs" variant="ghost" disabled={busy} aria-label={`编辑${content.parameter}`} onClick={() => onDraft?.(item.item_id, { item, values: {} })}>
                    <PencilSimple />编辑
                  </Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    disabled={busy}
                    aria-label={`删除规格${content.parameter}`}
                    onClick={() =>
                      void mutate([
                        {
                          op: "remove",
                          item_id: item.item_id,
                          base_version: item.version,
                          kind: "spec",
                          content,
                          source_refs: item.source_refs,
                        },
                      ])
                    }
                  >
                    <Trash />删除
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      </details>
    </li>
  );
}

export function ProposalSpecEditor({
  items,
  categoryId,
  editable,
  busy,
  mutate,
  drafts,
  onDraft,
}: ProposalDrafts & {
  items: ProposalEditableItem[];
  categoryId: string;
  editable: boolean;
  busy: boolean;
  mutate: (ops: ProposalPatch[]) => Promise<boolean>;
}) {
  const [open, setOpen] = useState(false),
    [query, setQuery] = useState("");
  const [dictionary, setDictionary] = useState<{
    categoryId: string;
    rows: DictionaryParameter[];
    error: string;
  } | null>(null);
  const [selected, setSelected] = useState<DictionaryParameter[]>([]);
  const [filter, setFilter] = useState("all");
  const counts: Record<string, number> = {};
  for (const item of items) {
    const status = String(item.content.item_status ?? "unknown");
    counts[status] = (counts[status] ?? 0) + 1;
  }
  const present = Object.keys(statusNames).filter((status) => counts[status]);
  const active = filter !== "all" && counts[filter] ? filter : "";
  const shown = active
    ? items.filter((item) => String(item.content.item_status ?? "unknown") === active)
    : items;
  const [attempt, setAttempt] = useState(0);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    let active = true;
    void (async () => {
      try {
        const rows: DictionaryParameter[] = [],
          seen = new Set<string>();
        let cursor: string | null = null;
        do {
          const page: {
            items: DictionaryParameter[];
            next_cursor?: string | null;
          } = await browserApi(
            `v1/categories/${categoryId}/parameters?page_size=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`,
          );
          rows.push(...page.items);
          cursor = page.next_cursor ?? null;
          if (cursor && seen.has(cursor))
            throw new Error("参数分页未推进，请重新读取。");
          if (cursor) seen.add(cursor);
        } while (cursor && active);
        if (active) setDictionary({ categoryId, rows, error: "" });
      } catch (error) {
        if (active)
          setDictionary({
            categoryId,
            rows: [],
            error: (error as Error).message,
          });
      }
    })();
    return () => {
      active = false;
    };
  }, [open, categoryId, attempt]);
  const current = dictionary?.categoryId === categoryId ? dictionary : null;
  const existing = new Set(items.map((item) => item.content.parameter_id));
  const available = (current?.rows ?? []).filter(
    (row) => !existing.has(row.parameter_id),
  );
  const results = available.filter((row) =>
    `${row.name} ${row.key} ${row.unit ?? ""}`
      .toLocaleLowerCase()
      .includes(query.trim().toLocaleLowerCase()),
  );
  const selectedIds = new Set(selected.map((row) => row.parameter_id));
  const picked = selected.filter((row) => !existing.has(row.parameter_id));
  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };
  return (
    <section className={styles.panel} aria-label="关键规格">
      <header className={styles.panelHeading}>
        <h2>关键规格</h2>
        {present.length > 1 ? (
          <div className={styles.filters} role="group" aria-label="按状态筛选规格">
            <button type="button" aria-pressed={!active} onClick={() => setFilter("all")}>
              全部 {items.length}
            </button>
            {present.map((status) => (
              <button key={status} type="button" aria-pressed={active === status} onClick={() => setFilter(status)}>
                <i className={styles.statusDot} data-state={status} aria-hidden="true" />
                {statusNames[status]} {counts[status]}
              </button>
            ))}
          </div>
        ) : (
          <span>{items.length} 项</span>
        )}
        {editable && (
          <div className={styles.pickerAnchor}>
            <Button
              ref={trigger}
              size="xs"
              variant="ghost"
              aria-expanded={open}
              disabled={busy}
              onClick={() => {
                setOpen((value) => !value);
              }}
            >
              <Plus />
              新增规格
            </Button>
            {open && (
              <div
                className={styles.parameterPicker}
                role="dialog"
                aria-label="从品类字典新增规格"
                onKeyDown={(event) => {
                  if (event.key === "Escape") {
                    event.preventDefault();
                    close();
                  }
                }}
              >
                <label className={styles.pickerSearch}>
                  <MagnifyingGlass size={14} />
                  <input
                    autoFocus
                    type="search"
                    aria-label="搜索参数"
                    placeholder="搜索名称或参数键"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                  />
                </label>
                <div className={styles.pickerTools}>
                  <button
                    type="button"
                    disabled={!results.length || busy}
                    onClick={() =>
                      setSelected((old) => [
                        ...old,
                        ...results.filter(
                          (row) => !selectedIds.has(row.parameter_id),
                        ),
                      ])
                    }
                  >
                    全选搜索结果
                  </button>
                  <button
                    type="button"
                    disabled={!selected.length || busy}
                    onClick={() => setSelected([])}
                  >
                    清空已选
                  </button>
                </div>
                <div className={styles.parameterResults}>
                  {!current ? (
                    <p role="status">正在读取规格字典…</p>
                  ) : current.error ? (
                    <div role="alert">
                      <p>{current.error}</p>
                      <button
                        type="button"
                        onClick={() => setAttempt((value) => value + 1)}
                      >
                        重新读取
                      </button>
                    </div>
                  ) : results.length ? (
                    results.map((row) => (
                      <label key={`${row.parameter_id}:${row.version}`}>
                        <input
                          type="checkbox"
                          disabled={busy}
                          checked={selectedIds.has(row.parameter_id)}
                          onChange={(event) =>
                            setSelected((old) =>
                              event.target.checked
                                ? [...old, row]
                                : old.filter(
                                    (value) =>
                                      value.parameter_id !== row.parameter_id,
                                  ),
                            )
                          }
                        />
                        <span>
                          {row.name}
                          <small>
                            {row.unit || "无单位"} · v{row.version}
                          </small>
                        </span>
                      </label>
                    ))
                  ) : (
                    <p>
                      {available.length
                        ? "没有匹配参数"
                        : "字典参数已全部加入，或尚无参数"}
                    </p>
                  )}
                </div>
                <footer>
                  <span>已选 {picked.length} 项</span>
                  <Button size="xs" variant="ghost" onClick={close}>
                    取消
                  </Button>
                  <Button
                    size="xs"
                    disabled={
                      busy || !picked.length || !current || !!current.error
                    }
                    onClick={async () => {
                      if (await mutate(newSpecPatches(picked, items))) {
                        setSelected([]);
                        setQuery("");
                        close();
                      }
                    }}
                  >
                    添加 {picked.length || ""} 项
                  </Button>
                </footer>
              </div>
            )}
          </div>
        )}
      </header>
      {items.length > 0 && (
        <ul className={styles.specList} aria-label="关键规格">
          {shown.map((item) => (
            <SpecRow
              key={`${item.item_id}:${item.version}`}
              item={item}
              drafts={drafts}
              onDraft={onDraft}
              editable={editable}
              busy={busy}
              mutate={mutate}
            />
          ))}
        </ul>
      )}
      {!items.length &&
        (editable ? (
          <button type="button" className={styles.addTile} disabled={busy} onClick={() => setOpen(true)}>
            <strong>从规格字典添加</strong>
            <span>目标值和工况逐条填写</span>
          </button>
        ) : (
          <p className={styles.empty}>还没有关键规格。</p>
        ))}
    </section>
  );
}
