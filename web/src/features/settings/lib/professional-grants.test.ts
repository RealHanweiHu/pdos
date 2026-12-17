import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  DAY_MS,
  EXPIRING_SOON_DAYS,
  LIFECYCLE_STAGES,
  PROFESSIONAL_GRANT_OPERATIONS,
  PROFESSIONAL_OPERATIONS,
  PROFESSIONAL_ROLES,
  assessGrantExpiry,
  blankGrantDraft,
  withGrantRole,
  buildGrantRecordCommand,
  buildGrantRevokeCommand,
  canManageProfessionalGrants,
  countGrantStates,
  filterGrants,
  grantFailureMessage,
  openEndedUntil,
  preparedGrantWindow,
  groupOperationsByStage,
  kindLabel,
  normalizeGrantsReading,
  operationLabel,
  operationsForRole,
  presetValidUntil,
  previewGrantCommand,
  purposeLabel,
  roleLabel,
  submitGrantCommand,
  summarizeOperationsByStage,
  validateGrantDraft,
  type ProfessionalGrant,
} from "./professional-grants";

const NOW = Date.parse("2026-12-11T08:00:00Z");
const CATEGORY_ID = "11111111-2222-4333-8444-555555555551";
const OWNER_ID = "11111111-2222-4333-8444-555555555552";
const MEMBER_ID = "11111111-2222-4333-8444-555555555553";
const ADMIN_ID = "11111111-2222-4333-8444-555555555554";
const GRANT_ID = "11111111-2222-4333-8444-555555555555";
const ORIGINAL_ID = "11111111-2222-4333-8444-555555555556";
const ARTIFACT_ID = "11111111-2222-4333-8444-555555555557";
const RECEIPT_ID = "11111111-2222-4333-8444-555555555558";

function sampleGrant(overrides: Partial<ProfessionalGrant> = {}): ProfessionalGrant {
  return {
    id: GRANT_ID,
    revision: 1,
    principal_id: MEMBER_ID,
    person_name: "张工",
    role: "engineering",
    kind: "duty",
    operations: ["build.engineering.authorize", "change.order.approve"],
    purposes: ["*"],
    valid_from: "2026-01-01T00:00:00Z",
    valid_until: "2027-06-01T00:00:00Z",
    state: "active",
    granted_by_name: "王总监",
    granted_at: "2026-01-01T01:00:00Z",
    reason: "负责本品类结构工程与变更审批",
    revoked_by_name: null,
    revoked_at: null,
    revoked_reason: null,
    evidence_original: null,
    self_granted: false,
    ...overrides,
  };
}

test("permission gating: only tenant admin or category owner can manage, server flag is authoritative", () => {
  const members = [
    { id: OWNER_ID, owner: true },
    { id: MEMBER_ID, owner: false },
  ];

  // Tenant administrator can manage even if not category owner.
  assert.equal(
    canManageProfessionalGrants({ administrator: true, principalId: ADMIN_ID, members }),
    true,
  );
  // Category owner can manage even if not tenant administrator.
  assert.equal(
    canManageProfessionalGrants({ administrator: false, principalId: OWNER_ID, members }),
    true,
  );
  // Regular category member is read-only.
  assert.equal(
    canManageProfessionalGrants({ administrator: false, principalId: MEMBER_ID, members }),
    false,
  );
  // Unknown user with no admin flag is read-only.
  assert.equal(canManageProfessionalGrants({ administrator: false, principalId: "someone-else", members }), false);
  // Explicit server decision overrides local inference both ways.
  assert.equal(
    canManageProfessionalGrants({ serverCanManage: false, administrator: true, principalId: OWNER_ID, members }),
    false,
  );
  assert.equal(
    canManageProfessionalGrants({ serverCanManage: true, administrator: false, principalId: MEMBER_ID, members }),
    true,
  );
});

