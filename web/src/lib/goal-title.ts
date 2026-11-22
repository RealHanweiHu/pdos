// Guided runs start with a fixed entry line ("创建品类", parsed by the server) followed by what the
// person typed. Showing only the entry line made every such conversation look the same.
const ENTRY_LINES = new Set(["创建品类", "创建品类并调研竞品", "引导创建品类"]);

export function goalTitle(goal: string, fallback: string) {
  const [first = "", second = ""] = goal.split(/\n|【当前页面/).map(line => line.trim());
  if (!first) return fallback;
  if (!ENTRY_LINES.has(first) || !second) return first;
  const brief = Array.from(second);
  return `${first} · ${brief.length > 24 ? `${brief.slice(0, 24).join("")}…` : second}`;
}
