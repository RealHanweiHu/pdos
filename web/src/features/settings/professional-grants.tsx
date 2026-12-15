"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ArrowClockwise,
  CheckCircle,
  ClockCountdown,
  FileText,
  Plus,
  Prohibit,
  ShieldCheck,
  UserCircle,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DateTimeField } from "@/components/ui/date-time-field";
import { DecisionSummary } from "@/components/ui/decision-summary";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import { NamedCommandReview } from "@/features/projects/named-command-review";
import { formatMoment } from "@/lib/format-time";
import type { PreparedCommand } from "@/lib/named-command";
import type { ProjectApi } from "@/lib/project-plan-view";
import { proofClockCurrent } from "@/lib/proof-clock";
import {
  PRESET_PURPOSES,
  PROFESSIONAL_KINDS,
  PROFESSIONAL_KIND_HINTS,
  PROFESSIONAL_ROLES,
  assessGrantExpiry,
  blankGrantDraft,
  buildGrantRecordCommand,
  grantFailureMessage,
  preparedGrantWindow,
  buildGrantRevokeCommand,
  canManageProfessionalGrants,
  countGrantStates,
  filterGrants,
  groupOperationsByStage,
  kindLabel,
  normalizeGrantsReading,
  operationsForRole,
  presetValidUntil,
  previewGrantCommand,
  purposeLabel,
  roleLabel,
  submitGrantCommand,
  summarizeOperationsByStage,
  validateGrantDraft,
  type CategoryMemberOption,
  type EvidenceOriginalOption,
  type GrantFormDraft,
  type ProfessionalGrant,
  type ProfessionalGrantsReading,
  type ProfessionalKind,
  type ProfessionalRole,
  type RoleFilter,
  type StateFilter,
} from "./lib/professional-grants";
import styles from "./platform-settings.module.css";

type Props = {
  api: ProjectApi;
  categoryId: string;
  principalId: string;
  administrator?: boolean;
};

type MembersResponse = {
  category_revision?: number;
  can_manage?: boolean;
  members?: { id: string; name: string; owner?: boolean }[];
};

type ParticipantsResponse = {
  items?: { id: string; name: string }[];
};

type OriginalRow = {
  id?: string;
  revision?: number;
  title?: string;
  filename?: string;
  status?: string;
  artifact_id?: string | null;
};

const fieldClass = "w-full min-w-0 rounded-lg border border-input bg-background px-3 py-2 text-sm";

function parseMembersResponse(raw: MembersResponse | null): {
  members: CategoryMemberOption[];
  categoryRevision: number | null;
} {
  if (!raw || !Array.isArray(raw.members)) {
    return { members: [], categoryRevision: null };
  }
  const members = raw.members
    .filter(item => typeof item?.id === "string" && typeof item?.name === "string")
    .map(item => ({ id: item.id, name: item.name, owner: item.owner === true }));
  const categoryRevision =
    typeof raw.category_revision === "number" && Number.isSafeInteger(raw.category_revision) && raw.category_revision > 0
      ? raw.category_revision
      : null;
  return { members, categoryRevision };
}

function parseOriginalsResponse(raw: unknown): EvidenceOriginalOption[] {
  if (!Array.isArray(raw)) return [];
  const items: EvidenceOriginalOption[] = [];
  for (const row of raw as OriginalRow[]) {
    if (!row || typeof row.id !== "string" || !row.id) continue;
    if (row.status && row.status !== "active") continue;
    const filename = typeof row.filename === "string" ? row.filename : "";
    const title = typeof row.title === "string" && row.title.trim() ? row.title.trim() : filename || "未命名原件";
    items.push({
      id: row.id,
      revision: typeof row.revision === "number" && Number.isSafeInteger(row.revision) && row.revision > 0 ? row.revision : 1,
      title,
      filename,
      artifact_id: typeof row.artifact_id === "string" && row.artifact_id ? row.artifact_id : null,
    });
  }
  return items;
}

function expiryBadgeTone(highlight: "none" | "expiring_soon" | "expired", status: string): string {
  if (highlight === "expired") {
    return "bg-destructive/15 text-destructive font-medium";
  }
  if (highlight === "expiring_soon") {
    return "bg-amber-100 text-amber-800 dark:bg-amber-900/50 dark:text-amber-200 font-medium";
  }
  if (status === "revoked") {
    return "bg-muted text-muted-foreground";
  }
  if (status === "not_yet_effective") {
    return "bg-muted text-foreground";
  }
  return "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300";
}

function cardTone(highlight: "none" | "expiring_soon" | "expired", revoked: boolean): string {
  if (revoked) return "border-border bg-muted/20 opacity-75";
  if (highlight === "expired") return "border-destructive/45 bg-destructive/5";
  if (highlight === "expiring_soon") return "border-amber-500/45 bg-amber-50/60 dark:bg-amber-950/25";
  return "border-border bg-background";
}

function previewWindowText({ validFrom, validUntil }: { validFrom: string | null; validUntil: string | null }): string {
  const assessment = assessGrantExpiry({ state: "active", valid_from: validFrom, valid_until: validUntil });
  return assessment.windowText;
}