test("expiry highlighting: classifies permanent, valid, expiring within 30 days, expired, not yet effective, and revoked", () => {
  const permanent = assessGrantExpiry(
    { state: "active", valid_from: "2026-01-01T00:00:00Z", valid_until: null },
    NOW,
    "Asia/Shanghai",
  );
  assert.equal(permanent.status, "permanent");
  assert.equal(permanent.highlight, "none");
  assert.equal(permanent.badgeText, "长期有效");

  // 31 days remaining -> valid, not highlighted
  const validLong = assessGrantExpiry(
    { state: "active", valid_from: "2026-01-01T00:00:00Z", valid_until: new Date(NOW + 31 * DAY_MS).toISOString() },
    NOW,
    "Asia/Shanghai",
  );
  assert.equal(validLong.status, "valid");
  assert.equal(validLong.highlight, "none");
  assert.equal(validLong.daysRemaining, 31);

  // Exactly 30 days remaining -> highlighted as expiring_soon
  const exact30 = assessGrantExpiry(
    {
      state: "active",
      valid_from: "2026-01-01T00:00:00Z",
      valid_until: new Date(NOW + EXPIRING_SOON_DAYS * DAY_MS).toISOString(),
    },
    NOW,
    "Asia/Shanghai",
  );
  assert.equal(exact30.status, "expiring_soon");
  assert.equal(exact30.highlight, "expiring_soon");
  assert.equal(exact30.daysRemaining, 30);
  assert.equal(exact30.badgeText, "30 天内到期");

  // 12 hours remaining -> rounds up to 1 day remaining, highlighted as expiring_soon
  const soonHours = assessGrantExpiry(
    { state: "active", valid_from: null, valid_until: new Date(NOW + 12 * 3600 * 1000).toISOString() },
    NOW,
    "Asia/Shanghai",
  );
  assert.equal(soonHours.status, "expiring_soon");
  assert.equal(soonHours.highlight, "expiring_soon");
  assert.equal(soonHours.daysRemaining, 1);

  // Exact expiry instant -> highlighted as expired
  const expiredNow = assessGrantExpiry(
    { state: "active", valid_from: null, valid_until: new Date(NOW).toISOString() },
    NOW,
    "Asia/Shanghai",
  );
  assert.equal(expiredNow.status, "expired");
  assert.equal(expiredNow.highlight, "expired");
  assert.equal(expiredNow.daysOverdue, 0);
  assert.equal(expiredNow.badgeText, "已到期");

  // 5 days past expiry -> highlighted as expired with overdue count
  const expiredPast = assessGrantExpiry(
    { state: "active", valid_from: "2025-01-01T00:00:00Z", valid_until: new Date(NOW - 5 * DAY_MS).toISOString() },
    NOW,
    "Asia/Shanghai",
  );
  assert.equal(expiredPast.status, "expired");
  assert.equal(expiredPast.highlight, "expired");
  assert.equal(expiredPast.daysOverdue, 5);
  assert.equal(expiredPast.badgeText, "已到期 5 天");

  // Future valid_from -> not_yet_effective, no expiry alarm
  const futureStart = assessGrantExpiry(
    {
      state: "active",
      valid_from: new Date(NOW + 10 * DAY_MS).toISOString(),
      valid_until: new Date(NOW + 90 * DAY_MS).toISOString(),
    },
    NOW,
    "Asia/Shanghai",
  );
  assert.equal(futureStart.status, "not_yet_effective");
  assert.equal(futureStart.highlight, "none");

  // Revoked grant with past valid_until -> never highlighted as expiring/expired
  const revokedPast = assessGrantExpiry(
    { state: "revoked", valid_from: "2025-01-01T00:00:00Z", valid_until: new Date(NOW - 10 * DAY_MS).toISOString() },
    NOW,
    "Asia/Shanghai",
  );
  assert.equal(revokedPast.status, "revoked");
  assert.equal(revokedPast.highlight, "none");
  assert.equal(revokedPast.badgeText, "已撤销");
});

