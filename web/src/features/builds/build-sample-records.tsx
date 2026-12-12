"use client";

import { useEffect, useState, type ComponentProps } from "react";
import { CustomerAcceptances } from "@/features/d47/customer-acceptances";
import { ToolTrials } from "@/features/d47/tool-trials";
import { projectBuildsPath } from "@/lib/project-build-scope";
import type { BuildList } from "@/lib/build-preparation-view";
import { Button } from "@/components/ui/button";

type Props = Omit<ComponentProps<typeof CustomerAcceptances>, "build"> & {
  projectId: string;
  panel: "tool-trials" | "customer-acceptances";
};

export function BuildSampleRecords({ api, projectId, product, panel, sources, originals }: Props) {
  const [builds, setBuilds] = useState<BuildList["items"] | null>(null);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    api<BuildList>(projectBuildsPath(product.id, projectId)).then(result => {
      if (active) setBuilds(result.items);
    }).catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [api, product.id, projectId, attempt]);
  if (error) return <p role="alert">{error} <Button size="xs" variant="outline" onClick={() => { setError(""); setAttempt(n => n + 1); }}>重新读取</Button></p>;
  if (!builds) return <p role="status">正在读取试制轮次…</p>;
  if (!builds.length) return <p className="subtle">项目还没有试制轮次。</p>;
  const build = builds.find(row => row.id === selected) ?? builds[0];
  return <div className="space-y-4">
    <label>试制轮次<select value={build.id} onChange={event => setSelected(event.target.value)}>
      {builds.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
    </select></label>
    {panel === "tool-trials" ? <ToolTrials key={build.id} {...{ api, product, build }}/> :
      <CustomerAcceptances key={build.id} {...{ api, product, build, sources, originals }}/>}
  </div>;
}
