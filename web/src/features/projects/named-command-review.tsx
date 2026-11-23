"use client";
// D47 shared review card: shows the server's fixed preview before a T1 confirmation
// or a T2 named decision. The page submits the prepared command unchanged.
import type { ReactNode } from "react";
import { SealCheck, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { reviewEffect, type PreparedCommand } from "@/lib/named-command";

type Props = { prepared: PreparedCommand; busy: boolean; onConfirm: () => void; onCancel: () => void; children?: ReactNode };

export function NamedCommandReview({ prepared, busy, onConfirm, onCancel, children }: Props) {
  const effect = reviewEffect(prepared.review);
  const named = prepared.tier === "T2";
  return <div role="group" aria-label={named ? "本人签字确认" : "确认"} className="space-y-2 rounded-lg border border-primary/40 bg-muted/30 p-3 text-sm">
    <p className="font-medium">{named ? "需要你本人签字确认" : "请确认"}</p>
    {children}
    {effect && <p className="subtle text-xs [overflow-wrap:anywhere]">{effect}</p>}
    {prepared.expires_at && <p className="subtle text-xs">请在 {new Date(prepared.expires_at).toLocaleTimeString("zh-CN", { hour12: false })} 前确认</p>}
    <div className="flex flex-wrap gap-2">
      <Button size="sm" disabled={busy} onClick={onConfirm}><SealCheck aria-hidden />{named ? "签字确认" : "确认"}</Button>
      <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel}><X aria-hidden />取消</Button>
    </div>
  </div>;
}
