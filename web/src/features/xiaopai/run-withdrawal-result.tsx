export type WithdrawalResult = {
  receipt_id?: string;
  npi_changes?: { kind: string; id: string; revision?: number; receipt_id?: string; state: string; restored_plan_id?: string | null }[];
  retained_items?: { receipt_id: string; operation: string; subject_id?: string; reason: string }[];
};

export function RunWithdrawalResult({ value, preview = false }: { value?: WithdrawalResult | null; preview?: boolean }) {
  if (!value?.npi_changes) return null;
  const labels: Record<string, string> = { task: "任务已取消", plan: "计划已撤回", stage_setup: "阶段设置已撤回" };
  return <section className="space-y-3 rounded-lg border p-3" aria-label={preview ? "拟保留结果" : "实际撤回结果"}>
    <h3 className="font-medium">{preview ? "将保留的结果" : "实际撤回结果"}</h3>
    <p className="subtle">{preview ? "本次拟保留" : `已办理 ${value.npi_changes.length} 项，保留`} {value.retained_items?.length ?? 0} 条原回执结果。</p>
    {value.npi_changes.map(change => <div key={`${change.kind}:${change.id}`} className="space-y-1 text-sm">
      <p>{labels[change.kind] ?? change.state}</p>
      <p className="break-all text-muted-foreground">{change.id}{change.revision ? ` · v${change.revision}` : ""}</p>
      {change.receipt_id && <p className="break-all text-muted-foreground">回执 {change.receipt_id}</p>}
    </div>)}
    {!!value.retained_items?.length && <details><summary className="cursor-pointer">保留结果及原因</summary>
      <ul className="mt-3 space-y-2">{value.retained_items.map(item => <li key={item.receipt_id} className="text-sm">
        <p>{item.reason}</p><p className="break-all text-muted-foreground">{item.operation} · {item.receipt_id}</p>
      </li>)}</ul>
    </details>}
    {value.receipt_id && <p className="subtle break-all">撤回回执 {value.receipt_id}</p>}
  </section>;
}
