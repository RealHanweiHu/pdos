"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { CaretLeft, CaretRight, Check, CircleDashed, DotsThree, Flag, PencilSimple, Plus, SlidersHorizontal, Trash, Tray, UserCircle, X } from "@phosphor-icons/react";
import { ToolbarMenu, focusFirst } from "./toolbar-menu";
import { cleanViewName, defaultDisplay, groupOptions, propertyOptions, sameDisplay, sortOptions, type FilterField, type TaskDisplay, type TaskFilterKey, type TaskFilters, type TaskProperty } from "./model";
import styles from "./task-view.module.css";

const fieldIcons: Record<TaskFilterKey, ReactNode> = {
  phase: <Flag size={14} aria-hidden="true"/>, source: <Tray size={14} aria-hidden="true"/>, state: <CircleDashed size={14} aria-hidden="true"/>, owner: <UserCircle size={14} aria-hidden="true"/>,
};
const optionLabel = (field: FilterField | undefined, value: string) => field?.options.find(option => option.value === value)?.label ?? value;

type QuickFilter = { key: TaskFilterKey; value: string; label: string };
type PickProps = { fields: FilterField[]; filters: TaskFilters; onPick: (key: TaskFilterKey, value: string) => void };

/** Step one lists the properties; step two lists one property's values. A fixed key skips step one. */
function FilterPanel({ fields, filters, onPick, close, quick, fixedKey }: PickProps & { close: (restore?: boolean) => void; quick?: QuickFilter; fixedKey?: TaskFilterKey }) {
  const [step, setStep] = useState<TaskFilterKey | null>(fixedKey ?? null), [needle, setNeedle] = useState("");
  const root = useRef<HTMLDivElement>(null), mounted = useRef(false);
  useEffect(() => { if (mounted.current) focusFirst(root.current); mounted.current = true; }, [step]);
  const pick = (key: TaskFilterKey, value: string) => { onPick(key, value); close(true); };
  const field = fields.find(row => row.key === step);
  if (!field) return <div ref={root} className={styles.list}>
    {quick && <><button type="button" role="menuitem" data-menu-item className={styles.item} onClick={() => pick(quick.key, quick.value)}><Flag size={14} aria-hidden="true" weight="fill" className={styles.accentIcon}/><span>{quick.label}</span></button><hr className={styles.rule}/></>}
    {fields.map(row => <button type="button" role="menuitem" aria-haspopup="menu" data-menu-item className={styles.item} key={row.key} onClick={() => { setNeedle(""); setStep(row.key); }} onKeyDown={event => { if (event.key === "ArrowRight") { event.preventDefault(); setNeedle(""); setStep(row.key); } }}>
      {fieldIcons[row.key]}<span>{row.label}</span>{filters[row.key] && <small>{optionLabel(row, filters[row.key])}</small>}<CaretRight size={12} aria-hidden="true" className={styles.caret}/>
    </button>)}
  </div>;
  const shown = field.options.filter(option => option.label.toLocaleLowerCase().includes(needle.trim().toLocaleLowerCase()));
  return <div ref={root} className={styles.list} onKeyDown={event => { if (!fixedKey && event.key === "ArrowLeft" && !(event.target instanceof HTMLInputElement)) { event.preventDefault(); event.stopPropagation(); setStep(null); } }}>
    {fixedKey ? <p className={styles.caption}>{field.label}</p> : <button type="button" role="menuitem" data-menu-item className={`${styles.item} ${styles.back}`} onClick={() => setStep(null)}><CaretLeft size={12} aria-hidden="true"/><span>{field.label}</span></button>}
    {field.options.length > 7 && <input className={styles.find} data-autofocus data-menu-item aria-label={`查找${field.label}`} placeholder={`查找${field.label}…`} value={needle} onChange={event => setNeedle(event.target.value)}
      onKeyDown={event => { if (event.key === "Enter" && shown.length === 1) { event.preventDefault(); pick(field.key, shown[0].value); } }}/>}
    {filters[field.key] && !needle && <button type="button" role="menuitem" data-menu-item className={styles.item} onClick={() => pick(field.key, "")}><X size={14} aria-hidden="true"/><span>不限{field.label}</span></button>}
    <div className={styles.options}>
      {shown.map(option => <button type="button" role="menuitemradio" aria-checked={filters[field.key] === option.value} data-menu-item className={styles.item} key={option.value} onClick={() => pick(field.key, option.value)}>
        <span>{option.label}</span>{filters[field.key] === option.value && <Check size={13} aria-hidden="true" className={styles.check}/>}
      </button>)}
      {!shown.length && <p className={styles.caption}>没有匹配项</p>}
    </div>
  </div>;
}

