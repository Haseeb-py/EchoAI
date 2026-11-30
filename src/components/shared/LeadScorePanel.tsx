"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";

type Snapshot = {
  id: string;
  score: number;
  version: string;
  scored_at: string;
  factors: { code: string; points: number }[];
};
type Detail = { current: Snapshot | null; history: Snapshot[] };

export default function LeadScorePanel({ leadId, onRecalculated, revision }: {
  leadId: string;
  onRecalculated?: (score: number) => void;
  revision?: number;
}) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const path = `/api/leads/${leadId}/score`;
  useEffect(() => {
    let disposed = false;
    apiGet<Detail>(path, getStoredAuthToken()).then(result => {
      if (!disposed) setDetail(result);
    }).catch(error => {
      if (!disposed) setMessage(error instanceof Error ? error.message : "Unable to load score.");
    });
    return () => { disposed = true; };
  }, [path, revision]);

  async function recalculate() {
    setBusy(true);
    setMessage("");
    try {
      const result = await apiPost<Detail>(`${path}/recalculate`, {}, getStoredAuthToken());
      setDetail(result);
      if (result.current) onRecalculated?.(result.current.score);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unable to recalculate score.");
    } finally {
      setBusy(false);
    }
  }

  const score = detail?.current;
  return <section className="mt-4 rounded-xl border border-white/10 bg-white/[0.025] p-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="font-semibold">{score ? `Lead score ${score.score}/100` : "Lead score"}</h3>
      <button type="button" disabled={busy || (!detail && !message)} onClick={() => void recalculate()}
        className="rounded-lg border border-white/15 px-3 py-1.5 text-sm disabled:opacity-50">Recalculate score</button>
    </div>
    {message && <p role="alert" className="mt-2 text-sm text-rose-300">{message}</p>}
    {!message && !detail && <p role="status" className="mt-2 text-sm">Loading score…</p>}
    {detail && !score && <p className="mt-2 text-sm">No calculated score yet.</p>}
    {score && <>
      <p className="mt-2 text-xs text-white/60">{score.version} · {score.scored_at.slice(0, 19).replace("T", " ")} UTC</p>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
        {score.factors.map(factor => <div className="contents" key={factor.code}>
          <dt className="capitalize">{factor.code.replaceAll("_", " ")}</dt>
          <dd className="text-right">{factor.points > 0 ? "+" : ""}{factor.points}</dd>
        </div>)}
      </dl>
      {detail.history.length > 1 && <details className="mt-3 text-sm">
        <summary className="cursor-pointer">Score history</summary>
        <ul className="mt-2 space-y-1">
          {detail.history.slice(1).map(item => <li key={item.id}>{item.score}/100 · {item.scored_at.slice(0, 19).replace("T", " ")} UTC</li>)}
        </ul>
      </details>}
    </>}
  </section>;
}
