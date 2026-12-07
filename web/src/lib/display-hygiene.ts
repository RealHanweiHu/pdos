// D849: page text never shows the machine's own words. This scans page source for five ways
// raw values have reached people (audit 2026-12-06, root cause B):
//   json-in-text     {JSON.stringify(...)} rendered as page content
//   pretty-json      JSON.stringify(value, null, 2): a JSON document shown or edited by hand
//   raw-fallback     labels[x] ?? x: an unknown code shown as itself (use labelOf)
//   record-revision  v{x.revision}: a record's save counter shown as a version
//   id-in-text       {x.id} / {x.sha256} / {x.digest}, sliced or not, as page content
// Existing hits are listed in display-hygiene-baseline.json. A file may only go down; a new
// file starts at zero. When you clear hits, lower or delete its entry in the same change.
// Technical details for support go into a collapsed “技术详情” built from lib helpers, not here.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

export const RULES: Record<string, RegExp> = {
  "json-in-text": /(?<![=\w$])\{\s*JSON\.stringify\(/g,
  "pretty-json": /JSON\.stringify\([^;]*?,\s*null,\s*2\)/g,
  "raw-fallback": /\b[\w.]+\[([\w.?]+)\]\s*\?\?\s*(?:String\()?\1\b(?!\s*[[(.])/g,
  "record-revision": /v\{[^{}]*\brevision\b[^{}]*\}/g,
  "id-in-text": /(?<![=\w$])\{[\w?.]*(?:\.id|_id|sha256|digest)(?:\.slice\(0,\s*\d+\))?\}/g,
};

const src = fileURLToPath(new URL("..", import.meta.url));

function pages(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) { if (name !== "ui-lab" && name !== "node_modules") pages(path, out); }
    else if (name.endsWith(".tsx") && !name.includes(".test.")) out.push(path);
  }
  return out;
}

export function scan(): Record<string, Record<string, number>> {
  const found: Record<string, Record<string, number>> = Object.fromEntries(Object.keys(RULES).map(rule => [rule, {}]));
  for (const path of [...pages(join(src, "features")), ...pages(join(src, "app")), ...pages(join(src, "components"))]) {
    const text = readFileSync(path, "utf8"), file = relative(src, path).split("\\").join("/");
    for (const [rule, pattern] of Object.entries(RULES)) {
      const count = text.match(pattern)?.length ?? 0;
      if (count) found[rule][file] = count;
    }
  }
  return found;
}
