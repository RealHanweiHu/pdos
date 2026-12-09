import type { GuideHintKey, GuideTrackKey } from "@/lib/getting-started";

export type GuideTopic = { title: string; body: string };
export type RoleManual = { key: GuideTrackKey; title: string; summary: string; steps: string[] };

/** System-wide operating mechanics every newcomer needs once (plain conversational wording, no T0/T1/T2). */
export const coreOperatingGuides: GuideTopic[] = [
  {
    title: "每天从哪开始",
    body: "「我的工作」分成「要我决定」「要我干活」「等别人」；「收件箱」收提及、通知和群聊；按 ⌘K（Windows 用 Ctrl+K）随时搜项目、型号、品类和立项书。",
  },
  {
    title: "怎么配合小Pai",
    body: "全局「小Pai」是个人私聊，默认仅自己可见；在品类、立项书或任务上点「问小Pai」会带入对应内容；在项目讨论里 @小Pai 会发给串内同事。支持拖入文件或贴消息直接整理。",
  },
  {
    title: "确认与签批规则",
    body: "常规起草在授权内可自动保存；小Pai 准备的草案需你核对后点一次确认才会生效；立项、发布流程和阶段放行始终由本人签批，小Pai 不会代签。",
  },
  {
    title: "权限与阶段规则",
    body: "权限按「品类」划分；私有项目加入「团队」后可见资料与任务。看板不直接拖拽换阶段，阶段推进需补齐成果并由负责人确认。",
  },
];

export const roleOperatingManuals: Record<GuideTrackKey, RoleManual> = {
  admin: {
    key: "admin",
    title: "工作区管理员 · 上手顺序",
    summary: "先把模型、流程和成员配好，团队进场就能直接协作。",
    steps: [
      "在「设置 → 小Pai与模型」选好默认模型并核对预算。",
      "在「设置 → 研发流程模板」确认小Pai 推荐的模板并发布。",
      "在「设置 → 账户与邀请」生成团队链接，预设好品类和权限。",
    ],
  },
  product: {
    key: "product",
    title: "产品经理 · 从品类到立项",
    summary: "品类里沉淀共享资料，立项书先私有起草，产品经理可直接通过并自动建项目。",
    steps: [
      "在「产品 → 品类」直接创建品类，维护竞品、用户声音和规格字典，也可以让小Pai 先调研起草。",
      "点「新建立项书」起草私有文档，补齐关键规格、方案对比和待决问题。",
      "需要同事看时点「共享」；定稿后产品经理可直接通过立项并自动建项目，也可按需交由其他产品经理评审。",
    ],
  },
  project_owner: {
    key: "project_owner",
    title: "项目负责人 · 开局四步",
    summary: "建好项目后定计划、拉团队，再分派任务和周报节奏。",
    steps: [
      "进「任务 → 编排计划」采用品类标准计划，确定阶段、交付物与里程碑。",
      "进「团队」添加成员并标明角色，成员自动可见项目定义与任务依据。",
      "进「任务」分派或新建任务，指定执行人与接收人。",
      "在「设置 → 小Pai与模型 → 自动化」设项目周报周期，可按期自动起草周报，或在项目「概览」手动起草后确认发布。",
    ],
  },
  member: {
    key: "member",
    title: "项目成员 / 工程师 · 接活与交付",
    summary: "开始、推进、完成；指定了验收人的任务完成后由验收人验收。",
    steps: [
      "在「我的工作 → 要我干活」或项目「任务」打开分派给你的任务。",
      "任务自带截止日期；点「开始」推进，可随时登记问题，或贴消息/文件让小Pai 整理进展。",
      "做完点「完成任务」即为已完成；任务指定了验收人的，点「提交验收」后由验收人确认。",
      "被外部事项卡住时，登记外部等待并关联计划步骤，任务会显示「受阻」。",
    ],
  },
  management: {
    key: "management",
    title: "管理者 · 巡检与拍板",
    summary: "打开看健康度与本周变化，只下钻核实、不改执行记录。",
    steps: [
      "在「设置 → 偏好」把默认首页设为「管理者首页」，打开直达驾驶舱。",
      "按延期、成本差额、未关问题和本周变化巡检，点项目名下钻看依据。",
      "在「我的工作 → 要我决定」集中处理立项评审、阶段放行与协调。",
      "在「设置 → 小Pai与模型 → 自动化规则」开启每周摘要，定期收件。",
    ],
  },
};

export const pageHints: Record<GuideHintKey, { label: string; text: string }> = {
  proposal_editor: {
    label: "立项书提示",
    text: "新建立项书默认仅自己可见；小Pai 起草的内容需你确认后才会保存。提交立项评审前需至少两种方案（或写明理由）。",
  },
  project_tasks: {
    label: "任务提示",
    text: "任务状态只有待开始、进行中、已完成，被外部等待卡住时显示受阻；点「开始」推进，做完点「完成任务」，指定了验收人的才需要验收。",
  },
  run_decisions: {
    label: "确认提示",
    text: "这里列出小Pai 起草的待确认内容，确认前不会改动业务数据；不需要的可以直接忽略。",
  },
  settings_admin: {
    label: "配置顺序",
    text: "建议按顺序完成：① 选好默认模型 → ② 发布品类研发流程 → ③ 邀请同事加入。",
  },
};