test("operation label grouping: groups by lifecycle stage in order, filters by role, never leaks raw keys or forbidden terms", () => {
  const allGroups = groupOperationsByStage();
  assert.deepEqual(
    allGroups.map(g => g.stage.key),
    LIFECYCLE_STAGES.map(s => s.key),
  );
  assert.equal(
    allGroups.reduce((sum, group) => sum + group.operations.length, 0),
    PROFESSIONAL_OPERATIONS.length,
  );
  assert.equal(PROFESSIONAL_OPERATIONS.length, 60);
  for (const key of ["quality.capa.action.reassign", "quality.issue.close_no_action"]) {
    const entry = PROFESSIONAL_OPERATIONS.find(operation => operation.key === key);
    assert.equal(entry?.stage, "quality_capa");
    assert.deepEqual(entry?.roles, ["quality"]);
  }

  // Role filtering narrows strictly to stages containing operations for that role.
  const knowledgeGroups = groupOperationsByStage("knowledge");
  assert.deepEqual(
    knowledgeGroups.map(g => g.stage.key),
    ["knowledge_governance"],
  );
  assert.deepEqual(
    knowledgeGroups[0].operations.map(o => o.key),
    ["knowledge.rule.publish"],
  );

  const mfgGroups = groupOperationsByStage("manufacturing");
  assert.ok(!mfgGroups.some(g => g.stage.key === "engineering_design"));
  assert.ok(!mfgGroups.some(g => g.stage.key === "knowledge_governance"));
  assert.ok(mfgGroups.some(g => g.stage.key === "trial_build"));
  assert.ok(mfgGroups.some(g => g.stage.key === "manufacturing_release"));
  for (const group of mfgGroups) {
    for (const op of group.operations) {
      assert.ok(op.roles.includes("manufacturing"));
    }
  }

  // Every role has at least one selectable operation.
  for (const role of PROFESSIONAL_ROLES) {
    assert.ok(operationsForRole(role).length > 0);
  }

  // Summarize stored operation keys into ordered Chinese labels without leaking unknown keys.
  const summary = summarizeOperationsByStage([
    "change.order.approve",
    "build.engineering.authorize",
    "unknown.raw.key",
    "build.engineering.authorize",
  ]);
  assert.deepEqual(summary, [
    { stageKey: "trial_build", stageName: "试制与开模", labels: ["工程批准试制开工"] },
    { stageKey: "change_control", stageName: "受控工程变更", labels: ["批准变更单"] },
    { stageKey: "other", stageName: "其他范围", labels: ["其他专业操作"] },
  ]);
  assert.equal(operationLabel("never.seen.operation"), "其他专业操作");
  assert.equal(roleLabel("mystery_role"), "其他专业");
  assert.equal(kindLabel("mystery_kind"), "专业授权");

  // Cross-check against contracts/terms.json forbidden terms and raw English key leakage.
  const ssot = JSON.parse(
    readFileSync(new URL("../../../../../contracts/terms.json", import.meta.url), "utf8"),
  ) as { forbidden_terms: Record<string, string> };
  const forbidden = Object.keys(ssot.forbidden_terms);
  for (const op of PROFESSIONAL_OPERATIONS) {
    assert.ok(!/^[a-z0-9_.]+$/i.test(op.label), `operation label must be human Chinese: ${op.key}`);
    assert.ok(!op.label.includes(op.key), `operation label must not contain raw key: ${op.key}`);
    for (const bad of forbidden) {
      assert.ok(!op.label.includes(bad), `operation label "${op.label}" contains forbidden term "${bad}"`);
    }
  }
  for (const stage of LIFECYCLE_STAGES) {
    for (const bad of forbidden) {
      assert.ok(!stage.name.includes(bad), `stage "${stage.name}" contains forbidden term "${bad}"`);
    }
  }

  // Purpose labels hide raw machine codes while keeping Chinese user purposes intact.
  assert.equal(purposeLabel("*"), "全部适用用途");
  assert.equal(purposeLabel("customer_sample"), "客户送样");
  assert.equal(purposeLabel("unknown_machine_code"), "指定用途");
  assert.equal(purposeLabel("EVT 样机验证"), "EVT 样机验证");
});

test("filtering and counts reflect role, active/revoked state, and expiry attention", () => {
  const grants = [
    sampleGrant({ id: "g1", role: "engineering", state: "active", valid_until: new Date(NOW + 90 * DAY_MS).toISOString() }),
    sampleGrant({ id: "g2", role: "quality", state: "active", valid_until: new Date(NOW + 10 * DAY_MS).toISOString() }),
    sampleGrant({ id: "g3", role: "manufacturing", state: "active", valid_until: new Date(NOW - 2 * DAY_MS).toISOString() }),
    sampleGrant({ id: "g4", role: "quality", state: "revoked", valid_until: new Date(NOW - 5 * DAY_MS).toISOString() }),
  ];

  const counts = countGrantStates(grants, NOW);
  assert.deepEqual(counts, {
    total: 4,
    active: 3,
    expired: 1,
    expiringSoon: 1,
    attention: 2,
    revoked: 1,
  });

  assert.deepEqual(
    filterGrants(grants, { role: "quality", state: "all" }, NOW).map(g => g.id),
    ["g2", "g4"],
  );
  assert.deepEqual(
    filterGrants(grants, { role: "quality", state: "active" }, NOW).map(g => g.id),
    ["g2"],
  );
  assert.deepEqual(
    filterGrants(grants, { role: "all", state: "attention" }, NOW).map(g => g.id),
    ["g2", "g3"],
  );
  assert.deepEqual(
    filterGrants(grants, { role: "all", state: "revoked" }, NOW).map(g => g.id),
    ["g4"],
  );
});

