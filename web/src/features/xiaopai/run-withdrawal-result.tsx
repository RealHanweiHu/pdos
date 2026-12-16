export type WithdrawalResult = {
  receipt_id?: string;
  npi_changes?: { kind: string; id: string; revision?: number; receipt_id?: string; state: string; restored_plan_id?: string | null }[];
  retained_items?: { receipt_id: string; operation: string; subject_id?: string; reason: string }[];
  /** P282: public web snapshots a whole-run undo keeps as immutable public references. */
  kept_public_snapshots?: KeptSnapshot[];
};
export type KeptSnapshot = { receipt_id: string; snapshot_id: string; reason_code: string; reason: string };

function KeptSnapshots({ items, preview, receiptId }: { items: KeptSnapshot[]; preview: boolean; receiptId?: string }) {
  return <section className="space-y-2 rounded-lg border p-3" aria-label={preview ? "将保留的公开网页快照" : "保留的公开网页快照"}>
    <h3 className="font-medium">{preview ? "将保留的公开网页快照" : "保留的公开网页快照"}</h3>
    <p>共 {items.length} 份。</p>
    <p className="subtle">{items[0].reason}</p>
    {!preview && receiptId && <p className="subtle break-all">撤回记录 {receiptId}</p>}
  </section>;
}

export function RunWithdrawalResult({ value, preview = false }: { value?: WithdrawalResult | null; preview?: boolean }) {
  const keptItems = value?.kept_public_snapshots;
  if (!value?.npi_changes) return keptItems?.length ? <KeptSnapshots items={keptItems} preview={preview} receiptId={value?.receipt_id} /> : null;
  const kept = keptItems?.length ? <KeptSnapshots items={keptItems} preview={preview} /> : null;
  const labels: Record<string, string> = { task: "任务已取消", plan: "计划已撤回", stage_setup: "阶段设置已撤回" };
  return <section className="space-y-3 rounded-lg border p-3" aria-label={preview ? "拟保留结果" : "实际撤回结果"}>
    <h3 className="font-medium">{preview ? "将保留的结果" : "实际撤回结果"}</h3>
    <p className="subtle">{preview ? "本次拟保留" : `已办理 ${value.npi_changes.length} 项，保留`} {value.retained_items?.length ?? 0} 条原来的结果。</p>
    {value.npi_changes.map(change => <div key={`${change.kind}:${change.id}`} className="space-y-1 text-sm">
      <p>{labels[change.kind] ?? change.state}</p>
      <p className="break-all text-muted-foreground">{change.id}{change.revision ? ` · v${change.revision}` : ""}</p>
      {change.receipt_id && <p className="break-all text-muted-foreground">记录 {change.receipt_id}</p>}
    </div>)}
    {!!value.retained_items?.length && <details><summary className="cursor-pointer">保留结果及原因</summary>
      <ul className="mt-3 space-y-2">{value.retained_items.map(item => <li key={item.receipt_id} className="text-sm">
        <p>{item.reason}</p><p className="break-all text-muted-foreground">{item.operation} · {item.receipt_id}</p>
      </li>)}</ul>
    </details>}
    {value.receipt_id && <p className="subtle break-all">撤回记录 {value.receipt_id}</p>}
    {kept}
  </section>;
}
