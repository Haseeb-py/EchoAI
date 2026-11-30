"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { Card } from "@/components/ui/ui-components";
import LeadScorePanel from "@/components/shared/LeadScorePanel";
import { crmControl, dateTime, displayStatus, errorMessage } from "@/components/shared/CrmDirectory";
import { ApiError, apiGet, apiPost, apiPut, apiRequest } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";

type Task = {
  id: string; note: string; priority: string; status: string; due_at: string | null;
  completed_at: string | null; owner_name: string; due: boolean;
};
type Interaction = {
  id: string; status: string; outcome: string | null; summary: string; started_at: string;
  follow_up_recommendation: string; analysis_status?: string; can_retry_analysis: boolean; facts: Record<string, string | string[]>;
  analysis_pending: boolean;
  key_points: unknown; next_actions: unknown;
};
type Lead = {
  id: string; name: string; contact: string; summary: string; status: string; campaign_name: string;
  owner_name: string; editable: boolean; allowed_statuses: string[]; calls: Interaction[]; follow_ups: Task[];
  events: { id: string; action: string; previous_value: string | null; next_value: string | null; created_at: string }[];
};
type Transcript = { overall_sentiment: string | null; objections: unknown;
  turns: { sequence: number; speaker: string; transcript: string; sentiment: string | null; sentiment_score: number | null }[] };

function items(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && !!item.trim()) : [];
}

function InteractionCard({ path, call, reload, revision }: {
  path: string; call: Interaction; reload: () => Promise<void>; revision: number;
}) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<Transcript | null>(null);
  const [error, setError] = useState("");
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState("");
  useEffect(() => {
    if (!open) return;
    let disposed = false;
    apiGet<Transcript>(`${path}/calls/${call.id}`, getStoredAuthToken()).then(result => {
      if (!disposed) { setData(result); setError(""); }
    }).catch(err => { if (!disposed) setError(errorMessage(err)); });
    return () => { disposed = true; };
  }, [open, path, call.id, revision]);
  const facts = Object.entries(call.facts).filter(([, value]) => value.length > 0);
  const keyPoints = items(call.key_points);
  const actions = items(call.next_actions);
  async function retryAnalysis() {
    setRetrying(true);
    setRetryError("");
    try {
      await apiPost(`/api/voice/calls/${call.id}/complete-analysis`, {}, getStoredAuthToken());
      await reload();
    } catch (err) { setRetryError(errorMessage(err)); }
    finally { setRetrying(false); }
  }
  return <article className="rounded-xl border border-white/10 p-4 text-sm">
    <h3 className="font-semibold capitalize">{displayStatus(call.outcome || call.status)} · {dateTime(call.started_at)}</h3>
    <p className="mt-2">{call.summary || (call.analysis_pending ? "Generating call summary…" : "No call summary recorded.")}</p>
    {call.analysis_status === "unavailable" && <p className="mt-1 text-white/65">AI narrative analysis was unavailable for this interaction.</p>}
    {call.can_retry_analysis && <button type="button" className={`${crmControl} mt-2`} disabled={retrying} onClick={() => void retryAnalysis()}>
      {retrying ? "Retrying analysis…" : "Retry AI analysis"}
    </button>}
    {retryError && <p role="alert">{retryError}</p>}
    {keyPoints.length > 0 && <p className="mt-2"><strong>Key points</strong> {keyPoints.join(" · ")}</p>}
    {actions.length > 0 && <p className="mt-2"><strong>Next actions</strong> {actions.join(" · ")}</p>}
    {call.follow_up_recommendation && <p className="mt-2"><strong>Recommendation</strong> {call.follow_up_recommendation}</p>}
    {facts.length > 0 && <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
      {facts.map(([key, value]) => <div key={key} className="contents">
        <dt className="capitalize text-white/65">{displayStatus(key)}</dt>
        <dd className="break-words">{Array.isArray(value) ? value.join(" · ") : value}</dd>
      </div>)}
    </dl>}
    <button className={`${crmControl} mt-3`} type="button" onClick={() => setOpen(value => !value)} aria-expanded={open}>
      {open ? "Hide transcript" : "View transcript and sentiment"}
    </button>
    {open && <div className="mt-3 space-y-2">
      {error ? <p role="alert">{error}</p> : !data ? <p role="status">Loading transcript…</p> : <>
        <p><strong>Overall sentiment</strong> {data.overall_sentiment || "Unknown"}</p>
        {items(data.objections).length > 0 && <p><strong>Objections</strong> {items(data.objections).join(" · ")}</p>}
        {!data.turns.length && <p>No transcript was captured.</p>}
        {data.turns.map(turn => <p key={turn.sequence} className="rounded-lg bg-white/5 p-2">
          <span className="block capitalize text-white/65">{turn.speaker}{turn.sentiment && ` · ${turn.sentiment} (${turn.sentiment_score?.toFixed(2)})`}</span>
          <span className="whitespace-pre-wrap break-words">{turn.transcript}</span>
        </p>)}
      </>}
    </div>}
  </article>;
}