test("reading normalization accepts canonical contract and field aliases, rejects malformed input", () => {
  const normalized = normalizeGrantsReading({
    category_revision: 7,
    can_manage: true,
    items: [
      {
        id: GRANT_ID,
        principal_id: MEMBER_ID,
        person_name: "李工",
        role: "quality",
        kind: "qualification",
        operations: ["test.run.review"],
        purposes: ["verification"],
        valid_from: "2026-10-01T00:00:00Z",
        valid_until: "2026-12-20T00:00:00Z",
        state: "active",
        granted_by: { name: "陈主管" },
        reason: "具备测试复核资质",
        evidence_original: { id: ORIGINAL_ID, title: "质量授权任命书.pdf" },
      },
    ],
  });
  assert.equal(normalized.can_manage, true);
  assert.equal(normalized.category_revision, 7);
  assert.equal(normalized.items.length, 1);
  assert.equal(normalized.items[0].person_name, "李工");
  assert.equal(normalized.items[0].granted_by_name, "陈主管");
  assert.equal(normalized.items[0].evidence_original?.title, "质量授权任命书.pdf");

  assert.throws(() => normalizeGrantsReading(null));
  assert.throws(() => normalizeGrantsReading({ unexpected: true }));
});

test("grant & revoke command builders and two-step T2 preview/execute flow", async () => {
  const draft = blankGrantDraft("engineering");
  assert.ok(validateGrantDraft(draft)); // missing person & operations & reason

  draft.principalId = MEMBER_ID;
  draft.operations = ["build.engineering.authorize", "knowledge.rule.publish"]; // second op not for engineering
  draft.purposes = ["*", "EVT 样机验证"];
  draft.validFrom = "2026-12-11T00:00:00Z";
  draft.validUntil = presetValidUntil(draft.validFrom, 90, NOW);
  draft.reason = "负责本品类试制开工审批";
  draft.evidenceOriginalId = ORIGINAL_ID;

  assert.equal(validateGrantDraft(draft), null);

  // Invalid validity window (until <= from) is rejected
  assert.ok(validateGrantDraft({ ...draft, validUntil: "2026-12-10T00:00:00Z" }));

  const command = buildGrantRecordCommand({ id: CATEGORY_ID, revision: 5 }, draft, [
    { id: ORIGINAL_ID, revision: 2, title: "任命书", filename: "appoint.pdf", artifact_id: ARTIFACT_ID },
  ]);
  assert.equal(command.operation, PROFESSIONAL_GRANT_OPERATIONS.record);
  assert.equal(command.category_id, CATEGORY_ID);
  assert.equal(command.product_id, null);
  assert.equal(command.expected_revision, 5);
  assert.deepEqual(command.source_read_set, [{ artifact_id: ARTIFACT_ID, expected_revision: 2 }]);
  assert.deepEqual(command.payload.operations, ["build.engineering.authorize"]);
  assert.equal(command.payload.evidence_ref, ORIGINAL_ID);
  // The grants API (P277 D950a) takes subject_id, never the UI's principal naming.
  assert.equal(command.payload.subject_id, MEMBER_ID);
  assert.equal(command.payload.principal_id, undefined);

  // Preview requires core T2 flags and server approval_token; execute submits prepared command unchanged.
  const calls: string[] = [];
  const api = async <T>(path: string, body?: unknown): Promise<T> => {
    calls.push(path);
    const cmd = body as typeof command;
    if (path === "v1/commands/preview") {
      return {
        write_tier: "T2",
        named_decision: true,
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        review: { effect: "签字后将在本品类登记该专业职责。" },
        command: { ...cmd, payload: { ...cmd.payload, approval_token: "server-t2-approval-token-0001" } },
      } as T;
    }
    return {
      id: RECEIPT_ID,
      subject_id: GRANT_ID,
      subject_type: "professional_grant",
      subject_revision: 1,
      operation: cmd.operation,
    } as T;
  };

  const prepared = await previewGrantCommand(api, command);
  assert.equal(prepared.tier, "T2");
  assert.equal(prepared.command.payload.approval_token, "server-t2-approval-token-0001");
  const receipt = await submitGrantCommand(api, prepared, NOW);
  assert.equal(receipt.operation, PROFESSIONAL_GRANT_OPERATIONS.record);
  assert.deepEqual(calls, ["v1/commands/preview", "v1/commands"]);

  // Expired preview is blocked before network submission.
  await assert.rejects(
    submitGrantCommand(api, { ...prepared, expires_at: new Date(NOW - 1000).toISOString() }, NOW),
  );

  // Revoke requires a non-trivial reason.
  assert.throws(() => buildGrantRevokeCommand({ id: CATEGORY_ID, revision: 5 }, { id: GRANT_ID, revision: 1 }, "  "));
  const revokeCmd = buildGrantRevokeCommand(
    { id: CATEGORY_ID, revision: 5 },
    { id: GRANT_ID, revision: 1 },
    "岗位调整，不再负责试制审批",
  );
  assert.equal(revokeCmd.operation, PROFESSIONAL_GRANT_OPERATIONS.revoke);
  assert.equal(revokeCmd.payload.grant_id, GRANT_ID);
  assert.equal(revokeCmd.payload.expected_revision, 1);
  assert.equal(revokeCmd.payload.reason, "岗位调整，不再负责试制审批");
});

