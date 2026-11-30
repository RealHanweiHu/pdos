// Guided runs start with a fixed entry line ("创建品类", parsed by the server) followed by what the
// person typed. Showing only the entry line made every such conversation look the same.
const ENTRY_LINES = new Set(["创建品类", "创建品类并调研竞品", "引导创建品类"]);

const TITLE_MAX = 30;
// "（task_id=…, revision=3，目标：…）": machine references a prefilled prompt carries for 小Pai, not for a title.
const REFERENCE = /[（(][^（）()]*(?:_id\s*=|[0-9a-f]{8}-[0-9a-f]{4}-)[^（）()]*[）)]/gi;
const cut = (text: string, max: number) => { const chars = Array.from(text); return chars.length > max ? `${chars.slice(0, max).join("")}…` : text; };

/**
 * A conversation's name in lists (P6): the first sentence of what the person asked, without
 * machine references, cut to a line. The whole prompt used to be the title.
 */
export function goalTitle(goal: string, fallback: string) {
  const [first = "", second = ""] = goal.split(/\n|【当前页面/).map(line => line.trim());
  if (!first) return fallback;
  if (ENTRY_LINES.has(first) && second) return `${first} · ${cut(second, 24)}`;
  const plain = first.replace(REFERENCE, "").replace(/\s+/g, " ").trim() || first;
  const sentence = plain.split(/(?<=[。？！?!；;])/)[0].replace(/[。；;]$/, "").trim() || plain;
  return cut(sentence, TITLE_MAX);
}
