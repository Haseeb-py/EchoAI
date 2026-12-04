"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, CheckCircle2, RefreshCw, Siren, UserRound } from "lucide-react";
import { SupervisorScreenShell } from "@/components/supervisor/SupervisorScreenShell";
import { Badge, Card } from "@/components/ui/ui-components";
import { apiGet, apiPost } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";
import { useSupervisorRefreshSeconds } from "@/components/supervisor/useSupervisorRefreshSeconds";
import { LiveKitSessionPanel } from "@/components/dashboard/LiveKitSessionPanel";
import type { CallSupervision } from "@/lib/call-supervision";

type Call = { id: string; campaign_name: string; lead_name: string; status: string; takeover_active: boolean; takeover_pending: boolean; started_at: string; current_node_id: string | null; completed_node_ids: string[]; turns: { sequence: number; speaker: string; transcript: string; occurred_at: string }[] };

export default function PersistedSupervisorCallCockpitPage({ callId }: { callId: string }) {
  const [call, setCall] = useState<Call | null>(null);
  const [alert, setAlert] = useState<CallSupervision["alert"]>(null);
  const [mayJoin, setMayJoin] = useState(false);
  const [note, setNote] = useState("");
  const [whisper, setWhisper] = useState("");
  const [message, setMessage] = useState("Loading persisted call and escalation state.");
  const [busy, setBusy] = useState(false);
  const refreshSeconds = useSupervisorRefreshSeconds();
  const load = useCallback(async () => {
    try {
      const token = getStoredAuthToken();
      const [nextCall, supervision] = await Promise.all([
        apiGet<Call>(`/api/calls/${callId}`, token), apiGet<CallSupervision>(`/api/calls/${callId}/supervision`, token),
      ]);
      setCall({ ...nextCall, status: supervision.status, takeover_active: supervision.takeover_active, takeover_pending: supervision.takeover_pending });
      setAlert(supervision.alert);
      setMayJoin(supervision.may_join);
      setMessage(nextCall.status === "active" ? "Live transcript and escalation state refresh every five seconds." : "This completed call remains available for audit review.");
    } catch (error) { setMessage(error instanceof Error ? error.message : "Unable to load the supervisor call cockpit."); }
  }, [callId]);
  useEffect(() => { void load(); const timer = window.setInterval(() => void load(), refreshSeconds * 1000); return () => window.clearInterval(timer); }, [load, refreshSeconds]);
  const action = async (name: "acknowledge" | "takeover" | "resolve") => {
    if (!alert) return;
    try { setBusy(true); await apiPost(`/api/supervisor/alerts/${alert.id}/${name}`, { note: note.trim() }, getStoredAuthToken()); setNote(""); setMessage(`Escalation ${name === "takeover" ? "marked for takeover" : `${name}d`} with an audit event.`); await load(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Unable to update escalation."); } finally { setBusy(false); }
  };
  const sendWhisper = async () => {
    if (!whisper.trim()) return;
    try { setBusy(true); await apiPost(`/api/calls/${callId}/supervisor-messages`, { message: whisper.trim() }, getStoredAuthToken()); setWhisper(""); setMessage("Private guidance sent to the assigned agent; it is never shown to the customer."); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Unable to send private guidance."); } finally { setBusy(false); }
  };
  return <SupervisorScreenShell activeKey="activity" contextLabel="Live Call Cockpit" eyebrow="Supervisor / Persisted Call" title="Call Cockpit" description="Review the live transcript, listen without publishing audio, and perform audited escalation actions.">
    <div className="mb-4 flex flex-wrap justify-between gap-3"><Link href="/supervisor/activity" className={buttonClass}><ArrowLeft size={14} /> Back to activity</Link><button type="button" onClick={() => void load()} className={buttonClass}><RefreshCw size={14} /> Refresh</button></div>
    <p className="mb-4 rounded-[12px] border border-white/[0.06] bg-white/[0.025] px-4 py-3 text-[12px] text-white/60">{message}</p>
    {call ? <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.15fr_0.85fr]">
      <Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5"><div className="flex flex-wrap items-start justify-between gap-3"><div><div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-white/38">{call.campaign_name}</div><h2 className="mt-1 text-[29px] font-semibold tracking-[-0.03em] text-white">{call.lead_name}</h2><div className="mt-1 text-[12px] text-white/48">Started {new Date(call.started_at).toLocaleString()}</div></div><Badge color={call.status === "active" ? "success" : "primary"}>{call.status.toUpperCase()}</Badge></div><div className="mt-5 max-h-[600px] space-y-2 overflow-y-auto rounded-[14px] border border-white/[0.06] bg-black/20 p-3">{call.turns.map((turn) => <div key={turn.sequence} className={turn.speaker === "ai" ? aiBubble : customerBubble}><div className="mb-1 text-[9px] font-semibold uppercase tracking-[0.14em] text-white/42">{turn.speaker} / {new Date(turn.occurred_at).toLocaleTimeString()}</div>{turn.transcript}</div>)}{!call.turns.length ? <div className="text-[13px] text-white/48">No transcript turns have been submitted yet.</div> : null}</div></Card>
      <Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5"><div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-white/38">Call state</div><div className="mt-4 space-y-3"><div className={mini}>Current node: <span className="text-white">{call.current_node_id || "Not available"}</span></div><div className={mini}>Completed nodes: <span className="text-white">{call.completed_node_ids.join(", ") || "None yet"}</span></div></div>{call.status === "active" ? <><div className="mt-5 text-[10px] font-semibold uppercase tracking-[0.16em] text-[#8fdde0]">Live monitoring</div>{!call.takeover_active ? <LiveKitSessionPanel callId={call.id} mode="observer" /> : null}<div className="mt-4 text-[10px] font-semibold uppercase tracking-[0.16em] text-[#d9d8ff]">Private agent guidance</div><div className="mt-2 flex gap-2"><input value={whisper} onChange={(event) => setWhisper(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void sendWhisper(); }} placeholder="Visible to the agent only" className="min-w-0 flex-1 rounded-[10px] border border-white/[0.08] bg-[#191c28] px-3 py-2 text-[12px] text-white outline-none" /><button type="button" disabled={busy || !whisper.trim()} onClick={() => void sendWhisper()} className={buttonClass}>Send</button></div></> : null}{alert ? <><div className="mt-5 flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-[#f8dc9b]"><Siren size={14} /> Persisted escalation</div><div className="mt-2 rounded-[13px] border border-[#f6c56f]/18 bg-[#2a2317] p-3 text-[12px] leading-6 text-[#f8dc9b]">{alert.reason}<div className="mt-2">{alert.severity.toUpperCase()} / {alert.status} / {call.takeover_active ? "takeover active" : call.takeover_pending ? "waiting for supervisor audio" : "no takeover"}</div></div><textarea value={note} onChange={(event) => setNote(event.target.value)} placeholder="Optional audit note" className="mt-3 h-20 w-full rounded-[12px] border border-white/[0.08] bg-[#191c28] px-3 py-2 text-[13px] text-white outline-none" /><div className="mt-3 grid grid-cols-3 gap-2"><button type="button" disabled={busy || alert.status !== "new"} onClick={() => void action("acknowledge")} className={buttonClass}>Acknowledge</button><button type="button" disabled={busy || call.status !== "active" || alert.status === "resolved" || call.takeover_active || call.takeover_pending} onClick={() => void action("takeover")} className={buttonClass}><UserRound size={13} /> Takeover</button><button type="button" disabled={busy || alert.status === "resolved"} onClick={() => void action("resolve")} className={resolveButton}><CheckCircle2 size={13} /> Resolve</button></div>{mayJoin && call.status === "active" ? <LiveKitSessionPanel callId={call.id} mode="supervisor" /> : null}</> : <div className="mt-5 rounded-[13px] border border-white/[0.06] bg-white/[0.02] p-3 text-[12px] leading-6 text-white/60">No escalation is linked to this call.</div>}</Card>
    </div> : <Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5"><div className="text-[13px] text-white/62">The requested call is not available.</div></Card>}
  </SupervisorScreenShell>;
}

const buttonClass = "inline-flex h-10 items-center justify-center gap-2 rounded-[10px] border border-white/12 bg-white/[0.03] px-3 text-[10px] font-semibold uppercase tracking-[0.1em] text-white/74 hover:bg-white/[0.06] disabled:opacity-40";
const resolveButton = "inline-flex h-10 items-center justify-center gap-2 rounded-[10px] bg-[#b9b7ff] px-3 text-[10px] font-semibold uppercase tracking-[0.1em] text-[#20264b] hover:bg-[#c8c6ff] disabled:opacity-40";
const mini = "rounded-[11px] border border-white/[0.06] bg-white/[0.02] px-3 py-2 text-[12px] text-white/60";
const customerBubble = "rounded-[12px] border border-white/[0.06] bg-white/[0.03] px-3 py-2.5 text-[13px] leading-6 text-white/78";
const aiBubble = "rounded-[12px] border border-[#8fdde0]/18 bg-[#8fdde0]/[0.08] px-3 py-2.5 text-[13px] leading-6 text-[#e1fbfd]";