/** "＋ 筛选": add one filter by property, then value. */
export function FilterMenu({ fields, filters, onPick, quick }: PickProps & { quick?: QuickFilter }) {
  return <ToolbarMenu label={<><Plus size={13} aria-hidden="true"/>筛选</>} triggerClassName={styles.toolButton} panelLabel="添加筛选">
    {close => <FilterPanel fields={fields} filters={filters} onPick={onPick} close={close} quick={quick}/>}
  </ToolbarMenu>;
}

/** One active filter: the chip reopens its values, the cross removes it. */
export function FilterChip({ field, fields, filters, onPick }: PickProps & { field: FilterField }) {
  const value = optionLabel(field, filters[field.key]);
  return <span className={styles.chip}>
    <ToolbarMenu label={<><span className={styles.chipKey}>{field.label}</span><span className={styles.chipValue}>{value}</span></>} triggerLabel={`${field.label}：${value}，更改`} triggerClassName={styles.chipButton} panelLabel={`更改${field.label}筛选`}>
      {close => <FilterPanel fields={fields} filters={filters} onPick={onPick} close={close} fixedKey={field.key}/>}
    </ToolbarMenu>
    <button type="button" className={styles.chipRemove} aria-label={`移除筛选：${field.label}`} onClick={() => onPick(field.key, "")}><X size={11} aria-hidden="true"/></button>
  </span>;
}

function Segments<T extends string>({ label, options, value, onChange, disabled }: { label: string; options: { value: T; label: string }[]; value: T; onChange: (value: T) => void; disabled?: boolean }) {
  return <div className={styles.segments} role="group" aria-label={label}>
    {options.map(option => <button type="button" role="menuitemradio" aria-checked={value === option.value} data-menu-item disabled={disabled} key={option.value} onClick={() => onChange(option.value)}>{option.label}</button>)}
  </div>;
}

/** "显示": grouping and order for the list, and which row properties show. */
export function DisplayMenu({ display, onChange, groupable }: { display: TaskDisplay; onChange: (display: TaskDisplay) => void; groupable: boolean }) {
  const changed = !sameDisplay(display, defaultDisplay);
  const toggle = (key: TaskProperty) => onChange({ ...display, hidden: display.hidden.includes(key) ? display.hidden.filter(value => value !== key) : [...display.hidden, key] });
  return <ToolbarMenu label={<><SlidersHorizontal size={13} aria-hidden="true"/>显示</>} triggerClassName={styles.toolButton} active={changed} panelLabel="显示设置" align="end" panelClassName={styles.displayPanel}>
    {() => <>
      <div className={styles.section}><p className={styles.caption} aria-hidden="true">分组{!groupable && <span>（仅列表）</span>}</p><Segments label="分组" options={groupOptions} value={display.groupBy} disabled={!groupable} onChange={groupBy => onChange({ ...display, groupBy })}/></div>
      <div className={styles.section}><p className={styles.caption} aria-hidden="true">排序</p><Segments label="排序" options={sortOptions} value={display.sortBy} onChange={sortBy => onChange({ ...display, sortBy })}/></div>
      <div className={styles.section}><p className={styles.caption} aria-hidden="true">显示属性</p><div className={styles.toggles} role="group" aria-label="显示属性">
        {propertyOptions.map(option => <button type="button" role="menuitemcheckbox" aria-checked={!display.hidden.includes(option.value)} data-menu-item key={option.value} onClick={() => toggle(option.value)}>{option.label}</button>)}
      </div></div>
      {changed && <button type="button" role="menuitem" data-menu-item className={`${styles.item} ${styles.reset}`} onClick={() => onChange(defaultDisplay)}>恢复默认</button>}
    </>}
  </ToolbarMenu>;
}

