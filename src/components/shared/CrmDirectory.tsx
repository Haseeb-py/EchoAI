"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { Card } from "@/components/ui/ui-components";
import LeadScorePanel from "@/components/shared/LeadScorePanel";
import { apiGet, apiPost, apiPut } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";

export const crmControl = "rounded-lg border border-white/15 bg-[#191c28] px-3 py-2 text-sm text-white disabled:opacity-40 [color-scheme:dark]";
export const displayStatus = (status: string) => status.replaceAll("_", " ");
export const dateTime = (value: string) => new Date(value.endsWith("Z") || /[+-]\d\d:\d\d$/.test(value) ? value : value + "Z").toLocaleString();
export const errorMessage = (error: unknown) => error instanceof Error ? error.message : "CRM request failed.";

type Lead = {
  id: string; name: string; contact: string; status: string; summary: string;
  assigned_agent_id: string | null; campaign_id: string; last_interaction: string | null;
  temperature: string; score: number | null;
};
type Directory = { total: number; items: Lead[] };
type Option = { id: string; name: string; role: string; status: string; email?: string };
type Reminder = { id: string; lead_id: string; lead_name: string; note: string; due_at: string; priority: string };

function ReminderInbox({ basePath }: { basePath: string }) {
  const [data, setData] = useState<{ total: number; items: Reminder[] } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let disposed = false;
    let pending = false;
    async function load() {
      if (pending) return;
      pending = true;
      try {
        const result = await apiGet<{ total: number; items: Reminder[] }>("/api/crm/reminders", getStoredAuthToken());
        if (!disposed) { setData(result); setError(""); }
      } catch (err) {
        if (!disposed) setError(errorMessage(err));
      } finally { pending = false; }
    }
    void load();
    const timer = window.setInterval(load, 10000);
    return () => { disposed = true; window.clearInterval(timer); };
  }, []);
  return <Card className="p-4">
    <h2 className="font-semibold">Follow-up reminders</h2>
    <p role="status" className="mt-1 text-sm">{error || (data ? `${data.total} due` : "Checking reminders…")}</p>
    {data?.items.map(item => <div key={item.id} className="mt-2 border-t border-white/10 pt-2 text-sm">
      <Link href={`${basePath}/${item.lead_id}`} className="text-[#b9b7ff] underline">{item.lead_name}</Link>
      <span className="ml-2 text-white/60">{dateTime(item.due_at)} · {item.priority}</span>
      <p>{item.note}</p>
    </div>)}
  </Card>;
}

