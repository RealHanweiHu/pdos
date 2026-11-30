"use client";

import { formatMoment } from "@/lib/format-time";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Eye, EyeSlash } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { AccountFrame, accountStyles as styles, postJson } from "./account-frame";

type Mode = "workspace" | "join";
type InviteRole = "member_read" | "member_write" | "product_manager";
type WorkspaceInvitePreview = {
  label: string;
  role: InviteRole;
  category_names: string[];
  expires_at: string;
  remaining_uses: number;
};

const MIN = 10;
const LOGIN_PATTERN = /^[a-z0-9][a-z0-9._-]{2,63}$/;
const ROLE_LABEL: Record<InviteRole, string> = {
  member_read: "只读成员",
  member_write: "可编辑成员",
  product_manager: "品类产品管理",
};

function extractInviteToken(raw: string): string {
  const trimmed = raw.trim();
  const hashIndex = trimmed.indexOf("#join=");
  if (hashIndex >= 0) return trimmed.slice(hashIndex + 6).trim();
  if (trimmed.startsWith("join=")) return trimmed.slice(5).trim();
  return trimmed;
}

/**
 * Cloud multi-tenant self-registration (P227):
 * - Create a brand-new isolated workspace (first admin + initial category + default Xiaopai budget)
 * - Or join an existing workspace via a shareable team invite link (/register#join=<token>) or code.
 */
