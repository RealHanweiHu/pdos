"use client";

/* D394 / P64 thread confirmation cards and D395 “交给小Pai 处理”. Every card is the server's
   projection for this reader; confirming previews and saves the frozen command as the reader. */
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { browserApi } from "@/lib/browser-api";
import type { DiscussionScope } from "@/lib/discussions";
import type { DomainCommand } from "@/lib/domain-candidate";
import { cardFor, confirmCard, delegateTask, mayDelegate, parseThreadCards, previewCard, revertCommand, threadCardsPath, type ThreadCard, type ThreadCards as Cards } from "./lib/thread-cards";
import styles from "./discussion.module.css";

type Api = typeof browserApi;
const failureText = (failure: unknown) => failure instanceof Error && failure.message && !/^(Failed to fetch|Load failed)$/.test(failure.message) ? failure.message : "连接中断，请稍后重试。";

function CardRow({ api, scope, card, onDone }: { api: Api; scope: DiscussionScope; card: ThreadCard; onDone: () => void }) {
  const [previewed, setPreviewed] = useState<DomainCommand | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const check = async () => { setBusy(true); setError(""); try { setPreviewed((await previewCard(api, scope, card)).command); } catch (failure) { setError(failureText(failure)); } finally { setBusy(false); } };
  const confirm = async () => { if (!previewed) return; setBusy(true); setError(""); try { await confirmCard(api, scope, card, previewed); setPreviewed(null); onDone(); } catch (failure) { setError(failureText(failure)); } finally { setBusy(false); } };
  return <li className={styles.agentNote} data-state={card.state}>
    <span><b>{card.label}</b>{card.title && card.title !== card.label ? ` · ${card.title}` : ""}</span>
    <span className={styles.meta}> · {cardFor(card)}</span>
    {card.can_confirm && <span className={styles.row}>
      {previewed
        ? <><Button size="xs" disabled={busy} onClick={() => void confirm()}>确认办理</Button><Button size="xs" variant="ghost" disabled={busy} onClick={() => setPreviewed(null)}>取消</Button><span className={styles.meta}>按你本人的当前权限办理，记录里会同时写明发起人和你。</span></>
        : <Button size="xs" variant="outline" disabled={busy} onClick={() => void check()}>核对后确认…</Button>}
    </span>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
  </li>;
}

/** The cards of one thread request, read when its run has ended (and re-read after each action). */
export function ThreadCards({ api, scope, threadId, requestId }: { api: Api; scope: DiscussionScope; threadId: string; requestId: string }) {
  const [cards, setCards] = useState<Cards | null>(null), [error, setError] = useState(""), [attempt, setAttempt] = useState(0);
  const [revert, setRevert] = useState<DomainCommand | null>(null), [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    api<unknown>(threadCardsPath(scope, threadId, requestId)).then(value => { if (live) { setCards(parseThreadCards(value, requestId)); setError(""); } })
      .catch(failure => { if (live) setError(failureText(failure)); });
    return () => { live = false; };
  }, [api, scope, threadId, requestId, attempt]);
  const reload = useCallback(() => setAttempt(value => value + 1), []);
  const previewRevert = async () => {
    if (!cards) return; setBusy(true); setError("");
    try { const result = await api<{ command: DomainCommand }>(`v1/categories/${scope.categoryId}/commands/preview`, revertCommand(cards, scope.categoryId)); if (!result?.command?.payload?.confirmation_token) throw new Error("撤回预览未完整取得，请重试。"); setRevert(result.command); }
    catch (failure) { setError(failureText(failure)); } finally { setBusy(false); }
  };
  const confirmRevert = async () => {
    if (!revert) return; setBusy(true); setError("");
    try { await api(`v1/categories/${scope.categoryId}/commands`, revert); setRevert(null); reload(); }
    catch (failure) { setError(failureText(failure)); } finally { setBusy(false); }
  };
  if (error && !cards) return <p role="alert" className={styles.error}>{error}</p>;
  if (!cards || (!cards.items.length && !cards.t0_receipts.length && !cards.hidden_count && cards.covered)) return null;
  return <div className={styles.agentReply} aria-label="小Pai 准备的确认卡">
    {!cards.covered && <p className={styles.meta}>这次运行读取的部分来源你没有权限查看，相关确认卡不向你显示。</p>}
    {!!cards.items.length && <ul>{cards.items.map(card => <CardRow key={card.event_id} api={api} scope={scope} card={card} onDone={reload}/>)}</ul>}
    {!!cards.hidden_count && cards.covered && <p className={styles.meta}>另有 {cards.hidden_count} 张卡引用了你看不到的来源，不向你显示。</p>}
    {!!cards.t0_receipts.length && <p className={styles.meta}>小Pai 已自动办理：{cards.t0_receipts.map(item => item.label).join("、")}{cards.t0_more ? " 等" : ""}{cards.reverted ? "（已撤回）" : ""}</p>}
    {cards.can_revert && <div className={styles.row}>
      {revert
        ? <><Button size="xs" variant="outline" disabled={busy} onClick={() => void confirmRevert()}>确认撤回</Button><Button size="xs" variant="ghost" disabled={busy} onClick={() => setRevert(null)}>取消</Button><span className={styles.meta}>撤回这次运行的自动写入，原来的记录保留为历史。</span></>
        : <Button size="xs" variant="ghost" disabled={busy} onClick={() => void previewRevert()}>撤回自动办理…</Button>}
    </div>}
    {cards.items.some(card => card.state === "pending") && <p className={styles.meta}>{cards.note}</p>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
  </div>;
}

/** D395: the task owner hands an open task to 小Pai; the result comes back to these comments. */
export function DelegateToPai({ api, scope, task, principalId, onDelegated }: {
  api: Api; scope: DiscussionScope; task: { id: string; revision: number; owner_id: string; state: string }; principalId: string; onDelegated: () => void;
}) {
  const [open, setOpen] = useState(false), [text, setText] = useState(""), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const key = useRef<string | null>(null);
  if (!mayDelegate(task, principalId)) return null;
  const send = async () => {
    setBusy(true); setError(""); key.current ??= crypto.randomUUID();
    try { await delegateTask(api, scope, task, text, key.current); key.current = null; setOpen(false); setText(""); onDelegated(); }
    catch (failure) { setError(failureText(failure)); } finally { setBusy(false); }
  };
  return <div className={styles.row} aria-label="交给小Pai 处理">
    {open ? <>
      <input aria-label="给小Pai 的补充说明" placeholder="补充说明（可不填）" value={text} maxLength={1000} onChange={event => setText(event.target.value)}/>
      <Button size="xs" disabled={busy} onClick={() => void send()}>交给小Pai</Button>
      <Button size="xs" variant="ghost" disabled={busy} onClick={() => setOpen(false)}>取消</Button>
      <span className={styles.meta}>你仍是负责人；小Pai 按你的权限推进，需要确认的事会在这里出卡；须本人签批的决定，小Pai 只准备材料。</span>
    </> : <Button size="xs" variant="outline" onClick={() => setOpen(true)}>交给小Pai 处理…</Button>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
  </div>;
}
