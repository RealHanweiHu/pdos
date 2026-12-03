"use client";

import { formatMoment } from "@/lib/format-time";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Copy, LinkSimple, UserPlus } from "@phosphor-icons/react";
import { browserApi } from "@/lib/browser-api";
import { Button } from "@/components/ui/button";
import { OverflowMenu } from "@/components/ui/overflow-menu";
import styles from "./accounts.module.css";

export type InviteRole = "member_read" | "member_write" | "product_manager";
export type Account = {
  principal_id: string; name: string; login_name: string | null;
  status: "active" | "invited" | "link_expired" | "deactivated" | "no_sign_in";
  active: boolean; administrator: boolean; self: boolean; password_set: boolean;
  has_active_budget?: boolean;
  pending_link: { purpose: "invite" | "reset"; expires_at: string } | null;
  active_sessions: number; last_sign_in_at: string | null;
};
export type GrantableCategory = { id: string; name: string };
export type WorkspaceInvite = {
  id: string; label: string; role: InviteRole;
  category_ids: string[]; category_names: string[];
  max_uses: number; used_count: number; remaining_uses: number;
  status: "active" | "revoked" | "expired" | "exhausted";
  expires_at: string; revoked_at: string | null; created_at: string;
};
type DefaultBudget = { limit_micro_usd: number; call_limit: number; input_token_limit: number; output_token_limit: number };
type AccountsResponse = {
  items: Account[];
  grantable_categories?: GrantableCategory[];
  workspace_invites?: WorkspaceInvite[];
  default_budget?: DefaultBudget;
};
type Link = { token: string; purpose: "invite" | "reset"; expires_at: string };
type Result = { account: Account; link?: Link; sessions_revoked?: number; handover_cards?: number; granted_category_ids?: string[]; default_budget_provisioned?: boolean };
type WorkspaceInviteCreateResult = { invite: WorkspaceInvite; token: string };
type Api = <T>(path: string, body?: unknown) => Promise<T>;
type Action = "invitation" | "password-reset" | "deactivate" | "reactivate" | "sessions/revoke" | "administrator";

export const statusLabel: Record<Account["status"], string> = { active: "启用", invited: "待设置密码", link_expired: "链接已过期", deactivated: "已停用", no_sign_in: "无登录账户" };
const inviteStatusLabel: Record<WorkspaceInvite["status"], string> = { active: "生效中", revoked: "已撤销", expired: "已过期", exhausted: "名额已满" };
const roleLabel: Record<InviteRole, string> = { member_read: "只读成员", member_write: "可编辑成员", product_manager: "产品管理" };
const time = (value: string | null) => value ? formatMoment(value) : "—";
const usd = (micro: number) => `$${(micro / 1_000_000).toFixed(2)}`;
const confirmText: Partial<Record<Action, string>> = {
  deactivate: "停用后，此账户的全部会话和未用链接立即失效。",
  "password-reset": "旧密码和此账户的全部会话立即失效，并生成新的重设链接。",
  "sessions/revoke": "此账户在所有设备上立即下线。",
};