export function RegisterPage() {
  const initialToken = useRef("");
  const [mode, setMode] = useState<Mode>("workspace");
  const [selfRegEnabled, setSelfRegEnabled] = useState(true);
  const [configLoaded, setConfigLoaded] = useState(false);

  const [workspaceName, setWorkspaceName] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [loginName, setLoginName] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  const [inviteInput, setInviteInput] = useState("");
  const [verifiedToken, setVerifiedToken] = useState("");
  const [invite, setInvite] = useState<WorkspaceInvitePreview | null>(null);
  const [checkingInvite, setCheckingInvite] = useState(false);

  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const inspectToken = useCallback(async (raw: string) => {
    const cleaned = extractInviteToken(raw);
    if (!cleaned) {
      setError("请输入管理员分享的团队邀请码或完整链接。");
      return;
    }
    setCheckingInvite(true);
    setError("");
    try {
      const preview = await postJson<WorkspaceInvitePreview>("/api/auth/workspace-invite", { token: cleaned });
      setVerifiedToken(cleaned);
      setInvite(preview);
    } catch (failure) {
      setVerifiedToken("");
      setInvite(null);
      setError((failure as Error).message);
    } finally {
      setCheckingInvite(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    const hash = window.location.hash.slice(1);
    const params = new URLSearchParams(window.location.search);
    if (!initialToken.current && hash.startsWith("join=")) {
      initialToken.current = hash.slice(5);
    }
    if (window.location.hash) {
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
    if (initialToken.current) {
      setMode("join");
      void inspectToken(initialToken.current);
    } else if (params.get("mode") === "join") {
      setMode("join");
    }
    fetch("/api/auth/registration-config", { cache: "no-store" })
      .then(response => response.ok ? response.json() : null)
      .then(data => {
        if (!active || !data) return;
        const enabled = Boolean(data.self_registration_enabled);
        setSelfRegEnabled(enabled);
        if (!enabled) setMode("join");
      })
      .catch(() => {})
      .finally(() => { if (active) setConfigLoaded(true); });
    return () => { active = false; };
  }, [inspectToken]);

  const normalizedLogin = loginName.trim().toLowerCase();
  const loginProblem = normalizedLogin && !LOGIN_PATTERN.test(normalizedLogin)
    ? "登录名为 3–64 位小写字母、数字或 . _ -，以字母或数字开头。"
    : "";
  const sameAsLogin = Boolean(normalizedLogin && password && password.trim().toLowerCase() === normalizedLogin);
  const passwordProblem = password && password.length < MIN
    ? `密码至少 ${MIN} 个字符。`
    : sameAsLogin
      ? "密码不能与登录名相同。"
      : again && again !== password
        ? "两次输入的密码不一致。"
        : "";

  const canSubmit = !busy
    && Boolean(displayName.trim())
    && Boolean(normalizedLogin)
    && !loginProblem
    && Boolean(password)
    && password === again
    && !passwordProblem
    && (mode === "workspace" ? selfRegEnabled : Boolean(verifiedToken && invite));

  function switchMode(next: Mode) {
    if (next === "workspace" && !selfRegEnabled) return;
    setMode(next);
    setError("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSubmit) return;
    setBusy(true);
    setError("");
    try {
      if (mode === "workspace") {
        await postJson("/api/auth/register", {
          display_name: displayName.trim(),
          login_name: normalizedLogin,
          password,
          ...(workspaceName.trim() ? { workspace_name: workspaceName.trim() } : {}),
        });
      } else {
        await postJson("/api/auth/workspace-invite/register", {
          token: verifiedToken,
          display_name: displayName.trim(),
          login_name: normalizedLogin,
          password,
        });
      }
      window.location.replace("/");
    } catch (failure) {
      const reason = (failure as { reason?: string }).reason;
      if (reason && reason.startsWith("WORKSPACE_INVITE_")) {
        setInvite(null);
        setVerifiedToken("");
      }
      setError((failure as Error).message);
      setBusy(false);
    }
  }

  return <AccountFrame
    title={mode === "workspace" ? "注册 PDOS 工作区" : "凭团队邀请加入 PDOS"}
    lead={mode === "workspace"
      ? "创建独立工作区并成为管理员，自动初始化首个品类与默认小Pai 模型预算。"
      : "输入管理员分享的团队邀请链接或邀请码，自助注册后自动开通预设品类与默认小Pai 预算。"}
  >
    <div className={styles.tabs} role="tablist" aria-label="注册方式">
      <button type="button" role="tab" className={styles.tab} aria-selected={mode === "workspace"} disabled={!selfRegEnabled && configLoaded} onClick={() => switchMode("workspace")}>创建新工作区</button>
      <button type="button" role="tab" className={styles.tab} aria-selected={mode === "join"} onClick={() => switchMode("join")}>凭邀请码加入</button>
    </div>

    {error && <p role="alert" className={styles.alert}>{error}</p>}

    {mode === "join" && !invite && <div className={styles.form}>
      <label>团队邀请码或完整链接
        <span className={styles.inlineRow}>
          <input value={inviteInput} onChange={event => setInviteInput(event.target.value)} placeholder="粘贴邀请码或 /register#join=… 链接" autoCapitalize="none" spellCheck={false} disabled={checkingInvite}/>
          <Button type="button" variant="outline" disabled={checkingInvite || !inviteInput.trim()} onClick={() => void inspectToken(inviteInput)}>{checkingInvite ? "核对中…" : "核对"}</Button>
        </span>
      </label>
      <p className={styles.hint}>如果管理员发给你的是个人专属链接（含 <code>/invite#</code>），请直接打开那条链接设置密码。</p>
    </div>}

    {mode === "join" && invite && <>
      <dl className={styles.facts}>
        <dt>邀请说明</dt><dd>{invite.label}</dd>
        <dt>开通角色</dt><dd>{ROLE_LABEL[invite.role] ?? invite.role}</dd>
        <dt>预设品类</dt><dd>{invite.category_names.length ? invite.category_names.join("、") : "暂未预设（入驻后由负责人分配）"}</dd>
        <dt>名额与有效期</dt><dd>剩余 {invite.remaining_uses} 个名额 · 有效至 {formatMoment(invite.expires_at)}</dd>
      </dl>
      <p className={styles.hint}>
        不是这个团队？<button type="button" className="underline underline-offset-2 text-foreground bg-transparent border-0 p-0 cursor-pointer" onClick={() => { setInvite(null); setVerifiedToken(""); setInviteInput(""); setError(""); }}>更换邀请码</button>
      </p>
    </>}

    {(mode === "workspace" || invite) && <form className={styles.form} onSubmit={submit} noValidate>
      {mode === "workspace" && <label>首个品类 / 工作区名称（选填）
        <input maxLength={160} value={workspaceName} onChange={event => setWorkspaceName(event.target.value)} placeholder="填你的产品方向，例如：便携充气泵" autoFocus/>
      </label>}
      <label>姓名
        <input name="name" autoComplete="name" required maxLength={160} value={displayName} onChange={event => setDisplayName(event.target.value)} placeholder="例如：张工" autoFocus={mode === "join"}/>
      </label>
      <label>登录名
        <input name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} required maxLength={64} value={loginName} onChange={event => setLoginName(event.target.value)} placeholder="小写字母、数字或 . _ -，例如 zhang.wei"/>
      </label>
      {loginProblem && <p role="status" className={styles.hintError}>{loginProblem}</p>}
      <label>设置密码
        <span className={styles.secretField}>
          <input name="new-password" type={showPassword ? "text" : "password"} autoComplete="new-password" required minLength={MIN} maxLength={128} value={password} onChange={event => setPassword(event.target.value)} aria-describedby="reg-password-rule"/>
          <button type="button" className={styles.secretToggle} aria-label={showPassword ? "隐藏密码" : "显示密码"} onClick={() => setShowPassword(value => !value)}>{showPassword ? <EyeSlash size={16}/> : <Eye size={16}/>}</button>
        </span>
      </label>
      <p id="reg-password-rule" className={styles.hint}>至少 {MIN} 个字符，不能与登录名相同。</p>
      <label>确认密码
        <input name="confirm-password" type={showPassword ? "text" : "password"} autoComplete="new-password" required maxLength={128} value={again} onChange={event => setAgain(event.target.value)} aria-invalid={Boolean(again && again !== password)}/>
      </label>
      {passwordProblem && <p role="status" className={styles.hintError}>{passwordProblem}</p>}
      <div className={styles.infoCard}>
        <p>{mode === "workspace"
          ? "注册成功后将自动为你开通默认小Pai 模型预算（$5.00 USD / 500 次调用）与首个品类管理权限，可随时在设置中调整。"
          : "注册成功后将自动为你开通默认小Pai 模型预算与上述预设品类权限，进入工作区即可直接开始协作。"}</p>
      </div>
      <Button type="submit" className={styles.submit} disabled={!canSubmit}>
        {busy ? "正在注册…" : mode === "workspace" ? "创建工作区并进入" : "完成注册并加入"}
      </Button>
    </form>}

    <p className={styles.footnote}>已有账户？<a href="/login">返回登录</a>。</p>
  </AccountFrame>;
}