export default function CrmDirectory({ basePath, admin = false }: { basePath: string; admin?: boolean }) {
  const [search, setSearch] = useState("");
  const [temperature, setTemperature] = useState("");
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0);
  const [data, setData] = useState<Directory | null>(null);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [scoreId, setScoreId] = useState("");
  const [campaigns, setCampaigns] = useState<Option[]>([]);
  const [agents, setAgents] = useState<Option[]>([]);
  const [form, setForm] = useState({ name: "", contact: "", campaign_id: "", assigned_agent_id: "" });
  const [assignment, setAssignment] = useState({ campaign_id: "", agent_id: "" });
  const [assignmentMessage, setAssignmentMessage] = useState("");

  useEffect(() => {
    let disposed = false;
    setData(null);
    setLoadError("");
    const timer = window.setTimeout(async () => {
      const query = new URLSearchParams({ q: search.trim(), page: String(page), page_size: "20" });
      if (temperature) query.set("temperature", temperature);
      try {
        const result = await apiGet<Directory>(`/api/crm/leads?${query}`, getStoredAuthToken());
        if (!disposed) setData(result);
      } catch (err) {
        if (!disposed) setLoadError(errorMessage(err));
      }
    }, 200);
    return () => { disposed = true; window.clearTimeout(timer); };
  }, [search, temperature, page, reload]);

  useEffect(() => {
    if (!admin) return;
    let disposed = false;
    const token = getStoredAuthToken();
    Promise.all([apiGet<Option[]>("/api/admin/campaigns", token), apiGet<Option[]>("/api/admin/users", token)])
      .then(([allCampaigns, users]) => {
        if (disposed) return;
        setCampaigns(allCampaigns.filter(item => !["completed", "archived"].includes(item.status)));
        setAgents(users.filter(item => item.role === "agent" && item.status === "active"));
      }).catch(err => { if (!disposed) setActionError(errorMessage(err)); });
    return () => { disposed = true; };
  }, [admin]);

  async function save(action: () => Promise<unknown>) {
    setBusy(true);
    setActionError("");
    try { await action(); setReload(value => value + 1); }
    catch (err) { setActionError(errorMessage(err)); }
    finally { setBusy(false); }
  }

  function createLead(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void save(async () => {
      await apiPost("/api/admin/leads", { ...form, assigned_agent_id: form.assigned_agent_id || null }, getStoredAuthToken());
      setForm(current => ({ ...current, name: "", contact: "" }));
      setPage(1);
    });
  }

  function assignCampaign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAssignmentMessage("");
    void save(async () => {
      const result = await apiPost<{ campaign_status: string; contacts_assigned: number }>(`/api/admin/campaigns/${assignment.campaign_id}/assignments`, { agent_id: assignment.agent_id }, getStoredAuthToken());
      setAssignmentMessage(result.campaign_status === "active"
        ? `Campaign assigned; ${result.contacts_assigned} unassigned contact(s) assigned. The agent can see it after refreshing.`
        : `Campaign assigned; ${result.contacts_assigned} unassigned contact(s) assigned. Activate it before it appears to the agent.`);
    });
  }

  return <div className="space-y-4">
    {admin && <Card className="p-4">
      <h2 className="mb-3 font-semibold">Assign a campaign to an agent</h2>
      <form onSubmit={assignCampaign} className="flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm">Campaign<select className={crmControl} value={assignment.campaign_id} required onChange={event => setAssignment({ ...assignment, campaign_id: event.target.value })}>
          <option value="">Select a campaign</option>{campaigns.map(item => <option key={item.id} value={item.id}>{item.name} ({item.status})</option>)}
        </select></label>
        <label className="grid gap-1 text-sm">Agent ({agents.length} active)<select className={crmControl} value={assignment.agent_id} required onChange={event => setAssignment({ ...assignment, agent_id: event.target.value })}>
          <option value="">Select an agent</option>{agents.map(item => <option key={item.id} value={item.id}>{item.name} — {item.email}</option>)}
        </select></label>
        <button className={crmControl} disabled={busy} type="submit">Assign campaign</button>
      </form>
      {assignmentMessage && <p role="status" className="mt-3 text-sm text-white/70">{assignmentMessage}</p>}
    </Card>}
    {actionError && <p role="alert">{actionError}</p>}
    <ReminderInbox basePath={basePath} />
    {admin && <details className="rounded-xl border border-white/10 p-4">
      <summary className="cursor-pointer font-semibold">Add a contact / test lead</summary>
      <p className="mt-2 text-sm text-white/60">Real contacts require a name and phone number. For a quick browser-only test without a contact, use Quick Test in Voice Lab; it does not dial a phone number.</p>
      <form onSubmit={createLead} className="flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm">Lead name<input className={crmControl} value={form.name} required minLength={2} maxLength={200} onChange={event => setForm({ ...form, name: event.target.value })} /></label>
        <label className="grid gap-1 text-sm">Phone number<input className={crmControl} type="tel" required minLength={7} maxLength={30} placeholder="+92 300 1234567" value={form.contact} onChange={event => setForm({ ...form, contact: event.target.value })} /></label>
        <label className="grid gap-1 text-sm">Lead campaign<select className={crmControl} value={form.campaign_id} required onChange={event => setForm({ ...form, campaign_id: event.target.value })}>
          <option value="">Select a campaign</option>{campaigns.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <label className="grid gap-1 text-sm">Initial owner<select className={crmControl} value={form.assigned_agent_id} onChange={event => setForm({ ...form, assigned_agent_id: event.target.value })}>
          <option value="">Unassigned</option>{agents.map(item => <option key={item.id} value={item.id}>{item.name} — {item.email}</option>)}
        </select></label>
        <button className={crmControl} disabled={busy} type="submit">Create lead</button>
      </form>
    </details>}
    <div className="flex flex-wrap items-end gap-3">
      <label className="grid gap-1 text-sm">Search by name or contact<input className={crmControl} value={search} maxLength={200} onChange={event => { setSearch(event.target.value); setPage(1); }} /></label>
      <label className="grid gap-1 text-sm">Lead temperature<select className={crmControl} value={temperature} onChange={event => { setTemperature(event.target.value); setPage(1); }}>
        <option value="">All temperatures</option><option value="hot">Hot (70–100)</option><option value="warm">Warm (40–69)</option>
        <option value="cold">Cold (0–39)</option><option value="unscored">Unscored</option>
      </select></label>
      <button type="button" className={crmControl} onClick={() => setReload(value => value + 1)}>Refresh leads</button>
    </div>
    {loadError ? <p role="alert">{loadError}</p> : !data ? <p role="status">Loading leads…</p> : !data.items.length && <p role="status">No leads match the filters.</p>}
    {data?.items.map(lead => <Card key={lead.id} className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Link href={`${basePath}/${lead.id}`} className="font-semibold text-[#b9b7ff] underline">{lead.name}</Link>
          <p className="text-sm text-white/65">{lead.contact || "No contact recorded"}</p>
        </div>
        <div className="text-right text-sm capitalize">{displayStatus(lead.status)} · {lead.temperature}{lead.score === null ? "" : ` (${lead.score}/100)`}</div>
      </div>
      <p className="mt-2 text-xs text-white/55">{lead.last_interaction ? `Last interaction ${dateTime(lead.last_interaction)}` : "No interactions yet"}</p>
      {lead.summary && <p className="mt-2 text-sm">{lead.summary}</p>}
      {admin && <div className="mt-3 flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm">Assigned agent for {lead.name}
          <select className={crmControl} value={lead.assigned_agent_id ?? ""} disabled={busy || !campaigns.some(item => item.id === lead.campaign_id)}
            onChange={event => { const assigned_agent_id = event.target.value || null; void save(() => apiPut(`/api/admin/leads/${lead.id}`, { assigned_agent_id }, getStoredAuthToken())); }}>
            <option value="">Unassigned</option>
            {lead.assigned_agent_id && !agents.some(item => item.id === lead.assigned_agent_id) && <option value={lead.assigned_agent_id} disabled>Unavailable agent</option>}
            {agents.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        <button className={crmControl} type="button" onClick={() => setScoreId(scoreId === lead.id ? "" : lead.id)}>{scoreId === lead.id ? "Hide score details" : "Score details"}</button>
      </div>}
      {scoreId === lead.id && <LeadScorePanel leadId={lead.id} />}
    </Card>)}
    {data && (data.total > 0 || page > 1) && <nav aria-label="Lead pages" className="flex items-center gap-3 text-sm">
      <button className={crmControl} type="button" disabled={page === 1} onClick={() => setPage(value => value - 1)}>Previous page</button>
      <span>Page {page} of {Math.max(1, Math.ceil(data.total / 20))} · {data.total} leads</span>
      <button className={crmControl} type="button" disabled={page * 20 >= data.total} onClick={() => setPage(value => value + 1)}>Next page</button>
    </nav>}
  </div>;
}