/** Settings → 账户与邀请 for tenant administrators (D214/D86/D192/P227). Rules are enforced by the API. */
export function AccountManagement({ api = browserApi }: { api?: Api }) {
  const [items, setItems] = useState<Account[] | null>(null);
  const [categories, setCategories] = useState<GrantableCategory[]>([]);
  const [invites, setInvites] = useState<WorkspaceInvite[]>([]);
  const [defaultBudget, setDefaultBudget] = useState<DefaultBudget | null>(null);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [link, setLink] = useState<{ name: string; url: string; purpose: string; expires: string; shareText?: string } | null>(null);
  const [busy, setBusy] = useState(""), [confirming, setConfirming] = useState<{ id: string; action: Action } | null>(null);
  const [openForm, setOpenForm] = useState<"none" | "create" | "invite">("none");

  const [form, setForm] = useState<{ display_name: string; login_name: string; role: InviteRole; category_ids: string[]; provision_default_budget: boolean }>({
    display_name: "", login_name: "", role: "product_manager", category_ids: [], provision_default_budget: true,
  });
  const [inviteForm, setInviteForm] = useState<{ label: string; role: InviteRole; category_ids: string[]; max_uses: string; expires_in_hours: string }>({
    label: "", role: "product_manager", category_ids: [], max_uses: "10", expires_in_hours: "72",
  });
  const linkInput = useRef<HTMLInputElement>(null);

  const read = useCallback(async () => {
    try {
      const data = await api<AccountsResponse>("v1/accounts");
      setItems(data.items);
      const nextCats = data.grantable_categories ?? [];
      setCategories(nextCats);
      setInvites(data.workspace_invites ?? []);
      setDefaultBudget(data.default_budget ?? null);
      if (nextCats.length === 1) {
        const onlyId = nextCats[0].id;
        setForm(old => old.category_ids.length ? old : { ...old, category_ids: [onlyId] });
        setInviteForm(old => old.category_ids.length ? old : { ...old, category_ids: [onlyId] });
      }
      setError("");
    } catch (failure) { setError((failure as Error).message); }
  }, [api]);

  useEffect(() => { void Promise.resolve().then(read); }, [read]);

  function merge(account: Account) { setItems(old => old && (old.some(item => item.principal_id === account.principal_id) ? old.map(item => item.principal_id === account.principal_id ? account : item) : [...old, account])); }
  function showLink(account: Account, value: Link) {
    // The token is shown once; the server keeps only its hash.
    const url = `${window.location.origin}/invite#${value.token}`;
    setLink({ name: account.name, url, purpose: value.purpose === "reset" ? "重设密码链接" : "邀请链接", expires: time(value.expires_at) });
    requestAnimationFrame(() => linkInput.current?.select());
  }
  function toggleCategory(list: string[], id: string): string[] {
    return list.includes(id) ? list.filter(item => item !== id) : [...list, id];
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy("create"); setError(""); setNotice(""); setLink(null);
    try {
      const result = await api<Result>("v1/accounts", {
        display_name: form.display_name.trim(),
        login_name: form.login_name.trim(),
        role: form.role,
        category_ids: form.category_ids,
        provision_default_budget: form.provision_default_budget,
      });
      merge(result.account);
      if (result.link) showLink(result.account, result.link);
      setForm(old => ({ ...old, display_name: "", login_name: "" }));
    } catch (failure) { setError((failure as Error).message); }
    finally { setBusy(""); }
  }

  async function createInvite(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy("invite"); setError(""); setNotice(""); setLink(null);
    try {
      const result = await api<WorkspaceInviteCreateResult>("v1/accounts/workspace-invites", {
        label: inviteForm.label.trim(),
        role: inviteForm.role,
        category_ids: inviteForm.category_ids,
        max_uses: Number(inviteForm.max_uses) || 10,
        expires_in_hours: Number(inviteForm.expires_in_hours) || 72,
      });
      setInvites(old => [result.invite, ...old]);
      const url = `${window.location.origin}/register#join=${result.token}`;
      const expires = time(result.invite.expires_at);
      setLink({
        name: result.invite.label,
        url,
        purpose: `团队自助注册链接（可用 ${result.invite.max_uses} 人）`,
        expires,
        shareText: `邀请你加入 PDOS 工作区（${result.invite.label}），打开链接自助注册即可进入：${url}（有效至 ${expires}，限 ${result.invite.max_uses} 人）`,
      });
      requestAnimationFrame(() => linkInput.current?.select());
      setInviteForm(old => ({ ...old, label: "" }));
    } catch (failure) { setError((failure as Error).message); }
    finally { setBusy(""); }
  }

  async function revokeInvite(invite: WorkspaceInvite) {
    if (busy) return;
    setBusy(`revoke:${invite.id}`); setError(""); setNotice("");
    try {
      const result = await api<{ invite: WorkspaceInvite }>(`v1/accounts/workspace-invites/${invite.id}/revoke`, {});
      setInvites(old => old.map(item => item.id === result.invite.id ? result.invite : item));
      setNotice(`已撤销团队邀请“${invite.label}”。`);
    } catch (failure) { setError((failure as Error).message); void read(); }
    finally { setBusy(""); }
  }

  async function act(account: Account, action: Action, body: unknown = {}) {
    if (busy) return;
    setBusy(account.principal_id); setError(""); setNotice(""); setConfirming(null);
    if (action !== "invitation" && action !== "password-reset") setLink(null);
    try {
      const result = await api<Result>(`v1/accounts/${account.principal_id}/${action}`, body);
      merge(result.account);
      if (result.link) showLink(result.account, result.link);
      if (typeof result.sessions_revoked === "number" && action !== "password-reset") setNotice(`${result.account.name}：已结束 ${result.sessions_revoked} 个会话。${result.handover_cards ? `已通知 ${result.handover_cards} 个项目的负责人处理待接事项。` : ""}`);
    } catch (failure) { setError((failure as Error).message); void read(); }
    finally { setBusy(""); }
  }

  function ask(account: Account, action: Action) { if (confirmText[action]) setConfirming({ id: account.principal_id, action }); else void act(account, action); }
  async function copy(text?: string) {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(text ?? link.url);
      setNotice(text ? "邀请文案已复制，可直接发给团队成员。" : "链接已复制。请通过钉钉或私聊发给目标成员。");
    } catch { linkInput.current?.select(); setNotice("无法自动复制，请手动复制已选中的链接。"); }
  }

  const budgetHint = defaultBudget ? `${usd(defaultBudget.limit_micro_usd)} / ${defaultBudget.call_limit} 次调用` : "$5.00 / 500 次调用";

  return <section className={styles.section} aria-label="账户与邀请">
    <div className={styles.head}>
      <div>
        <h2>账户与邀请</h2>
        <details className="mt-1 text-xs text-muted-foreground"><summary className="cursor-pointer hover:text-foreground">权限与安全说明</summary><p className="mt-1.5">可一步开通个人账户或生成团队自助注册链接；停用账户或重置密码会让对方立刻下线，工作区至少保留一位管理员。</p></details>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" variant={openForm === "create" ? "outline" : "default"} onClick={() => setOpenForm(old => old === "create" ? "none" : "create")}><UserPlus/>{openForm === "create" ? "收起开户表单" : "邀请成员"}</Button>
        <Button type="button" size="sm" variant="outline" onClick={() => setOpenForm(old => old === "invite" ? "none" : "invite")}><LinkSimple/>{openForm === "invite" ? "收起团队链接" : "生成团队链接"}</Button>
      </div>
    </div>

    {link && <div className={styles.link} role="status">
      <p>已为 <strong>{link.name}</strong> 生成{link.purpose}，有效至 {link.expires}。链接只显示这一次，请立即复制保存。</p>
      <div className={styles.linkRow}>
        <input ref={linkInput} readOnly value={link.url} aria-label={link.purpose} data-account-link onFocus={event => event.currentTarget.select()}/>
        <Button type="button" variant="outline" onClick={() => void copy()}><Copy/>复制链接</Button>
        {link.shareText && <Button type="button" variant="outline" onClick={() => void copy(link.shareText)}>复制邀请文案</Button>}
        <Button type="button" variant="ghost" onClick={() => setLink(null)}>关闭</Button>
      </div>
    </div>}
    {error && <p role="alert" className={styles.alert}>{error}</p>}
    {notice && <p role="status" className={styles.notice}>{notice}</p>}

    {openForm === "create" && <form className={styles.panel} onSubmit={create} aria-label="新建账户">
      <div className={styles.panelHead}>
        <h3>开通个人账户</h3>
        <p>生成 72 小时单次邀请链接，可同时配好品类权限与默认小Pai 预算（{budgetHint}）。</p>
      </div>
      <div className={styles.create}>
        <label>姓名<input required maxLength={160} value={form.display_name} onChange={event => setForm(old => ({ ...old, display_name: event.target.value }))} placeholder="例如：王工"/></label>
        <label>登录名<input required maxLength={64} autoCapitalize="none" spellCheck={false} value={form.login_name} onChange={event => setForm(old => ({ ...old, login_name: event.target.value }))} placeholder="小写字母、数字或 . _ -"/></label>
        <label>品类权限<select value={form.role} onChange={event => setForm(old => ({ ...old, role: event.target.value as InviteRole }))}>
          <option value="member_write">可编辑成员</option>
          <option value="member_read">只读成员</option>
          <option value="product_manager">产品管理</option>
        </select></label>
        <Button type="submit" disabled={Boolean(busy) || !form.display_name.trim() || !form.login_name.trim()}><UserPlus/>{busy === "create" ? "正在创建…" : "新建并生成邀请"}</Button>
      </div>
      <div className={styles.optionRow}>
        <label className={styles.checkLabel}><input type="checkbox" checked={form.provision_default_budget} onChange={event => setForm(old => ({ ...old, provision_default_budget: event.target.checked }))}/>自动开通默认小Pai 预算（{budgetHint}）</label>
        {categories.length > 0 && <>
          <span className={styles.optionTitle}>预设品类：</span>
          {categories.map(category => <label key={category.id} className={styles.checkLabel}>
            <input type="checkbox" checked={form.category_ids.includes(category.id)} onChange={() => setForm(old => ({ ...old, category_ids: toggleCategory(old.category_ids, category.id) }))}/>
            {category.name}
          </label>)}
        </>}
      </div>
    </form>}

    {(openForm === "invite" || invites.length > 0) && <section className={styles.panel} aria-label="团队自助注册邀请">
      {openForm === "invite" && <>
      <div className={styles.panelHead}>
        <h3>团队自助注册链接</h3>
        <p>分享限次链接，新成员自行注册并自动获得预设品类与默认小Pai 预算。</p>
      </div>
      <form onSubmit={createInvite} className="grid gap-3">
        <div className={styles.inviteGrid}>
          <label>邀请说明<input required maxLength={120} value={inviteForm.label} onChange={event => setInviteForm(old => ({ ...old, label: event.target.value }))} placeholder="例如：研发部新成员入驻"/></label>
          <label>成员权限<select value={inviteForm.role} onChange={event => setInviteForm(old => ({ ...old, role: event.target.value as InviteRole }))}>
            <option value="member_write">可编辑成员</option>
            <option value="member_read">只读成员</option>
            <option value="product_manager">产品管理</option>
          </select></label>
          <label>可用人数<input type="number" min={1} max={200} required value={inviteForm.max_uses} onChange={event => setInviteForm(old => ({ ...old, max_uses: event.target.value }))}/></label>
          <label>有效期<select value={inviteForm.expires_in_hours} onChange={event => setInviteForm(old => ({ ...old, expires_in_hours: event.target.value }))}>
            <option value="24">24 小时</option>
            <option value="72">72 小时</option>
            <option value="168">7 天</option>
          </select></label>
          <Button type="submit" disabled={Boolean(busy) || !inviteForm.label.trim()}><LinkSimple/>{busy === "invite" ? "正在生成…" : "生成团队链接"}</Button>
        </div>
        {categories.length > 0 && <div className={styles.optionRow}>
          <span className={styles.optionTitle}>入驻自动授予品类：</span>
          {categories.map(category => <label key={category.id} className={styles.checkLabel}>
            <input type="checkbox" checked={inviteForm.category_ids.includes(category.id)} onChange={() => setInviteForm(old => ({ ...old, category_ids: toggleCategory(old.category_ids, category.id) }))}/>
            {category.name}
          </label>)}
        </div>}
      </form>
      </>}
      {invites.length > 0 && <details open={openForm === "invite" || undefined}>
        <summary className="cursor-pointer text-sm font-medium">已生成的团队邀请链接（{invites.length}）</summary>
        <div className={`${styles.tableWrap} mt-3`}><table className={styles.table}>
        <thead><tr><th>邀请说明</th><th>角色</th><th>预设品类</th><th>使用情况</th><th>状态</th><th>有效至</th><th><span className="sr-only">操作</span></th></tr></thead>
        <tbody>{invites.map(item => <tr key={item.id}>
          <td className={styles.name}>{item.label}</td>
          <td>{roleLabel[item.role]}</td>
          <td className={styles.wrapCell}>{item.category_names.length ? item.category_names.join("、") : "未预设"}</td>
          <td>{item.used_count} / {item.max_uses}</td>
          <td><span className={styles.badge} data-status={item.status}>{inviteStatusLabel[item.status]}</span></td>
          <td>{time(item.expires_at)}</td>
          <td><div className={styles.actions}>{item.status === "active" && <Button size="sm" variant="ghost" className="text-destructive" disabled={Boolean(busy)} onClick={() => void revokeInvite(item)}>撤销</Button>}</div></td>
        </tr>)}</tbody>
      </table></div>
      </details>}
    </section>}

    {!items ? !error && <p role="status" className={styles.notice}>正在读取账户…</p> : <div className={styles.tableWrap}><table className={styles.table}>
      <thead><tr><th>成员</th><th>登录名</th><th>状态</th><th>角色</th><th>小Pai 预算</th><th>在线会话</th><th>最近登录</th><th><span className="sr-only">操作</span></th></tr></thead>
      <tbody>{items.map(account => {
        const open = confirming?.id === account.principal_id ? confirming.action : null;
        const working = busy === account.principal_id;
        return <tr key={account.principal_id} data-account={account.login_name ?? account.principal_id}>
          <td><span className={styles.name}>{account.name}</span>{account.self && <span className={styles.you}>（你）</span>}</td>
          <td className={styles.login}>{account.login_name ?? "—"}</td>
          <td><span className={styles.badge} data-status={account.status}>{statusLabel[account.status]}</span>{account.pending_link && <span className={styles.you}>链接至 {time(account.pending_link.expires_at)}</span>}</td>
          <td>{account.administrator ? "管理员" : "成员"}</td>
          <td>{account.has_active_budget ? <span className={styles.badge} data-status="active">已开通</span> : <span className={styles.badge}>未配置</span>}</td>
          <td>{account.active_sessions}</td>
          <td>{time(account.last_sign_in_at)}</td>
          <td>{open ? <div className={styles.confirm}><span>{confirmText[open]}</span><Button size="sm" variant="destructive" disabled={working} onClick={() => void act(account, open)}>确认</Button><Button size="sm" variant="ghost" onClick={() => setConfirming(null)}>取消</Button></div>
            : <div className={styles.actions}><OverflowMenu label={`${account.name} 的账户操作`}>
              {account.login_name && account.active && !account.password_set && <Button size="sm" variant="ghost" disabled={working} onClick={() => ask(account, "invitation")}>重发邀请</Button>}
              {account.login_name && account.active && account.password_set && <Button size="sm" variant="ghost" disabled={working} onClick={() => ask(account, "password-reset")}>重置密码</Button>}
              {account.active_sessions > 0 && <Button size="sm" variant="ghost" disabled={working} onClick={() => ask(account, "sessions/revoke")}>强制下线</Button>}
              {!account.self && account.active && <Button size="sm" variant="ghost" disabled={working} onClick={() => void act(account, "administrator", { administrator: !account.administrator })}>{account.administrator ? "取消管理员" : "设为管理员"}</Button>}
              {!account.self && (account.active ? <Button size="sm" variant="ghost" className="text-destructive" disabled={working} onClick={() => ask(account, "deactivate")}>停用</Button> : <Button size="sm" variant="ghost" disabled={working} onClick={() => ask(account, "reactivate")}>启用</Button>)}
            </OverflowMenu></div>}</td>
        </tr>;
      })}</tbody>
    </table></div>}
  </section>;
}
