import { useSyncExternalStore } from "react";

/** Settings sections as the sidebar lists them in settings (2026-11-25 design): one personal group, one workspace group. */
export function settingsSections(administrator: boolean): { group: string; items: (readonly [string, string])[] }[] {
  return [
    { group: "我自己", items: [["preferences", "个人偏好"]] },
    { group: "工作区", items: [...(administrator ? [["accounts", "账户与邀请"] as const] : []), ["members", "成员与范围"], ["professional-grants", "专业职责与资格"], ["roles", "项目角色"], ["calendar", "工作日历"], ["frameworks", "研发流程模板"], ["pai", "小Pai与模型"], ["integrations", "集成与治理"]] },
  ];
}
/** The open section lives in the URL (`?settings=`), so the sidebar and the page stay in step and a reload keeps it. */
const SETTINGS_EVENT = "pdos:settings-section";
const readSection = () => new URLSearchParams(window.location.search).get("settings") ?? "preferences";
function subscribeSection(callback: () => void) { window.addEventListener(SETTINGS_EVENT, callback); window.addEventListener("popstate", callback); return () => { window.removeEventListener(SETTINGS_EVENT, callback); window.removeEventListener("popstate", callback); }; }
export function useSettingsSection(): string { return useSyncExternalStore(subscribeSection, readSection, () => "preferences"); }
export function chooseSettingsSection(id: string) {
  const params = new URLSearchParams(window.location.search);
  if (id === "preferences") params.delete("settings"); else params.set("settings", id);
  window.history.replaceState(null, "", `?${params}`);
  window.dispatchEvent(new Event(SETTINGS_EVENT));
}