const blank = { date: "", note: "", priority: "normal" };
function localInput(iso: string | null) {
  if (!iso) return "";
  const date = new Date(iso);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
}

function FollowUps({ path, lead, reload }: { path: string; lead: Lead; reload: () => Promise<void> }) {
  const [form, setForm] = useState(blank);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  async function save(action: () => Promise<unknown>) {
    setBusy(true);
    setMessage("");
    try { await action(); await reload(); return true; }
    catch (error) { setMessage(errorMessage(error)); return false; }
    finally { setBusy(false); }
  }
  function schedule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const date = new Date(form.date);
    if (!Number.isFinite(date.getTime()) || date.getTime() <= Date.now()) {
      setMessage("Choose a future date and time.");
      return;
    }
    const payload = { due_at: date.toISOString(), note: form.note, priority: form.priority };
    const token = getStoredAuthToken();
    void save(() => editing ? apiPut(`${path}/follow-ups/${editing}`, payload, token)
      : apiPost(`${path}/follow-ups`, payload, token)).then(success => {
      if (success) { setForm(blank); setEditing(null); }
    });
  }
  return <Card className="p-4">
    <h2 className="text-lg font-semibold">Follow-ups</h2>
    {lead.editable && <form onSubmit={schedule} className="mt-3 grid gap-3">
      <label className="grid gap-1 text-sm">Reminder date and time (local)
        <input className={crmControl} type="datetime-local" required step={1} value={form.date} onChange={event => setForm({ ...form, date: event.target.value })} />
      </label>
      <label className="grid gap-1 text-sm">Follow-up note
        <textarea className={crmControl} required maxLength={2000} value={form.note} onChange={event => setForm({ ...form, note: event.target.value })} />
      </label>
      <label className="grid gap-1 text-sm">Priority
        <select className={crmControl} value={form.priority} onChange={event => setForm({ ...form, priority: event.target.value })}>
          <option value="low">Low</option><option value="normal">Normal</option><option value="high">High</option>
        </select>
      </label>
      <div className="flex flex-wrap gap-2">
        <button className={crmControl} type="submit" disabled={busy}>{editing ? "Save reminder" : "Schedule follow-up"}</button>
        {editing && <button className={crmControl} type="button" onClick={() => { setEditing(null); setForm(blank); }}>Discard changes</button>}
      </div>
    </form>}
    {message && <p role="alert" className="mt-2">{message}</p>}
    <div className="mt-3 space-y-2">
      {!lead.follow_ups.length && <p className="text-sm">No follow-ups recorded.</p>}
      {lead.follow_ups.map(task => <article key={task.id} className="rounded-lg border border-white/10 p-3 text-sm">
        <p className="font-semibold">{task.note}</p>
        <p className="mt-1 capitalize text-white/65">
          {task.status === "pending" && task.due_at && (task.due || Date.parse(task.due_at) <= now)
            ? "Due now" : task.status === "pending" && !task.due_at ? "Suggested · needs scheduling" : task.status}
          {" · "}{task.priority} priority · {task.owner_name}
        </p>
        {task.due_at && <p className="mt-1">{dateTime(task.due_at)}</p>}
        {task.completed_at && <p className="mt-1">Closed {dateTime(task.completed_at)}</p>}
        {task.status === "pending" && <div className="mt-2 flex flex-wrap gap-2">
          {lead.editable && <button className={crmControl} type="button" disabled={busy}
            onClick={() => { setEditing(task.id); setForm({ date: localInput(task.due_at), note: task.note, priority: task.priority }); }}>
            {task.due_at ? "Reschedule" : "Schedule suggestion"}
          </button>}
          {(["completed", "cancelled"] as const).map(status => <button className={crmControl} key={status} type="button" disabled={busy}
            onClick={() => void save(() => apiPut(`${path}/follow-ups/${task.id}/status`, { status }, getStoredAuthToken()))}>
            {status === "completed" ? "Complete follow-up" : "Cancel follow-up"}
          </button>)}
        </div>}
      </article>)}
    </div>
  </Card>;
}

