"use client";

import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Mic, Phone, Send, Siren, Square } from "lucide-react";
import { AgentScreenShell } from "@/components/dashboard/AgentScreenShell";
import { Badge, Card } from "@/components/ui/ui-components";
import { apiGet, apiPost, apiRequest } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";
import { LiveKitSessionPanel } from "@/components/dashboard/LiveKitSessionPanel";
import { useCallSupervision } from "@/lib/call-supervision";

type Campaign = { id: string; name: string; product: string; status: string };
type Lead = { id: string; name: string; contact: string; campaign_id: string };
type ActiveCall = { id: string; campaign_id: string; lead_id: string | null; status: string };
type VoiceResult = { transcript: string; reply: string; audio_base64: string; next_customer_sequence: number; current_node_id: string | null; escalation: { reason: string; severity: string } | null };

export default function TemporaryVoiceLabPage() {
  const searchParams = useSearchParams();
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [leads, setLeads] = useState<Lead[]>([]);
  const [campaignId, setCampaignId] = useState("");
  const [leadId, setLeadId] = useState("");
  const [callId, setCallId] = useState<string | null>(null);
  const supervision = useCallSupervision(callId);
  const canOperate = !supervision || (supervision.status === "active" && !supervision.takeover_active);
  const supervisorNotice = supervision?.takeover_active
    ? `Call transferred to ${supervision.supervisor_name ?? "a supervisor"}.`
    : supervision?.takeover_pending
      ? "A supervisor is joining. Stay on the call until the transfer is confirmed."
      : supervision?.alert && supervision.alert.status !== "resolved"
        ? `Call escalated: ${supervision.alert.reason}. ${supervision.alert.status === "acknowledged" ? "A supervisor has acknowledged the alert." : "Waiting for a supervisor."}`
        : null;
  const [sequence, setSequence] = useState(0);
  const [text, setText] = useState("");
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("Choose an active campaign. Select an assigned lead for a regular session, or use Quick Test without a lead. Neither option dials a phone number; voice and AI services may incur charges.");
  const [turns, setTurns] = useState<Array<{ speaker: string; text: string }>>([]);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);

  useEffect(() => {
    if (!callId || !supervision || supervision.status === "active") return;
    const release = window.setTimeout(() => {
      setRecording(false);
      setCallId(null);
      setMessage(`The previous call ${supervision.status}. You can start a new call.`);
    }, 0);
    return () => window.clearTimeout(release);
  }, [callId, supervision?.status]);

  useEffect(() => { void (async () => { try { const token = getStoredAuthToken(); const [data, nextLeads, activeCalls] = await Promise.all([apiGet<Campaign[]>("/api/agent/campaigns", token), apiGet<Lead[]>("/api/agent/leads", token), apiGet<ActiveCall[]>("/api/calls?status_filter=active", token)]); const requestedCampaignId = searchParams.get("campaignId"); const requestedLeadId = searchParams.get("leadId"); const requestedCallId = searchParams.get("callId"); const recovered = requestedCallId ? activeCalls.find((call) => call.id === requestedCallId) : activeCalls.length === 1 ? activeCalls[0] : undefined; const nextCampaignId = recovered?.campaign_id || (data.some((campaign) => campaign.id === requestedCampaignId) ? requestedCampaignId! : data[0]?.id || ""); const campaignLeads = nextLeads.filter((lead) => lead.campaign_id === nextCampaignId); setCampaigns(data); setLeads(nextLeads); setCampaignId(nextCampaignId); setLeadId(recovered?.lead_id || (campaignLeads.some((lead) => lead.id === requestedLeadId) ? requestedLeadId! : campaignLeads[0]?.id || "")); if (recovered) { setCallId(recovered.id); setMessage("Recovered your active call. Reconnect audio or complete this call before starting another."); } else if (activeCalls.length > 1) setMessage("More than one active call exists. Open the intended call from its launcher before starting another."); else if (requestedLeadId) setMessage("Campaign and lead were selected by the launcher. Start the temporary call when ready."); } catch (error) { setMessage(error instanceof Error ? error.message : "Unable to load active campaigns and assigned leads."); } })(); }, [searchParams]);
  const campaignLeads = leads.filter((lead) => lead.campaign_id === campaignId);

  const handleResult = (result: VoiceResult) => {
    setTurns((current) => [...current, { speaker: "Customer", text: result.transcript }, { speaker: "EchoAI", text: result.reply }]);
    setSequence(result.next_customer_sequence);
    setMessage(result.escalation ? `Escalation: ${result.escalation.reason}` : `Reply generated at node ${result.current_node_id || "unknown"}.`);
    const audio = new Audio(`data:audio/mpeg;base64,${result.audio_base64}`);
    void audio.play().catch(() => setMessage("Reply generated. Browser autoplay was blocked; interact with the page and try another turn."));
  };

  const startCall = async (quickTest = false) => { if (!campaignId || (!quickTest && !leadId)) return setMessage("Select an active campaign and an assigned lead, or choose Quick Test."); try { setBusy(true); const created = await apiPost<{ id: string }>("/api/calls", { campaign_id: campaignId, lead_id: quickTest ? null : leadId, is_test: quickTest }, getStoredAuthToken()); setCallId(created.id); setSequence(0); setTurns([]); setMessage(quickTest ? "Quick test started without a lead. Speak or send a text turn; no phone number is dialed." : "Temporary call started. Speak or send a text turn."); } catch (error) { setMessage(error instanceof Error ? error.message : "Unable to start call."); } finally { setBusy(false); } };
  const sendText = async () => { if (!callId || !text.trim()) return; try { setBusy(true); const result = await apiPost<VoiceResult>(`/api/voice/calls/${callId}/text-turn`, { campaign_id: campaignId, sequence, transcript: text.trim() }, getStoredAuthToken()); setText(""); handleResult(result); } catch (error) { setMessage(error instanceof Error ? error.message : "Unable to process text turn."); } finally { setBusy(false); } };
  const stopRecording = () => recorderRef.current?.stop();
  const recordTurn = async () => { if (!callId) return; try { const stream = await navigator.mediaDevices.getUserMedia({ audio: true }); const recorder = new MediaRecorder(stream); recorderRef.current = recorder; chunksRef.current = []; recorder.ondataavailable = (event) => { if (event.data.size) chunksRef.current.push(event.data); }; recorder.onstop = async () => { stream.getTracks().forEach((track) => track.stop()); setRecording(false); const form = new FormData(); form.append("campaign_id", campaignId); form.append("sequence", String(sequence)); form.append("audio", new Blob(chunksRef.current, { type: recorder.mimeType || "audio/webm" }), "turn.webm"); try { setBusy(true); const result = await apiRequest<VoiceResult>(`/api/voice/calls/${callId}/audio-turn`, { method: "POST", body: form }, getStoredAuthToken()); handleResult(result); } catch (error) { setMessage(error instanceof Error ? error.message : "Unable to process recorded audio."); } finally { setBusy(false); } }; recorder.start(); setRecording(true); setMessage("Recording. Click Stop Recording when you finish speaking."); } catch { setMessage("Microphone access was not granted. Use the text fallback below."); } };
  const completeCall = async () => { if (!callId) return; try { setBusy(true); await apiPost(`/api/voice/calls/${callId}/complete-analysis`, undefined, getStoredAuthToken()); setMessage("Call completed and prompt-engineered analysis saved to history."); setCallId(null); } catch (error) { setMessage(error instanceof Error ? error.message : "Unable to complete call analysis."); } finally { setBusy(false); } };
  const requestSupervisor = async () => { if (!callId) return; try { setBusy(true); const alert = await apiPost<{ reason: string }>(`/api/calls/${callId}/escalate`, { note: "Agent requested supervisor assistance from the voice lab." }, getStoredAuthToken()); setMessage(`Supervisor escalation requested: ${alert.reason}`); } catch (error) { setMessage(error instanceof Error ? error.message : "Unable to request supervisor assistance."); } finally { setBusy(false); } };

  return <AgentScreenShell activeKey="live" contextLabel="Temporary Voice" eyebrow="Agent / Deepgram + Groq Bridge" title="Voice Lab" description="Temporary browser microphone bridge. This adapter will be replaced by the production 3A streaming pipeline.">{supervision && supervisorNotice && <p role="status" className="mb-4 rounded-xl border border-amber-300/30 bg-amber-400/10 px-4 py-3 text-sm text-amber-100">{supervisorNotice}</p>}<p className="mb-4 rounded-[12px] border border-white/[0.06] bg-white/[0.025] px-4 py-3 text-[12px] text-white/60">{message}</p><div className="grid grid-cols-1 gap-4 xl:grid-cols-[0.8fr_1.2fr]"><Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5"><div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-white/38">Call Setup</div><select value={campaignId} disabled={Boolean(callId)} onChange={(event) => { const nextCampaignId = event.target.value; setCampaignId(nextCampaignId); setLeadId(leads.find((lead) => lead.campaign_id === nextCampaignId)?.id || ""); }} className="mt-4 w-full rounded-[12px] border border-white/[0.08] bg-[#191c28] px-3 py-3 text-[13px] text-white"><option value="">Select active campaign</option>{campaigns.map((campaign) => <option key={campaign.id} value={campaign.id}>{campaign.name}</option>)}</select><select value={leadId} disabled={Boolean(callId) || !campaignId} onChange={(event) => setLeadId(event.target.value)} className="mt-3 w-full rounded-[12px] border border-white/[0.08] bg-[#191c28] px-3 py-3 text-[13px] text-white"><option value="">Select assigned lead</option>{campaignLeads.map((lead) => <option key={lead.id} value={lead.id}>{lead.name}{lead.contact ? ` / ${lead.contact}` : ""}</option>)}</select>{callId ? <><div className="mt-4 flex items-center justify-between"><Badge color="success">{supervision?.status === "active" || !supervision ? "CALL ACTIVE" : supervision.status.toUpperCase()}</Badge><span className="text-[11px] text-white/48">{callId.slice(0, 8)}</span></div><button type="button" disabled={busy || !canOperate} onClick={completeCall} className={dangerBtn}><Phone size={15} /> Complete Call</button><button type="button" disabled={busy || !canOperate} onClick={requestSupervisor} className={ghostBtn}><Siren size={15} /> Request Supervisor</button></> : <div className="flex flex-wrap gap-2"><button type="button" disabled={busy || !campaignId || !leadId} onClick={() => void startCall(false)} className={solidBtn}><Phone size={15} /> Start Temporary Call</button><button type="button" disabled={busy || !campaignId} onClick={() => void startCall(true)} className={solidBtn}><Phone size={15} /> Quick Test (No Lead)</button></div>}</Card><Card className="!rounded-[18px] !border-white/[0.06] !bg-[#111420] !p-5"><div className="flex items-center justify-between"><div><div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-white/38">Conversation</div><div className="mt-1 text-[15px] font-semibold text-white">Deepgram STT to Groq to Deepgram TTS</div></div>{recording ? <Badge color="tertiary">RECORDING</Badge> : null}</div><div className="mt-4 max-h-[260px] space-y-2 overflow-y-auto rounded-[14px] border border-white/[0.06] bg-black/20 p-3">{turns.map((turn, index) => <div key={index} className={turn.speaker === "EchoAI" ? aiBubble : customerBubble}><div className="mb-1 text-[9px] font-semibold uppercase tracking-[0.14em] text-white/42">{turn.speaker}</div>{turn.text}</div>)}{!turns.length ? <div className="text-[13px] text-white/48">Start a call to send the first turn.</div> : null}</div><div className="mt-4 grid gap-2 sm:grid-cols-2"><button type="button" disabled={!callId || busy || recording || !canOperate} onClick={recordTurn} className={ghostBtn}><Mic size={15} /> Record Turn</button><button type="button" disabled={!recording} onClick={stopRecording} className={ghostBtn}><Square size={14} /> Stop Recording</button></div><div className="mt-3 flex gap-2"><input value={text} disabled={!callId || busy || !canOperate} onChange={(event) => setText(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void sendText(); }} placeholder="Text fallback: type what the customer says" className="min-w-0 flex-1 rounded-[11px] border border-white/[0.08] bg-[#191c28] px-3 py-2.5 text-[13px] text-white outline-none" /><button type="button" disabled={!callId || busy || !text.trim() || !canOperate} onClick={() => void sendText()} className={solidBtn}><Send size={14} /> Send</button></div></Card></div><LiveKitSessionPanel key={callId ?? "new-call"} callId={callId} supervision={supervision} /></AgentScreenShell>;
}

const solidBtn = "mt-4 inline-flex h-10 items-center justify-center gap-2 rounded-[10px] bg-[#b9b7ff] px-4 text-[11px] font-semibold uppercase tracking-[0.1em] text-[#20264b] hover:bg-[#c8c6ff] disabled:cursor-not-allowed disabled:opacity-40";
const dangerBtn = "mt-4 inline-flex h-10 items-center justify-center gap-2 rounded-[10px] bg-red-400 px-4 text-[11px] font-semibold uppercase tracking-[0.1em] text-[#351016] hover:bg-red-300 disabled:opacity-40";
const ghostBtn = "inline-flex h-10 items-center justify-center gap-2 rounded-[10px] border border-white/12 bg-white/[0.03] px-3 text-[11px] font-semibold uppercase tracking-[0.1em] text-white/74 hover:bg-white/[0.06] disabled:cursor-not-allowed disabled:opacity-40";
const customerBubble = "rounded-[12px] border border-white/[0.06] bg-white/[0.03] px-3 py-2.5 text-[13px] leading-6 text-white/78";
const aiBubble = "rounded-[12px] border border-[#8fdde0]/18 bg-[#8fdde0]/[0.08] px-3 py-2.5 text-[13px] leading-6 text-[#e1fbfd]";