function NameForm({ initial, submitLabel, onSubmit, onCancel }: { initial: string; submitLabel: string; onSubmit: (name: string) => void; onCancel?: () => void }) {
  const [name, setName] = useState(initial), clean = cleanViewName(name);
  return <form className={styles.nameForm} onSubmit={event => { event.preventDefault(); if (clean) onSubmit(clean); }}>
    <input data-autofocus aria-label="视图名称" maxLength={24} value={name} onChange={event => setName(event.target.value)} onFocus={event => event.currentTarget.select()}/>
    <div>{onCancel && <button type="button" className={styles.textButton} onClick={onCancel}>取消</button>}<button type="submit" className={styles.primaryButton} disabled={!clean}>{submitLabel}</button></div>
  </form>;
}

/** "另存为视图": name the current filters and display options. */
export function SaveViewMenu({ suggestion, onSave, disabled }: { suggestion: string; onSave: (name: string) => void; disabled?: boolean }) {
  if (disabled) return <span className={styles.caption} title="最多保存 12 个视图">视图已满</span>;
  return <ToolbarMenu label="另存为视图" triggerClassName={styles.textTrigger} role="dialog" panelLabel="另存为视图" align="end">
    {close => <><p className={styles.caption}>保存当前筛选与显示设置，只在这台设备上可见。</p><NameForm initial={suggestion} submitLabel="保存" onSubmit={name => { onSave(name); close(true); }}/></>}
  </ToolbarMenu>;
}

/** The small menu on the selected saved view: rename, update to current settings, delete. */
export function ViewMenu({ name, modified, onRename, onUpdate, onDelete }: { name: string; modified: boolean; onRename: (name: string) => void; onUpdate: () => void; onDelete: () => void }) {
  return <ToolbarMenu label={<DotsThree size={14} weight="bold" aria-hidden="true"/>} triggerLabel={`视图“${name}”的操作`} triggerClassName={styles.viewMore} panelLabel={`视图“${name}”`}>
    {close => <ViewActions name={name} modified={modified} onRename={onRename} onUpdate={onUpdate} onDelete={onDelete} close={close}/>}
  </ToolbarMenu>;
}

function ViewActions({ name, modified, onRename, onUpdate, onDelete, close }: { name: string; modified: boolean; onRename: (name: string) => void; onUpdate: () => void; onDelete: () => void; close: (restore?: boolean) => void }) {
  const [renaming, setRenaming] = useState(false), root = useRef<HTMLDivElement>(null);
  useEffect(() => { if (renaming) focusFirst(root.current); }, [renaming]);
  return <div ref={root} className={styles.list}>{renaming
    ? <NameForm initial={name} submitLabel="保存" onCancel={() => setRenaming(false)} onSubmit={value => { onRename(value); close(true); }}/>
    : <>
      <button type="button" role="menuitem" data-menu-item className={styles.item} onClick={() => setRenaming(true)}><PencilSimple size={14} aria-hidden="true"/><span>重命名</span></button>
      {modified && <button type="button" role="menuitem" data-menu-item className={styles.item} onClick={() => { onUpdate(); close(true); }}><Check size={14} aria-hidden="true"/><span>用当前设置更新</span></button>}
      <hr className={styles.rule}/>
      <button type="button" role="menuitem" data-menu-item className={`${styles.item} ${styles.danger}`} onClick={() => { onDelete(); close(false); }}><Trash size={14} aria-hidden="true"/><span>删除视图</span></button>
    </>}</div>;
}