export default function CrmLeadDetail({ leadId, basePath }: { leadId: string; basePath: string }) {
  const path = `/api/crm/leads/${leadId}`;
  const [lead, setLead] = useState<Lead | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const request = useRef<AbortController | null>(null);
  const reload = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    try {
      const result = await apiRequest<Lead>(path, { signal: controller.signal, cache: "no-store" }, getStoredAuthToken());
      if (controller.signal.aborted) return;
      setLead(result);
      setRevision(value => value + 1);
      setError("");
    } catch (err) {
      if (controller.signal.aborted) return;
      if (err instanceof ApiError && [401, 403, 404].includes(err.status)) setLead(null);
      setError(errorMessage(err));
    } finally {
      if (request.current === controller) request.current = null;
    }
  }, [path]);
  useEffect(() => {
    setLead(null);
    void reload();
    const timer = window.setInterval(() => {
      if (!request.current) void reload();
    }, 5000);
    return () => {
      window.clearInterval(timer);
      request.current?.abort();
    };
  }, [reload]);

  async function update(status: string) {
    setBusy(true);
    try { await apiPut(`${path}/status`, { status }, getStoredAuthToken()); await reload(); }
    catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  }
  return <div className="space-y-4">
    <div className="flex gap-2">
      <Link className={crmControl} href={basePath}>Back to leads</Link>
      <button className={crmControl} type="button" onClick={() => void reload()}>Refresh lead</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {!lead ? !error && <p role="status">Loading lead…</p> : <>
      <Card className="p-4">
        <h2 className="text-2xl font-semibold">{lead.name}</h2>
        <p className="mt-2 text-sm">{lead.contact || "No contact recorded"} · {lead.campaign_name} · {lead.owner_name}</p>
        <p className="mt-2 text-sm capitalize">Status · {displayStatus(lead.status)}</p>
        {lead.editable && <div className="mt-3 flex flex-wrap gap-2">
          {lead.allowed_statuses.map(status => <button className={`${crmControl} capitalize`} key={status} type="button" disabled={busy} onClick={() => void update(status)}>
            Mark {displayStatus(status)}
          </button>)}
        </div>}
        <p className="mt-3 text-sm">{lead.summary || "No lead summary recorded."}</p>
        <LeadScorePanel leadId={lead.id} revision={revision} />
      </Card>
      <FollowUps path={path} lead={lead} reload={reload} />
      <Card className="space-y-3 p-4">
        <h2 className="text-lg font-semibold">Interaction history</h2>
        {!lead.calls.length && <p>No calls are linked to this lead.</p>}
        {lead.calls.map(call => <InteractionCard key={call.id} path={path} call={call} reload={reload} revision={revision} />)}
      </Card>
      <Card className="p-4">
        <h2 className="text-lg font-semibold">Lead activity</h2>
        {!lead.events.length && <p className="mt-2">No status or assignment changes recorded.</p>}
        {lead.events.map(event => <p key={event.id} className="mt-2 text-sm">
          {dateTime(event.created_at)} · {event.action === "assignment" ? "Ownership changed" : `${event.action}: ${event.next_value ? displayStatus(event.next_value) : ""}`}
        </p>)}
      </Card>
    </>}
  </div>;
}
