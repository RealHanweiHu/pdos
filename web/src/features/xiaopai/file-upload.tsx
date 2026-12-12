"use client";

import { useEffect, useRef, useState } from "react";
import { UploadSimple } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { UPLOAD_ACCEPT, createUploadIntent, isPhotoFilename, paiUploadApi, readUploadReceipt, readUploadTarget, restoreUploadPointer, uploadOriginal } from "@/lib/pai-upload";
import type { PaiUploadApi, PaiUploadIntent, PaiUploadPointer, PaiUploadReceipt, PaiUploadScope, PaiUploadTarget } from "@/lib/pai-upload";
import { originalReason, parseStateNames, scanReplyNames, scanStateNames } from "@/lib/original-security";
import { startVisibilityPoll } from "@/lib/visibility-poll";
import styles from "./file-upload.module.css";

/** A dropped file opens this panel prefilled; the person still confirms the upload. */
export type DroppedFile = { file: File; nonce: number };
export type UploadedSource = { artifact_id: string; expected_revision: number; title: string; filename: string };
type Props = { api: PaiUploadApi; uploadApi?: PaiUploadApi; scope: PaiUploadScope; disabled?: boolean;
  dropped?: DroppedFile | null; onSourceReady?: (source: UploadedSource) => void; label?: string };
const scopeKey = (scope: PaiUploadScope) => JSON.stringify([scope.principalId, scope.categoryId, scope.productId, scope.proposalId]);
const statusOf = (failure: unknown) => (failure as { status?: number } | null)?.status;
const message = (failure: unknown) => failure instanceof Error ? failure.message : "暂时读不到上传记录，请稍后再试一次。";
const privateFailure = (failure: unknown) => [401, 403, 404].includes(statusOf(failure) ?? 0);
const memoryWarning = "这次上传只暂存在本页；刷新后可能找不回，请先留在本页等结果。";

/** Upload is independent from starting a Run. With onSourceReady (F12), a source that the
 * server reports available is offered to this turn's carry list; the server rebinds it on send. */
export function FileUpload(props: Props) {
  const uploadApi = props.uploadApi ?? paiUploadApi;
  const [binding, setBinding] = useState({ api: props.api, uploadApi, revision: 0 });
  if (binding.api !== props.api || binding.uploadApi !== uploadApi) { setBinding({ api: props.api, uploadApi, revision: binding.revision + 1 }); return null; }
  return <ScopedFileUpload key={`${binding.revision}:${scopeKey(props.scope)}`} {...props} uploadApi={uploadApi} />;
}

function UploadReading({ value, carried }: { value: PaiUploadReceipt; carried?: boolean }) {
  const original = value.original;
  if (value.state !== "committed") return <div className={styles.reading} role="status"><strong>{value.state === "reserved" ? "这次上传已经开始，但还没能确认是否保存成功。" : value.state === "abandoned" ? "这次上传已中止，原件没有保存。" : "还没有查到这次上传的保存结果。"}</strong><p>{value.state === "abandoned" ? "该准备记录已明确终止；核对后可另选文件。此页不会删除服务器记录。" : "这不表示上传失败。刷新只读取同一请求，不自动发起另一份上传。"}</p></div>;
  return <section className={styles.reading} aria-label="原件上传实际结果"><strong>原件已保存</strong>
    {original ? <><p>{original.title} · {original.filename} · 原件版本 v{original.revision}</p><p>解析：{parseStateNames[original.parse_status] ?? "状态待核对"}；扫描：{scanReplyNames[original.scan_status] ?? "状态待核对"}。</p><p>当前安全状态：{scanStateNames[original.security.state as keyof typeof scanStateNames] ?? "待核对"}；来源{original.security.source_state === "withdrawn" ? "已撤回" : "尚未撤回；是否可选择以当前校验为准"}。</p>{original.security.reasons.map(reason => <p key={reason}>{originalReason(reason)}</p>)}</> : <p>现在读不到原件信息，只显示已确认的保存记录。</p>}
    {value.source?.availability.available ? <p>{carried ? `已生成登记来源 v${value.source.artifact_revision}，已加入本次携带；发送时服务器重新核对权限。` : `已生成可用登记来源 v${value.source.artifact_revision}。请在“已登记来源”刷新后手动选择这一版；此文件还没有随新工作发送。`}</p> : <p>当前尚无可选择的可用登记来源：扫描与解析完成后才可携带。原件保存、解析与安全状态分别核对；不要把原件版本用作运行来源版本。</p>}
    {original && isPhotoFilename(original.filename) && <p>照片只登记原件，不识别图中文字（OCR 尚未接入）。</p>}
    <details className={styles.details}><summary>记录编号</summary><p>记录 {value.receipt!.id}</p><p>原件 {value.receipt!.subject_id}</p>{original && <p>原件当前版本 {original.revision}；安全记录版本 {original.security.epoch}</p>}{value.source && <p>登记来源 {value.source.artifact_id} · v{value.source.artifact_revision}</p>}</details>
  </section>;
}