test("D988: blank dates, open-ended grants and field-named 422s", () => {
  // The page sends null for 立即生效 / 长期有效; the server fixes them at preview.
  const draft = blankGrantDraft("engineering");
  draft.principalId = MEMBER_ID;
  draft.operations = ["build.engineering.authorize"];
  draft.reason = "负责本品类试制开工审批";
  assert.equal(validateGrantDraft(draft), null);
  const command = buildGrantRecordCommand({ id: CATEGORY_ID, revision: 5 }, draft);
  assert.equal(command.payload.valid_from, null);
  assert.equal(command.payload.valid_until, null);

  // The stored "no expiry" instant reads as 长期有效, never as the year 9999.
  assert.equal(openEndedUntil("9999-12-31T00:00:00Z"), null);
  assert.equal(openEndedUntil("2027-03-01T00:00:00Z"), "2027-03-01T00:00:00Z");
  const listed = normalizeGrantsReading({
    category_revision: 1,
    can_manage: true,
    grants: [
      {
        id: GRANT_ID, revision: 1, subject_id: MEMBER_ID, subject_name: "李工", role: "engineering", kind: "duty",
        operations: ["build.engineering.authorize"], purposes: ["*"], valid_from: "2026-12-10T08:00:00Z",
        valid_until: "9999-12-31T00:00:00Z", state: "active", granted_by_name: "周总", reason: "试制审批",
      },
    ],
  });
  assert.equal(listed.items[0].valid_until, null);
  const expiry = assessGrantExpiry(listed.items[0], NOW);
  assert.equal(expiry.badgeText, "长期有效");
  assert.doesNotMatch(expiry.windowText, /9999/);

  // The confirmation card shows the start the server fixed.
  const window = preparedGrantWindow(
    { command: { ...command, payload: { ...command.payload, valid_from: "2026-12-13T08:00:00Z", valid_until: "9999-12-31T00:00:00Z" } } },
    draft,
  );
  assert.deepEqual(window, { validFrom: "2026-12-13T08:00:00Z", validUntil: null });
  assert.deepEqual(preparedGrantWindow(null, draft), { validFrom: null, validUntil: null });

  // A 422 names the entries to fix in page words, not field codes.
  const invalid = Object.assign(new Error("内容不符合此操作的专用格式。"), {
    code: "VALIDATION_FAILED",
    detail: { reason: "INVALID_PAYLOAD", fields: ["valid_until"] },
  });
  const message = grantFailureMessage(invalid, "预览失败");
  assert.match(message, /有效截止时间/);
  assert.doesNotMatch(message, /valid_until|专用格式/);
  const both = Object.assign(new Error("x"), { detail: { fields: ["valid_from", "reason", "valid_from"] } });
  assert.equal(grantFailureMessage(both, "预览失败"), "请修改：生效开始时间、授予理由。改好后重新预览。");
  assert.equal(grantFailureMessage(new Error("仅租户管理员可办理。"), "预览失败"), "仅租户管理员可办理。");
  assert.equal(grantFailureMessage("boom", "预览失败"), "预览失败");
});

test("D999：换专业方向清空已选的业务操作，同方向不变", () => {
  const draft = { ...blankGrantDraft("engineering"), operations: ["a", "b"] };
  const switched = withGrantRole(draft, "manufacturing");
  assert.equal(switched.role, "manufacturing");
  assert.deepEqual(switched.operations, []);
  assert.equal(withGrantRole(draft, "engineering"), draft);
});
