import type { CommitmentView } from "@/lib/supply-commitments";

/** P279 / D974: shortage lines the owner lists when confirming kit by name. */
export type KitShortage = { material: string; quantity?: string | null; unit?: string | null; note?: string | null };

/** One shortage per line: "物料 数量 单位", quantity and unit optional. */
export function parseShortages(text: string): KitShortage[] {
  return text.split("\n").map(line => line.trim()).filter(Boolean).slice(0, 200).map(line => {
    const parts = line.split(/\s+/);
    const last = parts.length >= 3 && /^[0-9]+(\.[0-9]+)?$/.test(parts[parts.length - 2]) ? 2 : parts.length >= 2 && /^[0-9]+(\.[0-9]+)?$/.test(parts[parts.length - 1]) ? 1 : 0;
    if (!last) return { material: line.slice(0, 200) };
    const material = parts.slice(0, parts.length - last).join(" ").slice(0, 200);
    return last === 2 ? { material, quantity: parts[parts.length - 2].slice(0, 40), unit: parts[parts.length - 1].slice(0, 40) } : { material, quantity: parts[parts.length - 1].slice(0, 40) };
  });
}


/** The confirmed shortages back as editable lines, so re-confirming starts from them. */
export function shortageText(rows: KitShortage[]): string {
  return rows.map(row => [row.material, row.quantity, row.unit].filter(Boolean).join(" ")).join("\n");
}

export type KitCommitmentRef = { commitment_id: string; revision: number };

/** Open commitments of this build the owner may cite, newest promise first is not implied. */
export function citableCommitments(commitments: CommitmentView[], buildId: string): CommitmentView[] {
  return commitments.filter(item => item.build_id === buildId && item.state === "open");
}

/** The exact revisions the owner ticked; a commitment no longer listed is dropped, never guessed. */
export function commitmentRefs(selected: ReadonlySet<string>, commitments: CommitmentView[]): KitCommitmentRef[] {
  return commitments.filter(item => selected.has(item.commitment_id)).map(item => ({ commitment_id: item.commitment_id, revision: item.revision }));
}