function ScopedFileUpload({ api, uploadApi, scope, disabled, dropped, onSourceReady, label = "上传新文件" }: Props & { uploadApi: PaiUploadApi }) {
  const [open, setOpen] = useState(false), [restoring, setRestoring] = useState(true);
  const [target, setTarget] = useState<PaiUploadTarget | null>(null);
  const [pointer, setPointer] = useState<PaiUploadPointer | null>(null);
  const [reading, setReading] = useState<PaiUploadReceipt | null>(null);
  const [file, setFile] = useState<File | null>(null), [title, setTitle] = useState(""), [sourceLabel, setSourceLabel] = useState("");
  const [busy, setBusy] = useState(false), [hidden, setHidden] = useState(false), [journalInvalid, setJournalInvalid] = useState(false);
  const [error, setError] = useState(""), [notice, setNotice] = useState(""), [warning, setWarning] = useState("");
  const lifecycle = useRef(0), lock = useRef(false), input = useRef<HTMLInputElement | null>(null);
  const original = useRef<PaiUploadIntent | null>(null);
  const { principalId, categoryId, productId, proposalId } = scope;
  const storageKey = `pdos-next:pai-upload:${scopeKey(scope)}`;
  useEffect(() => {
    let active = true; const counter = lifecycle, own = counter.current;
    void Promise.resolve().then(async () => {
      let raw: string | null = null;
      try { raw = localStorage.getItem(storageKey); } catch { if (active) setWarning(memoryWarning); }
      if (!raw) return;
      let saved: unknown;
      try { saved = JSON.parse(raw); } catch { setJournalInvalid(true); throw new Error("本地原上传指针无法解析，未覆盖该记录。请核对原上下文中的上传记录。"); }
      const restored = await restoreUploadPointer(saved, { principalId, categoryId, productId, proposalId });
      if (!active || counter.current !== own) return;
      if (!restored || restored.metadata.visibility !== "private") { setJournalInvalid(true); throw new Error("本地原上传指针无法核对，未覆盖该记录。请先核对原上下文中的上传记录。"); }
      setPointer(restored); setOpen(true);
      const value = await readUploadReceipt(api, { principalId, categoryId, productId, proposalId }, restored);
      if (active && counter.current === own) { setReading(value); setHidden(false); }
    }).catch(failure => { if (active && counter.current === own) { setReading(null); setTarget(null); setHidden(privateFailure(failure)); setError(message(failure)); setOpen(true); } })
      .finally(() => { if (active && counter.current === own) setRestoring(false); });
    return () => { active = false; counter.current++; };
  }, [api, principalId, categoryId, productId, proposalId, storageKey]);

  // A dropped file opens this panel; the server target is checked before the file is held.
  const [pendingDrop, setPendingDrop] = useState<File | null>(null);
  const [seenDrop, setSeenDrop] = useState<number | null>(null);
  if (dropped && dropped.nonce !== seenDrop) { setSeenDrop(dropped.nonce); setPendingDrop(dropped.file); setOpen(true); }
  useEffect(() => {
    if (!pendingDrop || restoring) return;
    let active = true;
    void Promise.resolve().then(async () => {
      if (!active) return;
      // A finished earlier upload keeps its server record; a new drop starts the next file.
      if (reading && ["committed", "abandoned"].includes(reading.state)) { nextFile(); return; }
      if (!target) { await loadTarget(); return; }
      setPendingDrop(null); choose(pendingDrop);
    });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- loadTarget/choose read current state; reruns once the target is read.
  }, [pendingDrop, restoring, target, reading]);
  const ready = reading?.state === "committed" && reading.source?.availability.available ? reading.source : null;
  const offered = useRef<string | null>(null);
  // Only a file confirmed in this panel joins the turn; a restored earlier pointer does not.
  const [confirmedHere, setConfirmedHere] = useState(false);
  useEffect(() => {
    if (!ready || !onSourceReady || !confirmedHere || offered.current === ready.artifact_id) return;
    offered.current = ready.artifact_id;
    onSourceReady({ artifact_id: ready.artifact_id, expected_revision: ready.artifact_revision, title: ready.title, filename: reading?.original?.filename ?? "" });
  }, [ready, onSourceReady, confirmedHere, reading?.original?.filename]);

  // Auto-poll scan & parse status after a user-confirmed upload commits so ready files attach automatically.
  const waitingParse = Boolean(
    confirmedHere && pointer && reading?.state === "committed" && !ready && !hidden
    && reading.original?.parse_status !== "failed"
    && !["rejected", "quarantined", "blocked"].includes(reading.original?.security.state ?? ""),
  );
  useEffect(() => {
    if (!waitingParse || !pointer) return;
    let active = true;
    let attempts = 0;
    const own = lifecycle.current;
    let stop: () => void = () => undefined;
    stop = startVisibilityPoll(() => {
      if (!active || lock.current) return;
      if (++attempts > 15) { stop(); return; }
      void readUploadReceipt(api, { principalId, categoryId, productId, proposalId }, pointer)
        .then(value => {
          if (active && lifecycle.current === own) {
            setReading(value);
            if (value.source?.availability.available) stop();
          }
        })
        .catch(() => { /* Manual inspect button remains available on transient errors. */ });
    }, 2000);
    return () => { active = false; stop(); };
  }, [waitingParse, pointer, api, principalId, categoryId, productId, proposalId]);

  function remember(value: PaiUploadPointer) {
    setPointer(value);
    try { localStorage.setItem(storageKey, JSON.stringify(value)); }
    catch { setWarning(memoryWarning); }
  }
  function clearFile() { setFile(null); if (input.current) input.current.value = ""; }
  async function loadTarget() {
    if (lock.current || restoring) return;
    lock.current = true; setBusy(true); setTarget(null); setError(""); const own = lifecycle.current;
    try { const value = await readUploadTarget(api, scope); if (lifecycle.current === own) { setTarget(value); setHidden(false); } }
    catch (failure) { if (lifecycle.current === own) { setTarget(null); setReading(null); clearFile(); setHidden(privateFailure(failure)); setError(message(failure)); } }
    finally { if (lifecycle.current === own) { lock.current = false; setBusy(false); } }
  }
  async function inspect() {
    if (!pointer || lock.current || restoring) return;
    lock.current = true; setBusy(true); setReading(null); setError(""); const own = lifecycle.current;
    try { const value = await readUploadReceipt(api, scope, pointer); if (lifecycle.current === own) { setReading(value); setHidden(false); if (value.state === "committed") { clearFile(); original.current = null; } } }
    catch (failure) { if (lifecycle.current === own) { setReading(null); setTarget(null); clearFile(); setHidden(privateFailure(failure)); setError(message(failure)); } }
    finally { if (lifecycle.current === own) { lock.current = false; setBusy(false); } }
  }
  function choose(selected: File | null) {
    if (disabled || busy || restoring || hidden || journalInvalid || !target?.authorization.can_write || reading?.state === "committed") return;
    if (selected && (!target.constraints.extensions.some(extension => selected.name.toLowerCase().endsWith(extension)) || selected.size < 1 || selected.size > target.constraints.max_bytes)) { clearFile(); setError("请选择非空 TXT、MD、PDF、XLSX、DOCX 或照片（JPG、PNG、WebP、HEIC），且不超过 8 MiB。"); return; }
    setFile(selected); setError(""); setNotice(""); if (selected && !pointer) { setTitle(selected.name); setSourceLabel(current => current || (isPhotoFilename(selected.name) ? "本人拍摄或提供的照片" : "本人上传的文件")); }
  }
  async function submit() {
    if (disabled || lock.current || restoring || hidden || journalInvalid || !file || !target?.authorization.can_write || reading?.state === "committed") return;
    lock.current = true; setBusy(true); setError(""); setNotice(""); const own = lifecycle.current;
    setConfirmedHere(true);
    try {
      if (pointer) {
        const latest = await readUploadReceipt(api, scope, pointer);
        if (lifecycle.current !== own) return;
        setReading(latest);
        if (latest.state === "committed") { clearFile(); original.current = null; setNotice("已确认上次上传保存成功，没有再次上传。"); return; }
        if (latest.state === "abandoned") throw new Error("服务器已终止原上传准备，请先核对该记录。此处不会自动建立另一份请求。");
      }
      const intent = await createUploadIntent(file, { title, sourceLabel, visibility: "private" }, target, pointer ?? undefined);
      if (lifecycle.current !== own) return;
      original.current = intent; remember(intent.pointer);
      // The library also hashes and validates the request asynchronously. Gate the actual transport call.
      const scopedPost: PaiUploadApi = (path, body) => lifecycle.current === own ? uploadApi(path, body) : Promise.reject(new Error("上传上下文已切换，未继续发送。"));
      const result = await uploadOriginal(scopedPost, scope, intent);
      if (lifecycle.current !== own) return;
      setReading(result.reading); setHidden(false); clearFile();
      if (result.reading.state === "committed") { original.current = null; setNotice("原件已保存并确认；还没有随任何工作发送。"); }
      else if (result.reading.state === "not_observed" && [400, 413, 415, 422].includes(statusOf(result.postError) ?? 0)) {
        setNotice("这次上传已被拒绝，文件没有保存。可以重新选择文件。");
        setPointer(null); setReading(null); original.current = null; setTarget(null);
        try { localStorage.removeItem(storageKey); } catch { setWarning(memoryWarning); }
      } else { setNotice("没能确认上次上传是否成功。要重试的话，请重新选择同一个文件。"); if (result.postError) { setError(message(result.postError)); if (privateFailure(result.postError)) { setHidden(true); setTarget(null); setReading(null); } } }
    } catch (failure) {
      if (lifecycle.current === own) { setReading(null); clearFile(); if (privateFailure(failure)) { setHidden(true); setTarget(null); } setError(message(failure)); setNotice((failure as { postResponseReceived?: boolean }).postResponseReceived ? "上传已有响应，但暂时读不到保存结果。现在只查看结果，不会再上传。" : original.current ? "上次上传还没有结果；现在只查看结果，不会自动再上传。" : "还没有重新上传，请确认选的是同一个文件。"); }
    } finally { if (lifecycle.current === own) { lock.current = false; setBusy(false); } }
  }
  function nextFile() {
    if (busy || restoring || !reading || !["committed", "abandoned"].includes(reading.state)) return;
    try { localStorage.removeItem(storageKey); } catch { setWarning(memoryWarning); }
    setConfirmedHere(false);
    setPointer(null); setReading(null); original.current = null; clearFile(); setTitle(""); setSourceLabel(""); setTarget(null); setNotice("只是不再在本页查看这次上传，服务器上的原件和记录都保留。");
  }
  const visiblePointer = !hidden && !(reading?.state === "committed" && reading.original === null) ? pointer : null;
  const canChoose = !disabled && !busy && !restoring && !hidden && !journalInvalid && !!target?.authorization.can_write && reading?.state !== "committed" && reading?.state !== "abandoned";
  return <div className={styles.upload}>
    <Button type="button" size="sm" variant="ghost" disabled={disabled || restoring} aria-expanded={open} onClick={() => { setOpen(value => !value); if (!open && !target && !pointer) void loadTarget(); }}><UploadSimple size={13} aria-hidden="true" />{label}</Button>
    {(file || pointer) && !ready && <p className={styles.hint}>{reading?.state === "committed" ? "已保存，扫描与解析完成后才可携带。" : "文件上传待核对，尚未携带。"}{onSourceReady ? "" : "发送只使用“已登记来源”中手选的资料。"}</p>}
    {open && <section className={styles.panel} aria-label="上传新文件">
      <div className={styles.heading}><strong>上传新文件</strong><Button type="button" size="sm" variant="ghost" disabled={disabled || busy || restoring} onClick={() => void loadTarget()}>核对上传目标</Button></div>
      <p className={styles.hint}>归属：{productId ? "当前选择的型号" : "当前品类资料根"}。仅本人可见。{proposalId && `文件先保留在${productId ? "型号" : "品类"}资料中；立项书客户输入需另行挂接。`}</p>
      <p className={styles.hint}>支持 TXT、MD、PDF、XLSX、DOCX 和照片（JPG、PNG、WebP、HEIC），非空且不超过 8 MiB；照片只登记原件，不识别图中文字。上传不启动工作，不会自动确认需求或作为工作依据。</p>
      {restoring && <p role="status">正在查看上次上传的结果…</p>}{busy && <p role="status">正在核对上传请求…</p>}{error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}{warning && <p role="status" className={styles.warning}>{warning}</p>}
      {hidden ? <p className={styles.hint}>你现在读不到这个范围，文件资料已隐藏。请回到原来的页面查看上传结果。</p> : <>
        {target && <details className={styles.details}><summary>上传归属标识</summary><p>品类 {categoryId}</p><p>{target.target.kind === "product" ? "型号" : "品类资料"} {target.target.id} · v{target.target.revision}</p>{proposalId && <p>立项书 {proposalId}（未自动挂接文件）</p>}</details>}
        {target && <p className={styles.hint}>{target.authorization.can_write ? `已核对上传目标版本 v${target.target.revision}；保存时仍由服务器核对权限。` : "当前范围只有读取权限，不能上传新文件。"}</p>}
        {visiblePointer && <details className={styles.details}><summary>原上传请求 · 固定文件与范围</summary><p>{visiblePointer.metadata.filename} · {visiblePointer.metadata.title}</p><p>来源说明：{visiblePointer.metadata.source_label}</p><p>原目标：{visiblePointer.target.kind === "product" ? "型号" : "品类根"} {visiblePointer.target.id} · v{visiblePointer.metadata.expected_revision}</p><p>可见性：仅本人</p><p>请求 {visiblePointer.request_key}</p><p>文件 SHA256 {visiblePointer.file.content_hash}</p><p>请求摘要 {visiblePointer.request_digest}</p></details>}
        {reading && <UploadReading value={reading} carried={!!onSourceReady && !!ready && confirmedHere} />}
        {!journalInvalid && reading?.state !== "committed" && reading?.state !== "abandoned" && <>
          <div className={styles.drop} onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); event.stopPropagation(); if (event.dataTransfer.files.length !== 1) { setError("请一次选择一份文件。"); return; } choose(event.dataTransfer.files[0]); }}>
            <label>拖入文件，或选择{pointer ? "原文件（须为相同字节）" : "文件"}<input ref={input} type="file" accept={UPLOAD_ACCEPT} disabled={!canChoose} onChange={event => choose(event.target.files?.[0] ?? null)} /></label>
            {file && <p className={styles.hint}>待核对：{file.name} · {file.size} 字节，尚未携带。</p>}
          </div>
          {!pointer && <div className={styles.fields}><label>资料标题<input value={title} disabled={!canChoose} onChange={event => setTitle(event.target.value)} /></label><label>来源说明<input value={sourceLabel} disabled={!canChoose} onChange={event => setSourceLabel(event.target.value)} placeholder="例如：本人提供的客户规格原件" /></label></div>}
          <div className={styles.actions}><Button type="button" size="sm" disabled={!canChoose || !file || !pointer && (!title.trim() || !sourceLabel.trim())} onClick={() => void submit()}>{pointer ? "核对并重试原上传" : "本人确认上传"}</Button>{file && <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => { clearFile(); setNotice("本次不携带此文件；已有原上传请求如有仍保留核对。"); }}>本次不携带此文件</Button>}</div>
        </>}
      </>}
      {pointer && !ready && <Button type="button" size="sm" variant="outline" disabled={disabled || busy || restoring} onClick={() => void inspect()}>核对原上传记录</Button>}
      {!hidden && reading && ["committed", "abandoned"].includes(reading.state) && <Button type="button" size="sm" variant="ghost" disabled={disabled || busy} onClick={nextFile}>上传另一份文件</Button>}
      {!onSourceReady && <p className={styles.hint}>上传中的文件尚未携带；你仍可发送新工作，发送只使用已登记来源中手选的资料。</p>}
    </section>}
  </div>;
}