export function ProfessionalGrantsSettings({ api, categoryId, principalId, administrator = false }: Props) {
  const [reading, setReading] = useState<ProfessionalGrantsReading | null>(null);
  const [members, setMembers] = useState<CategoryMemberOption[]>([]);
  const [categoryRevision, setCategoryRevision] = useState<number>(1);
  const [originals, setOriginals] = useState<EvidenceOriginalOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [notice, setNotice] = useState("");

  // Filters
  const [roleFilter, setRoleFilter] = useState<RoleFilter>("all");
  const [stateFilter, setStateFilter] = useState<StateFilter>("all");

  // Grant drawer state
  const [grantOpen, setGrantOpen] = useState(false);
  const [draft, setDraft] = useState<GrantFormDraft>(() => blankGrantDraft("engineering"));
  const [customPurpose, setCustomPurpose] = useState("");
  const [validityPresetTick, setValidityPresetTick] = useState(0);
  const [grantPrepared, setGrantPrepared] = useState<PreparedCommand | null>(null);
  const [grantError, setGrantError] = useState("");

  // Revoke drawer state
  const [revokeTarget, setRevokeTarget] = useState<ProfessionalGrant | null>(null);
  const [revokeReason, setRevokeReason] = useState("");
  const [revokePrepared, setRevokePrepared] = useState<PreparedCommand | null>(null);
  const [revokeError, setRevokeError] = useState("");

  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  const lock = useRef(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    const [grantsRes, membersRes, originalsRes] = await Promise.allSettled([
      api<unknown>("v1/professional-grants"),
      api<MembersResponse>("v1/members").catch(async () => {
        const fallback = await api<ParticipantsResponse>("v1/participants");
        return {
          members: (fallback.items ?? []).map(item => ({ id: item.id, name: item.name, owner: false })),
        } as MembersResponse;
      }),
      api<unknown>("v1/originals"),
    ]);
    if (!alive.current) return;

    if (membersRes.status === "fulfilled") {
      const parsed = parseMembersResponse(membersRes.value);
      setMembers(parsed.members);
      if (parsed.categoryRevision) setCategoryRevision(parsed.categoryRevision);
    } else {
      setMembers([]);
    }

    if (originalsRes.status === "fulfilled") {
      setOriginals(parseOriginalsResponse(originalsRes.value));
    } else {
      setOriginals([]);
    }

    if (grantsRes.status === "fulfilled") {
      try {
        const normalized = normalizeGrantsReading(grantsRes.value);
        setReading(normalized);
        if (normalized.category_revision) setCategoryRevision(normalized.category_revision);
      } catch (failure) {
        setReading(null);
        setLoadError(failure instanceof Error ? failure.message : "专业职责与资格列表读取失败，请刷新重试。");
      }
    } else {
      setReading(null);
      const failure = grantsRes.reason as (Error & { status?: number }) | undefined;
      if (failure?.status === 404) {
        setLoadError("当前后端尚未启用专业职责与资格接口；后端上线后刷新即可查看与管理。");
      } else {
        setLoadError(failure?.message || "专业职责与资格列表暂不可读，请稍后刷新重试。");
      }
    }
    setLoading(false);
  }, [api]);

  useEffect(() => {
    alive.current = true;
    void Promise.resolve().then(() => (alive.current ? refresh() : undefined));
    return () => {
      alive.current = false;
    };
  }, [refresh]);

  const canManage = useMemo(
    () =>
      canManageProfessionalGrants({
        serverCanManage: reading?.can_manage,
        administrator,
        principalId,
        members,
      }),
    [reading?.can_manage, administrator, principalId, members],
  );

  const grants = useMemo(() => reading?.items ?? [], [reading]);
  const counts = useMemo(() => countGrantStates(grants), [grants]);
  const hasTestRole = useMemo(() => grants.some(item => item.role === "test"), [grants]);
  const visibleGrants = useMemo(
    () => filterGrants(grants, { role: roleFilter, state: stateFilter }),
    [grants, roleFilter, stateFilter],
  );

  const stageGroups = useMemo(() => groupOperationsByStage(draft.role), [draft.role]);
  const roleOpKeys = useMemo(() => operationsForRole(draft.role), [draft.role]);
  const selectedMember = useMemo(
    () => members.find(member => member.id === draft.principalId) ?? null,
    [members, draft.principalId],
  );
  const selectedEvidence = useMemo(
    () => originals.find(item => item.id === draft.evidenceOriginalId) ?? null,
    [originals, draft.evidenceOriginalId],
  );

  function openGrantSheet() {
    setDraft(blankGrantDraft("engineering"));
    setCustomPurpose("");
    setValidityPresetTick(v => v + 1);
    setGrantPrepared(null);
    setGrantError("");
    setGrantOpen(true);
  }

  function closeGrantSheet() {
    if (busy) return;
    setGrantOpen(false);
    setGrantPrepared(null);
    setGrantError("");
  }

  function changeRole(nextRole: ProfessionalRole) {
    const allowed = new Set(operationsForRole(nextRole));
    setDraft(prev => ({
      ...prev,
      role: nextRole,
      operations: prev.operations.filter(key => allowed.has(key)),
    }));
    setGrantError("");
  }

  function toggleOperation(key: string) {
    setDraft(prev => ({
      ...prev,
      operations: prev.operations.includes(key)
        ? prev.operations.filter(item => item !== key)
        : [...prev.operations, key],
    }));
  }

  function toggleStageAll(stageKeys: string[]) {
    setDraft(prev => {
      const allSelected = stageKeys.every(key => prev.operations.includes(key));
      if (allSelected) {
        return { ...prev, operations: prev.operations.filter(key => !stageKeys.includes(key)) };
      }
      const next = new Set(prev.operations);
      for (const key of stageKeys) next.add(key);
      return { ...prev, operations: [...next] };
    });
  }

  function togglePurpose(value: string) {
    setDraft(prev => ({
      ...prev,
      purposes: prev.purposes.includes(value)
        ? prev.purposes.filter(item => item !== value)
        : [...prev.purposes, value],
    }));
  }

  function addCustomPurpose() {
    const trimmed = customPurpose.trim();
    if (!trimmed) return;
    setDraft(prev => ({
      ...prev,
      purposes: prev.purposes.includes(trimmed) ? prev.purposes : [...prev.purposes, trimmed],
    }));
    setCustomPurpose("");
  }

  function applyDurationPreset(days: number | null) {
    setDraft(prev => ({
      ...prev,
      validUntil: days === null ? null : presetValidUntil(prev.validFrom, days),
    }));
    setValidityPresetTick(v => v + 1);
  }

  async function previewGrant(event: FormEvent) {
    event.preventDefault();
    if (!canManage || lock.current) return;
    const validationError = validateGrantDraft(draft);
    if (validationError) {
      setGrantError(validationError);
      return;
    }
    lock.current = true;
    setBusy(true);
    setGrantError("");
    try {
      const command = buildGrantRecordCommand({ id: categoryId, revision: categoryRevision }, draft, originals);
      const prepared = await previewGrantCommand(api, command);
      if (alive.current) setGrantPrepared(prepared);
    } catch (failure) {
      if (alive.current) {
        setGrantError(grantFailureMessage(failure, "预览签批失败，请核对填写内容后重试。"));
      }
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }

  async function confirmGrant() {
    if (!canManage || !grantPrepared || lock.current) return;
    if (!proofClockCurrent("T2", grantPrepared.expires_at)) {
      setGrantError("本次签字确认已过期，请返回重新核对并预览。");
      return;
    }
    lock.current = true;
    setBusy(true);
    setGrantError("");
    try {
      await submitGrantCommand(api, grantPrepared);
      if (!alive.current) return;
      const personText = selectedMember?.name ?? "该成员";
      const doneText = `已授予「${personText}」本品类的${roleLabel(draft.role)}${kindLabel(draft.kind)}。`;
      setGrantPrepared(null);
      setGrantOpen(false);
      setNotice(doneText);
      await refresh();
    } catch (failure) {
      if (alive.current) {
        setGrantError(grantFailureMessage(failure, "签字提交失败，请刷新核对后重试。"));
      }
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }

  function openRevokeSheet(grant: ProfessionalGrant) {
    setRevokeTarget(grant);
    setRevokeReason("");
    setRevokePrepared(null);
    setRevokeError("");
  }

  function closeRevokeSheet() {
    if (busy) return;
    setRevokeTarget(null);
    setRevokePrepared(null);
    setRevokeError("");
  }

  async function previewRevoke(event: FormEvent) {
    event.preventDefault();
    if (!canManage || !revokeTarget || lock.current) return;
    lock.current = true;
    setBusy(true);
    setRevokeError("");
    try {
      const command = buildGrantRevokeCommand({ id: categoryId, revision: categoryRevision }, revokeTarget, revokeReason);
      const prepared = await previewGrantCommand(api, command);
      if (alive.current) setRevokePrepared(prepared);
    } catch (failure) {
      if (alive.current) {
        setRevokeError(grantFailureMessage(failure, "撤销预览失败，请核对理由后重试。"));
      }
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }

  async function confirmRevoke() {
    if (!canManage || !revokeTarget || !revokePrepared || lock.current) return;
    if (!proofClockCurrent("T2", revokePrepared.expires_at)) {
      setRevokeError("本次签字确认已过期，请返回重新核对。");
      return;
    }
    lock.current = true;
    setBusy(true);
    setRevokeError("");
    try {
      await submitGrantCommand(api, revokePrepared);
      if (!alive.current) return;
      const doneText = `已撤销「${revokeTarget.person_name}」的${roleLabel(revokeTarget.role)}${kindLabel(revokeTarget.kind)}。`;
      setRevokePrepared(null);
      setRevokeTarget(null);
      setRevokeReason("");
      setNotice(doneText);
      await refresh();
    } catch (failure) {
      if (alive.current) {
        setRevokeError(grantFailureMessage(failure, "撤销提交失败，请刷新核对后重试。"));
      }
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }

  const draftStageSummary = useMemo(
    () => summarizeOperationsByStage(draft.operations),
    [draft.operations],
  );

  return (
    <section className="space-y-4 pt-2" aria-label="专业职责与资格">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h2 className="font-semibold">本品类专业职责与资格</h2>
          <p className="text-xs leading-relaxed text-muted-foreground">
            管理本品类内成员在工程、品质、制造与知识方向的专业职责与资格。授予和撤销均须由租户管理员或本品类负责人本人两步签字确认，小Pai 永不可代办。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            disabled={loading || busy}
            onClick={() => {
              setNotice("");
              void refresh();
            }}
          >
            <ArrowClockwise aria-hidden="true" />
            刷新
          </Button>
          {canManage && (
            <Button size="sm" variant="outline" disabled={busy} onClick={openGrantSheet}>
              <Plus aria-hidden="true" />
              授予职责或资格
            </Button>
          )}
        </div>
      </header>

      {notice && (
        <p role="status" className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-xs text-foreground">
          {notice}
        </p>
      )}
      {loadError && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2.5 text-xs text-destructive">
          <span className="[overflow-wrap:anywhere]">{loadError}</span>
          <Button size="xs" variant="outline" onClick={() => void refresh()}>
            重试读取
          </Button>
        </div>
      )}

      {!loading && !canManage && reading && (
        <p className="rounded-lg border border-border bg-muted/30 px-3 py-2 text-xs text-muted-foreground" role="status">
          当前为只读视图：仅租户管理员或本品类负责人可授予、撤销专业职责与资格。
        </p>
      )}

      {!loading && reading && counts.attention > 0 && (
        <div
          role="status"
          className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2.5 text-xs ${
            counts.expired > 0
              ? "border-destructive/40 bg-destructive/5 text-destructive"
              : "border-amber-500/40 bg-amber-50/70 text-amber-900 dark:bg-amber-950/35 dark:text-amber-200"
          }`}
        >
          <span className="flex items-center gap-1.5 font-medium">
            {counts.expired > 0 ? <WarningCircle size={15} aria-hidden="true" /> : <ClockCountdown size={15} aria-hidden="true" />}
            <span>
              {counts.expired > 0 && counts.expiringSoon > 0
                ? `有 ${counts.expired} 项授权已到期、${counts.expiringSoon} 项将在 30 天内到期，请及时续期。`
                : counts.expired > 0
                  ? `有 ${counts.expired} 项授权已到期，到期后对应专业签批将被拦截。`
                  : `有 ${counts.expiringSoon} 项授权将在 30 天内到期，建议提前续期。`}
            </span>
          </span>
          {stateFilter !== "attention" && (
            <Button
              size="xs"
              variant="outline"
              onClick={() => {
                setRoleFilter("all");
                setStateFilter("attention");
              }}
            >
              仅看需关注项
            </Button>
          )}
        </div>
      )}

      {loading && <ListSkeleton label="正在读取本品类专业职责与资格…" rows={4} />}

      {!loading && reading && grants.length === 0 && (
        <EmptyState
          icon={<ShieldCheck size={24} weight="duotone" />}
          title="本品类尚未授予专业职责或资格"
          hint="没有专业职责与资格授权时，品类内任何成员都无法批准试制开工、复核测试结果或审批工程变更。请先为对应专业成员具名授予职责与资格。"
          action={
            canManage ? (
              <Button size="sm" variant="outline" disabled={busy} onClick={openGrantSheet}>
                <Plus aria-hidden="true" />
                授予职责或资格
              </Button>
            ) : (
              <span className="text-xs text-muted-foreground">请联系租户管理员或本品类负责人完成授予。</span>
            )
          }
        />
      )}

      {!loading && reading && grants.length > 0 && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-3">
            <div className="flex flex-wrap items-center gap-2">
              <label className="inline-flex items-center gap-2 text-xs text-muted-foreground">
                <span>专业方向</span>
                <select
                  aria-label="按专业方向筛选"
                  className="h-8 rounded-full border border-input bg-background px-3 text-xs text-foreground"
                  value={roleFilter}
                  onChange={event => setRoleFilter(event.target.value as RoleFilter)}
                >
                  <option value="all">全部专业</option>
                  {PROFESSIONAL_ROLES.map(role => (
                    <option key={role} value={role}>
                      {roleLabel(role)}
                    </option>
                  ))}
                  {hasTestRole && <option value="test">{roleLabel("test")}</option>}
                </select>
              </label>
            </div>

            <nav className={styles.subnav} style={{ marginBottom: 0 }} aria-label="按授权状态筛选">
              <button
                type="button"
                aria-pressed={stateFilter === "all"}
                onClick={() => setStateFilter("all")}
              >
                全部（{counts.total}）
              </button>
              <button
                type="button"
                aria-pressed={stateFilter === "active"}
                onClick={() => setStateFilter("active")}
              >
                有效（{counts.active}）
              </button>
              {counts.attention > 0 && (
                <button
                  type="button"
                  aria-pressed={stateFilter === "attention"}
                  onClick={() => setStateFilter("attention")}
                >
                  已到期 / 30 天内到期（{counts.attention}）
                </button>
              )}
              <button
                type="button"
                aria-pressed={stateFilter === "revoked"}
                onClick={() => setStateFilter("revoked")}
              >
                已撤销（{counts.revoked}）
              </button>
            </nav>
          </div>

          {visibleGrants.length === 0 ? (
            <EmptyState
              compact
              title="当前筛选条件下没有匹配记录"
              hint="尝试切换专业方向或授权状态，查看本品类其他成员的专业授权。"
              action={
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setRoleFilter("all");
                    setStateFilter("all");
                  }}
                >
                  清除筛选
                </Button>
              }
            />
          ) : (
            <div className="space-y-3" aria-label="专业授权列表">
              {visibleGrants.map(grant => {
                const expiry = assessGrantExpiry(grant);
                const opStages = summarizeOperationsByStage(grant.operations);
                const totalOps = grant.operations.length;
                const compactOps = opStages.flatMap(stage => stage.labels).slice(0, 5);
                return (
                  <article
                    key={grant.id}
                    className={`space-y-2.5 rounded-lg border p-3.5 text-sm transition-colors ${cardTone(expiry.highlight, grant.state === "revoked")}`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
                          <UserCircle size={16} className="text-muted-foreground" aria-hidden="true" />
                          {grant.person_name}
                        </span>
                        <span className="rounded-full border border-border bg-muted/60 px-2.5 py-0.5 text-xs font-medium text-foreground">
                          {roleLabel(grant.role)}
                        </span>
                        <span className="rounded-full border border-primary/30 bg-primary/10 px-2.5 py-0.5 text-xs text-primary">
                          {kindLabel(grant.kind)}
                        </span>
                        {grant.self_granted && (
                          <span className="rounded-full border border-border px-2 py-0.5 text-[11px] text-muted-foreground">
                            本人自授
                          </span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs ${expiryBadgeTone(expiry.highlight, expiry.status)}`}
                        >
                          {expiry.highlight === "expired" && <WarningCircle size={13} aria-hidden="true" />}
                          {expiry.highlight === "expiring_soon" && <ClockCountdown size={13} aria-hidden="true" />}
                          {expiry.highlight === "none" && grant.state === "active" && (
                            <CheckCircle size={13} aria-hidden="true" />
                          )}
                          {grant.state === "revoked" && <Prohibit size={13} aria-hidden="true" />}
                          <span>{expiry.badgeText}</span>
                        </span>
                        {canManage && grant.state === "active" && (
                          <Button
                            size="xs"
                            variant="ghost"
                            disabled={busy}
                            onClick={() => openRevokeSheet(grant)}
                          >
                            撤销
                          </Button>
                        )}
                      </div>
                    </div>

                    <div className="grid gap-1.5 text-xs">
                      <p
                        className={
                          expiry.highlight === "expired"
                            ? "font-medium text-destructive"
                            : expiry.highlight === "expiring_soon"
                              ? "font-medium text-amber-800 dark:text-amber-300"
                              : "text-muted-foreground"
                        }
                      >
                        有效期：{expiry.windowText}
                      </p>

                      {totalOps > 0 && (
                        <div className="space-y-1">
                          <p className="text-foreground [overflow-wrap:anywhere]">
                            <span className="text-muted-foreground">授权操作（{totalOps} 项）：</span>
                            {compactOps.join("、")}
                            {totalOps > compactOps.length ? ` 等 ${totalOps} 项` : ""}
                          </p>
                          {totalOps > compactOps.length && (
                            <details className="rounded-md border border-border/70 bg-muted/20 px-2.5 py-1.5">
                              <summary className="cursor-pointer text-xs text-muted-foreground">
                                按研发阶段查看全部 {totalOps} 项授权操作
                              </summary>
                              <ul className="mt-2 space-y-1.5 text-xs">
                                {opStages.map(group => (
                                  <li key={group.stageKey} className="[overflow-wrap:anywhere]">
                                    <span className="font-medium text-foreground">{group.stageName}：</span>
                                    <span className="text-muted-foreground">{group.labels.join("、")}</span>
                                  </li>
                                ))}
                              </ul>
                            </details>
                          )}
                        </div>
                      )}

                      {grant.purposes.length > 0 && (
                        <p className="[overflow-wrap:anywhere] text-foreground">
                          <span className="text-muted-foreground">适用用途：</span>
                          {grant.purposes.map(purposeLabel).join("、")}
                        </p>
                      )}
                    </div>

                    <footer className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border/70 pt-2 text-xs text-muted-foreground">
                      <span>
                        授予人：{grant.granted_by_name}
                        {grant.granted_at ? ` · ${formatMoment(grant.granted_at, { form: "long" })}` : ""}
                      </span>
                      {grant.reason && <span className="[overflow-wrap:anywhere]">理由：{grant.reason}</span>}
                      {grant.evidence_original && (
                        <span className="inline-flex items-center gap-1 text-foreground">
                          <FileText size={13} aria-hidden="true" />
                          依据原件：{grant.evidence_original.title}
                        </span>
                      )}
                      {grant.state === "revoked" && (
                        <span className="w-full text-muted-foreground [overflow-wrap:anywhere]">
                          撤销记录：{grant.revoked_by_name ? `由 ${grant.revoked_by_name} 撤销` : "已撤销"}
                          {grant.revoked_at ? ` · ${formatMoment(grant.revoked_at, { form: "long" })}` : ""}
                          {grant.revoked_reason ? ` · 理由：${grant.revoked_reason}` : ""}
                        </span>
                      )}
                    </footer>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      )}

      {grantOpen && canManage && (
        <DetailSheet title="授予专业职责或资格" size="wide" onClose={closeGrantSheet}>
          {grantError && (
            <p role="alert" className="mb-3 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive [overflow-wrap:anywhere]">
              {grantError}
            </p>
          )}

          {grantPrepared ? (
            <div className="space-y-4">
              <NamedCommandReview
                prepared={grantPrepared}
                busy={busy}
                onCancel={() => {
                  setGrantPrepared(null);
                  setGrantError("");
                }}
                onConfirm={() => void confirmGrant()}
              >
                <DecisionSummary
                  label="签批前核对"
                  tone="neutral"
                  conclusion={`签字确认后，将授予「${selectedMember?.name ?? "所选成员"}」本品类的${roleLabel(draft.role)}${kindLabel(draft.kind)}${draft.principalId === principalId ? "（本人自授）" : ""}`}
                  facts={[
                    ...(draft.principalId === principalId ? [["授予对象", "本人自授"] as [string, string]] : []),
                    ["专业方向", roleLabel(draft.role)],
                    ["授予类型", kindLabel(draft.kind)],
                    ["授权操作", `${draft.operations.length} 项`],
                    ["适用用途", `${draft.purposes.length} 项`],
                  ]}
                  lines={[
                    ["有效期", previewWindowText(preparedGrantWindow(grantPrepared, draft))],
                    ["适用用途", draft.purposes.map(purposeLabel).join("、")],
                    ["授予理由", draft.reason.trim()],
                    ["证据原件", selectedEvidence ? selectedEvidence.title : "未附证据原件"],
                    ["能否撤销", "生效后可由租户管理员或本品类负责人随时具名撤销。"],
                  ]}
                  first={
                    draftStageSummary.length > 0
                      ? {
                          title: "涉及的研发阶段",
                          items: draftStageSummary.map(
                            group => `${group.stageName}：${group.labels.join("、")}`,
                          ),
                          total: draftStageSummary.length,
                        }
                      : undefined
                  }
                />
              </NamedCommandReview>
            </div>
          ) : (
            <form onSubmit={event => void previewGrant(event)} className="space-y-5">
              <fieldset disabled={busy} className="space-y-5">
                {/* 1. Person */}
                <div className="space-y-1.5">
                  <label className="block space-y-1.5 text-sm">
                    <span className="font-medium">被授予成员</span>
                    <select
                      className={fieldClass}
                      value={draft.principalId}
                      required
                      onChange={event => {
                        setDraft(prev => ({ ...prev, principalId: event.target.value }));
                        setGrantError("");
                      }}
                    >
                      <option value="">请选择本品类成员</option>
                      {members.map(member => (
                        <option key={member.id} value={member.id}>
                          {member.name}
                          {member.owner ? "（品类负责人）" : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                  {members.length === 0 && (
                    <p className="text-xs text-muted-foreground">
                      暂未读取到本品类成员名单，请先在「成员与范围」或品类页添加品类成员。
                    </p>
                  )}
                  {draft.principalId && draft.principalId === principalId && (
                    <p className="text-xs text-muted-foreground">
                      你正在为本人授予专业职责或资格；提交后将记录本人自授标记、理由与签批回执。
                    </p>
                  )}
                </div>

                {/* 2. Role & Kind */}
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <span className="block text-sm font-medium">专业方向</span>
                    <div className="flex flex-wrap gap-1.5" role="group" aria-label="选择专业方向">
                      {PROFESSIONAL_ROLES.map(role => {
                        const selected = draft.role === role;
                        return (
                          <button
                            key={role}
                            type="button"
                            aria-pressed={selected}
                            onClick={() => changeRole(role)}
                            className={`rounded-full border px-3 py-1.5 text-xs transition-colors ${
                              selected
                                ? "border-primary bg-primary/10 font-medium text-foreground"
                                : "border-border text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                            }`}
                          >
                            {roleLabel(role)}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <span className="block text-sm font-medium">授予类型</span>
                    <div className="flex flex-wrap gap-1.5" role="group" aria-label="选择授予类型">
                      {PROFESSIONAL_KINDS.map(kind => {
                        const selected = draft.kind === kind;
                        return (
                          <button
                            key={kind}
                            type="button"
                            aria-pressed={selected}
                            onClick={() => setDraft(prev => ({ ...prev, kind: kind as ProfessionalKind }))}
                            className={`rounded-full border px-3 py-1.5 text-xs transition-colors ${
                              selected
                                ? "border-primary bg-primary/10 font-medium text-foreground"
                                : "border-border text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                            }`}
                          >
                            {kindLabel(kind)}
                          </button>
                        );
                      })}
                    </div>
                    <p className="text-xs text-muted-foreground">{PROFESSIONAL_KIND_HINTS[draft.kind]}</p>
                    <p className="text-xs text-muted-foreground">职责和资格分别授予：多数批准类操作两者都要，同一成员通常需要各授一次。</p>
                  </div>
                </div>

                {/* 3. Operations grouped by lifecycle stage */}
                <div className="space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="block text-sm font-medium">
                        授权业务操作（{roleLabel(draft.role)} · 已选 {draft.operations.length} / {roleOpKeys.length} 项）
                      </span>
                      <p className="text-xs text-muted-foreground">按产品研发阶段分组勾选该成员有权办理的专业操作。</p>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <Button
                        type="button"
                        size="xs"
                        variant="outline"
                        disabled={draft.operations.length === roleOpKeys.length}
                        onClick={() => setDraft(prev => ({ ...prev, operations: [...roleOpKeys] }))}
                      >
                        全选本专业
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="ghost"
                        disabled={draft.operations.length === 0}
                        onClick={() => setDraft(prev => ({ ...prev, operations: [] }))}
                      >
                        清空已选
                      </Button>
                    </div>
                  </div>

                  <div className="space-y-2.5">
                    {stageGroups.map(group => {
                      const stageKeys = group.operations.map(op => op.key);
                      const selectedInStage = stageKeys.filter(key => draft.operations.includes(key)).length;
                      const allStageSelected = selectedInStage === stageKeys.length;
                      return (
                        <div key={group.stage.key} className="space-y-2 rounded-lg border border-border p-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div>
                              <span className="text-xs font-semibold text-foreground">{group.stage.name}</span>
                              <span className="ml-2 text-[11px] text-muted-foreground">
                                {selectedInStage} / {stageKeys.length} 项
                              </span>
                            </div>
                            <Button
                              type="button"
                              size="xs"
                              variant="ghost"
                              onClick={() => toggleStageAll(stageKeys)}
                            >
                              {allStageSelected ? "取消本阶段" : "全选本阶段"}
                            </Button>
                          </div>
                          <div className="grid gap-1.5 sm:grid-cols-2">
                            {group.operations.map(op => {
                              const checked = draft.operations.includes(op.key);
                              return (
                                <label
                                  key={op.key}
                                  className={`flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs transition-colors ${
                                    checked
                                      ? "border-primary/45 bg-primary/5 text-foreground"
                                      : "border-transparent bg-muted/30 text-foreground hover:bg-muted/60"
                                  }`}
                                >
                                  <input
                                    type="checkbox"
                                    className="accent-[var(--primary)]"
                                    checked={checked}
                                    onChange={() => toggleOperation(op.key)}
                                  />
                                  <span>{op.label}</span>
                                </label>
                              );
                            })}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* 4. Purposes */}
                <div className="space-y-2">
                  <div>
                    <span className="block text-sm font-medium">适用用途</span>
                    <p className="text-xs text-muted-foreground">勾选常用研发用途，或补充本品类的具体项目用途。</p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {PRESET_PURPOSES.map(item => {
                      const active = draft.purposes.includes(item.value);
                      return (
                        <button
                          key={item.value}
                          type="button"
                          aria-pressed={active}
                          onClick={() => togglePurpose(item.value)}
                          className={`rounded-full border px-2.5 py-1 text-xs transition-colors ${
                            active
                              ? "border-primary bg-primary/10 font-medium text-foreground"
                              : "border-border text-muted-foreground hover:bg-muted/60"
                          }`}
                        >
                          {item.label}
                        </button>
                      );
                    })}
                  </div>

                  {draft.purposes.some(value => !PRESET_PURPOSES.some(preset => preset.value === value)) && (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {draft.purposes
                        .filter(value => !PRESET_PURPOSES.some(preset => preset.value === value))
                        .map(value => (
                          <span
                            key={value}
                            className="inline-flex items-center gap-1 rounded-full border border-primary/40 bg-primary/5 px-2.5 py-0.5 text-xs"
                          >
                            <span>{purposeLabel(value)}</span>
                            <button
                              type="button"
                              aria-label={`移除用途 ${purposeLabel(value)}`}
                              onClick={() => togglePurpose(value)}
                              className="text-muted-foreground hover:text-foreground"
                            >
                              <X size={12} aria-hidden="true" />
                            </button>
                          </span>
                        ))}
                    </div>
                  )}

                  <div className="flex flex-wrap gap-2">
                    <input
                      aria-label="自定义适用用途"
                      className={`${fieldClass} flex-1`}
                      value={customPurpose}
                      maxLength={120}
                      placeholder="输入其他具体用途（如：EVT 样机验证），点击添加"
                      onChange={event => setCustomPurpose(event.target.value)}
                      onKeyDown={event => {
                        if (event.key === "Enter") {
                          event.preventDefault();
                          addCustomPurpose();
                        }
                      }}
                    />
                    <Button type="button" size="sm" variant="outline" disabled={!customPurpose.trim()} onClick={addCustomPurpose}>
                      添加用途
                    </Button>
                  </div>
                </div>

                {/* 5. Validity window */}
                <div className="space-y-3 rounded-lg border border-border p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-medium">有效期窗口</span>
                    <div className="flex flex-wrap gap-1.5">
                      <Button type="button" size="xs" variant="outline" onClick={() => applyDurationPreset(90)}>
                        90 天
                      </Button>
                      <Button type="button" size="xs" variant="outline" onClick={() => applyDurationPreset(180)}>
                        180 天
                      </Button>
                      <Button type="button" size="xs" variant="outline" onClick={() => applyDurationPreset(365)}>
                        1 年
                      </Button>
                      <Button type="button" size="xs" variant="ghost" onClick={() => applyDurationPreset(null)}>
                        长期有效
                      </Button>
                    </div>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <DateTimeField
                      key={`from-${validityPresetTick}`}
                      label="生效开始时间"
                      value={draft.validFrom}
                      optional
                      emptyText="立即生效"
                      disabled={busy}
                      onChange={instant => setDraft(prev => ({ ...prev, validFrom: instant }))}
                    />
                    <DateTimeField
                      key={`until-${validityPresetTick}`}
                      label="有效截止时间"
                      value={draft.validUntil}
                      optional
                      emptyText="长期有效"
                      disabled={busy}
                      onChange={instant => setDraft(prev => ({ ...prev, validUntil: instant }))}
                    />
                  </div>
                </div>

                {/* 6. Reason */}
                <label className="block space-y-1.5 text-sm">
                  <span className="font-medium">授予理由</span>
                  <textarea
                    className={fieldClass}
                    rows={3}
                    required
                    minLength={3}
                    maxLength={2000}
                    value={draft.reason}
                    placeholder="说明授予依据与职责边界（例如：担任本品类结构与试制工程专业负责人，负责试制开工与工程变更审批）"
                    onChange={event => setDraft(prev => ({ ...prev, reason: event.target.value }))}
                  />
                </label>

                {/* 7. Optional evidence original */}
                <label className="block space-y-1.5 text-sm">
                  <span className="font-medium">证据原件（选填）</span>
                  <select
                    className={fieldClass}
                    value={draft.evidenceOriginalId}
                    onChange={event => setDraft(prev => ({ ...prev, evidenceOriginalId: event.target.value }))}
                  >
                    <option value="">不附证据原件</option>
                    {originals.map(item => (
                      <option key={item.id} value={item.id}>
                        {item.title}
                        {item.filename && item.filename !== item.title ? `（${item.filename}）` : ""}
                      </option>
                    ))}
                  </select>
                  {originals.length === 0 && (
                    <span className="block text-xs text-muted-foreground">
                      本品类暂无已上传的资质或任命原件，留空即可继续授予。
                    </span>
                  )}
                </label>
              </fieldset>

              <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                <Button type="submit" disabled={busy}>
                  {busy ? "正在准备核对…" : "核对并预览签批"}
                </Button>
                <Button type="button" variant="ghost" disabled={busy} onClick={closeGrantSheet}>
                  取消
                </Button>
              </div>
            </form>
          )}
        </DetailSheet>
      )}

      {revokeTarget && canManage && (
        <DetailSheet title="撤销专业职责或资格" onClose={closeRevokeSheet}>
          {revokeError && (
            <p role="alert" className="mb-3 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive [overflow-wrap:anywhere]">
              {revokeError}
            </p>
          )}

          {revokePrepared ? (
            <NamedCommandReview
              prepared={revokePrepared}
              busy={busy}
              onCancel={() => {
                setRevokePrepared(null);
                setRevokeError("");
              }}
              onConfirm={() => void confirmRevoke()}
            >
              <DecisionSummary
                label="撤销前核对"
                tone="warn"
                conclusion={`签字确认后，将立即撤销「${revokeTarget.person_name}」的${roleLabel(revokeTarget.role)}${kindLabel(revokeTarget.kind)}`}
                facts={[
                  ["被撤销成员", revokeTarget.person_name],
                  ["专业方向", roleLabel(revokeTarget.role)],
                  ["授权类型", kindLabel(revokeTarget.kind)],
                  ["受影响操作", `${revokeTarget.operations.length} 项`],
                ]}
                lines={[
                  ["会改什么", "该条授权将标记为已撤销，对应成员不再凭此记录通过专业核验。"],
                  ["撤销理由", revokeReason.trim()],
                  ["能否恢复", "撤销后不可直接恢复，如需重新授权须再次具名授予；历史回执保留。"],
                ]}
              />
            </NamedCommandReview>
          ) : (
            <form onSubmit={event => void previewRevoke(event)} className="space-y-4">
              <div className="space-y-1.5 rounded-lg border border-border bg-muted/30 p-3 text-xs">
                <p className="text-sm font-medium text-foreground">
                  {revokeTarget.person_name} · {roleLabel(revokeTarget.role)} · {kindLabel(revokeTarget.kind)}
                </p>
                <p className="text-muted-foreground">有效期：{assessGrantExpiry(revokeTarget).windowText}</p>
                <p className="text-muted-foreground">
                  当前覆盖 {revokeTarget.operations.length} 项专业操作；撤销后将立即停止凭本授权签批。
                </p>
              </div>

              <label className="block space-y-1.5 text-sm">
                <span className="font-medium">撤销理由</span>
                <textarea
                  className={fieldClass}
                  rows={3}
                  required
                  minLength={3}
                  maxLength={2000}
                  disabled={busy}
                  value={revokeReason}
                  placeholder="说明撤销原因（例如：岗位调整、离岗交接或授权范围变更）"
                  onChange={event => {
                    setRevokeReason(event.target.value);
                    setRevokeError("");
                  }}
                />
              </label>

              <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                <Button type="submit" disabled={busy || revokeReason.trim().length < 3}>
                  {busy ? "正在准备核对…" : "核对撤销内容"}
                </Button>
                <Button type="button" variant="ghost" disabled={busy} onClick={closeRevokeSheet}>
                  取消
                </Button>
              </div>
            </form>
          )}
        </DetailSheet>
      )}
    </section>
  );
}
