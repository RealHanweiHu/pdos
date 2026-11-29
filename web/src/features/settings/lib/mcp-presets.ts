/** Pre-built Draft 2020-12 tool schema presets for official DingTalk Todo MCP (P220). */

import type { McpTool } from "./mcp-management";

export type McpPreset = {
  id: string;
  label: string;
  connectorKey: string;
  endpointPlaceholder: string;
  reasonHint: string;
  tools: McpTool[];
};

export const DINGTALK_TODO_MCP_PRESET: McpPreset = {
  id: "dingtalk-todo",
  label: "钉钉官方待办 MCP（mcp.dingtalk.com）",
  connectorKey: "dingtalk-todo",
  endpointPlaceholder: "https://mcp.dingtalk.com/...（粘贴钉钉 MCP 广场 Streamable HTTP 地址）",
  reasonHint: "准入钉钉官方待办 MCP，供小Pai 在授权技能范围内读取和核对个人待办。",
  tools: [
    {
      name: "queryTasks",
      kind: "read",
      description: "查询当前用户的钉钉待办列表（支持按完成状态与分页令牌筛选）。",
      input_schema: {
        type: "object",
        properties: {
          isDone: { type: "boolean", description: "是否已完成；不传则查全部" },
          nextToken: { type: "string", description: "分页游标" },
        },
        additionalProperties: false,
      },
    },
    {
      name: "createTask",
      kind: "write",
      description: "在钉钉创建一条新的待办任务（外部写入，须明确授权并核对内容）。",
      input_schema: {
        type: "object",
        required: ["subject"],
        properties: {
          subject: { type: "string", minLength: 1, maxLength: 500, description: "待办标题" },
          description: { type: "string", maxLength: 2000, description: "待办补充说明" },
          dueTime: { type: "integer", description: "截止时间毫秒时间戳" },
          priority: { type: "integer", enum: [10, 20, 30, 40], description: "优先级" },
        },
        additionalProperties: false,
      },
    },
    {
      name: "updateTask",
      kind: "write",
      description: "更新钉钉已有待办的标题、说明、截止时间或完成状态（外部写入）。",
      input_schema: {
        type: "object",
        required: ["taskId"],
        properties: {
          taskId: { type: "string", minLength: 1, maxLength: 200, description: "钉钉待办 ID" },
          subject: { type: "string", minLength: 1, maxLength: 500 },
          description: { type: "string", maxLength: 2000 },
          dueTime: { type: "integer" },
          done: { type: "boolean" },
        },
        additionalProperties: false,
      },
    },
    {
      name: "deleteTask",
      kind: "write",
      description: "删除指定 ID 的钉钉待办任务（外部写入，谨慎授权）。",
      input_schema: {
        type: "object",
        required: ["taskId"],
        properties: {
          taskId: { type: "string", minLength: 1, maxLength: 200, description: "钉钉待办 ID" },
        },
        additionalProperties: false,
      },
    },
  ],
};
