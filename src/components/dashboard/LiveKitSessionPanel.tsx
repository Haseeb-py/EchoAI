"use client";

import { useEffect, useRef, useState } from "react";
import { AudioLines, Radio } from "lucide-react";
import { createLocalAudioTrack, Room, RoomEvent, Track, type LocalAudioTrack } from "livekit-client";
import { apiGet, apiPost } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";
import { mergeVoiceEvents, type StoredVoiceEvent, type VoiceEvent } from "@/lib/voice-events";

type VoiceSession = { id: string; call_id: string; room_name: string; status: string; livekit_url: string; participant_token: string };
type LiveVoice = { session: { listening: string; speaking: string; persona: { name: string; voice: string; speech_rate: number } }; stream_id?: string; events: VoiceEvent[] };
type CognitiveState = { intent: string; sentiment: string; emotion: string; intent_confidence?: number; emotion_confidence?: number; inference_ms?: number };
type SalesState = { objection_type: string; buying_signal: string; commitment_confirmed: boolean; recommended_strategy?: string; inference_ms?: number };
type CallState = { status?: string; takeover_active?: boolean; takeover_actor_id?: string | null };
type SupervisorMessage = { id: string; message: string; created_at: string };

export function LiveKitSessionPanel({ callId, mode = "agent" }: { callId: string | null; mode?: "agent" | "supervisor" | "observer" }) {
  const roomRef = useRef<Room | null>(null);
  const audioHostRef = useRef<HTMLDivElement | null>(null);
  const [state, setState] = useState<"idle" | "connecting" | "connected" | "transferred" | "error">("idle");
  const [message, setMessage] = useState("Connect the authenticated audio transport when the voice worker is available.");
  const [eventBuffer, setEvents] = useState<StoredVoiceEvent[]>([]);
  const events = eventBuffer.filter(event => event.callId === callId);
  const cursorRef = useRef<{ callId: string; after: number; streamId?: string } | null>(null);
  const [live, setLive] = useState<LiveVoice["session"] | null>(null);
  const [cognitive, setCognitive] = useState<CognitiveState | null>(null);
  const [sales, setSales] = useState<SalesState | null>(null);
  const [muted, setMuted] = useState(false);
  const [held, setHeld] = useState(false);
  const [whispers, setWhispers] = useState<SupervisorMessage[]>([]);

  // Private coaching is deliberately fetched only by the assigned agent view;
  // it is never rendered in the observer or customer-facing transports.
  useEffect(() => {
    if (!callId || state !== "connected" || mode !== "agent") return;
    let cancelled = false;
    const pollWhispers = async () => {
      try {
        const messages = await apiGet<SupervisorMessage[]>(`/api/calls/${callId}/supervisor-messages`, getStoredAuthToken());
        if (!cancelled) setWhispers(messages.slice(-10));
      } catch { /* Guidance is optional; retain the last successfully received messages. */ }
    };
    void pollWhispers();
    const timer = window.setInterval(() => void pollWhispers(), 1000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [callId, mode, state]);

  useEffect(() => {
    if (!callId || state !== "connected") return;
    const cursor = cursorRef.current?.callId === callId ? cursorRef.current : { callId, after: 0, streamId: undefined };
    cursorRef.current = cursor;
    let cancelled = false;
    let inFlight = false;
    const poll = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const query = new URLSearchParams({ after: String(cursor.after) });
        if (cursor.streamId) query.set("after_stream", cursor.streamId);
        const update = await apiGet<LiveVoice>(`/api/voice/sessions/${callId}/live?${query}`, getStoredAuthToken());
        if (cancelled) return;
        setLive(update.session);
        if (cursor.streamId !== update.stream_id) cursor.after = 0;
        cursor.streamId = update.stream_id;
        if (update.events.length) {
          cursor.after = Math.max(cursor.after, ...update.events.map(event => event.id));
          setEvents((current) => mergeVoiceEvents(current, callId, update.stream_id, update.events));
          const latestCognitive = [...update.events].reverse().find((event) => event.type === "cognitive");
          if (latestCognitive) setCognitive(latestCognitive.data as CognitiveState);
          const latestSales = [...update.events].reverse().find((event) => event.type === "sales");
          if (latestSales) setSales(latestSales.data as SalesState);
        }
      } catch (error) {
        if (!cancelled) setMessage(error instanceof Error ? error.message : "Live voice events are unavailable.");
      } finally {
        inFlight = false;
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 800);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [callId, state]);

  useEffect(() => {
    if (!callId || (state !== "connected" && state !== "transferred") || mode !== "agent") return;
    let cancelled = false;
    const pollTakeover = async () => {
      try {
        const call = await apiGet<CallState>(`/api/calls/${callId}`, getStoredAuthToken());
        if (!cancelled && state === "connected" && call.takeover_active) {
          await roomRef.current?.localParticipant.setMicrophoneEnabled(false);
          await roomRef.current?.disconnect();
          roomRef.current = null;
          setState("transferred");
          setMessage("A supervisor has taken over this call. Your microphone and audio session were disconnected safely.");
        } else if (!cancelled && state === "transferred" && call.status === "active" && !call.takeover_active) {
          setState("idle");
          setMessage("The handoff was cancelled. You can reconnect to the call.");
        }
      } catch { /* The normal live-event poll reports actionable transport errors. */ }
    };
    void pollTakeover();
    const timer = window.setInterval(() => void pollTakeover(), 1000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [callId, mode, state]);

  // An unmount or browser refresh only ends the local transport. It must not
  // terminalize a call, because the same active call may legitimately reconnect.
  useEffect(() => () => {
    const room = roomRef.current;
    roomRef.current = null;
    if (room) void room.disconnect();
  }, []);

  const connect = async () => {
    if (!callId) {
      setMessage("Start an EchoAI call first, then connect its real-time audio transport.");
      return;
    }
    let room: Room | undefined;
    let supervisorTrack: LocalAudioTrack | undefined;
    try {
      setState("connecting");
      const session = mode === "supervisor"
        ? await apiPost<VoiceSession>(`/api/voice/sessions/${callId}/takeover`, {}, getStoredAuthToken())
        : mode === "observer"
        ? await apiPost<VoiceSession>(`/api/voice/sessions/${callId}/observe`, {}, getStoredAuthToken())
        : await apiPost<VoiceSession>("/api/voice/sessions", { call_id: callId }, getStoredAuthToken());
      room = new Room({ adaptiveStream: true, dynacast: true });
      roomRef.current = room;
      room.on(RoomEvent.Disconnected, () => {
        audioHostRef.current?.replaceChildren();
        if (roomRef.current === room) {
          roomRef.current = null;
          setState("idle");
        }
      });
      room.on(RoomEvent.TrackSubscribed, (track, _publication, participant) => {
        if (track.kind !== Track.Kind.Audio || !audioHostRef.current) return;
        if (mode === "supervisor" && participant.identity !== `echoai-customer-${callId}`) return;
        const element = track.attach();
        element.autoplay = true;
        audioHostRef.current.append(element);
        void element.play().catch(() => setMessage("Audio is connected. Use the browser's audio permission control to enable playback."));
      });
      room.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach((element) => element.remove()));
      await room.connect(session.livekit_url, session.participant_token);
      if (roomRef.current !== room) return;
      if (mode === "supervisor") {
        supervisorTrack = await createLocalAudioTrack({ echoCancellation: true, noiseSuppression: true, autoGainControl: true });
        await supervisorTrack.mute();
        await room.localParticipant.publishTrack(supervisorTrack, { source: Track.Source.Microphone });
        await apiPost(`/api/voice/sessions/${callId}/takeover/confirm`, {}, getStoredAuthToken());
        await supervisorTrack.unmute();
      } else if (mode === "agent") {
        await room.localParticipant.setMicrophoneEnabled(true, { echoCancellation: true, noiseSuppression: true, autoGainControl: true });
      }
      setState("connected");
      setMessage(mode === "supervisor"
        ? `You are connected to ${session.room_name.slice(0, 22)} as the active supervisor. The AI worker is paused.`
        : mode === "observer" ? `Listening to ${session.room_name.slice(0, 22)} in supervisor observer mode.`
        : `Connected to secure room ${session.room_name.slice(0, 22)}... Waiting for the Module 3A worker.`);
    } catch (error) {
      supervisorTrack?.stop();
      if (roomRef.current === room) roomRef.current = null;
      if (room) await room.disconnect();
      if (room && mode === "supervisor") {
        // The worker reconciles against persisted ownership if the cancel request also fails.
        await apiPost(`/api/voice/sessions/${callId}/takeover/cancel`, {}, getStoredAuthToken()).catch(() => {});
      }
      setState("error");
      setMessage(error instanceof Error ? error.message : "Unable to connect the real-time audio transport.");
    }
  };

  const applyControl = async (action: "mute" | "unmute" | "hold" | "resume") => {
    if (!callId) return;
    try {
      await apiPost(`/api/calls/${callId}/controls`, { action }, getStoredAuthToken());
      if (action === "mute" || action === "unmute") {
        const nextMuted = action === "mute";
        await roomRef.current?.localParticipant.setMicrophoneEnabled(!nextMuted);
        setMuted(nextMuted);
      } else setHeld(action === "hold");
      setMessage(action === "hold" ? "Call placed on hold; AI output is cancelled." : action === "resume" ? "Call resumed." : action === "mute" ? "Microphone muted." : "Microphone unmuted.");
    } catch (error) { setMessage(error instanceof Error ? error.message : "Unable to apply the live call control."); }
  };

  const endTakeover = async () => {
    try {
      setState("transferred");
      setMessage("Finishing the call and saving its CRM record.");
      await roomRef.current?.disconnect();
      await apiPost(`/api/voice/calls/${callId}/complete-analysis`, {}, getStoredAuthToken());
      setMessage("Live call ended.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unable to end the call.");
    }
  };

  const transcript = events.filter((event) => (event.type === "transcript" && Boolean(event.data.is_final)) || event.type === "response");
  const latency = events.filter((event) => event.type === "latency").slice(-3);

  return (
    <section className="mt-4 rounded-[18px] border border-[#8fdde0]/16 bg-[#8fdde0]/[0.045] p-4">
      <div ref={audioHostRef} className="hidden" />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[#8fdde0]">LiveKit transport</div>
          <p className="mt-1 text-[12px] leading-5 text-white/58">{message}</p>
        </div>
        {state !== "connected" && state !== "transferred" ? (
          <button type="button" disabled={!callId || state === "connecting"} onClick={() => void connect()} className="inline-flex h-9 items-center gap-2 rounded-[10px] bg-[#8fdde0] px-3 text-[10px] font-semibold uppercase tracking-[0.1em] text-[#10262a] disabled:cursor-not-allowed disabled:opacity-40">
            {state === "connecting" ? <AudioLines size={14} className="animate-pulse" /> : <Radio size={14} />}
            {state === "connecting" ? "Connecting" : mode === "supervisor" ? "Join takeover" : mode === "observer" ? "Listen live" : "Connect audio"}
          </button>
        ) : null}
      </div>
      {state === "connected" && mode === "supervisor" ? (
        <button type="button" onClick={() => void endTakeover()} className="mt-3 rounded-[8px] border border-white/12 px-3 py-2 text-[10px] font-semibold uppercase text-white/72">
          End live call
        </button>
      ) : null}
      {state === "connected" && mode === "agent" ? <div className="mt-3 flex flex-wrap gap-2"><button type="button" onClick={() => void applyControl(muted ? "unmute" : "mute")} className="rounded-[8px] border border-white/12 px-3 py-2 text-[10px] font-semibold uppercase text-white/72">{muted ? "Unmute" : "Mute"}</button><button type="button" onClick={() => void applyControl(held ? "resume" : "hold")} className="rounded-[8px] border border-white/12 px-3 py-2 text-[10px] font-semibold uppercase text-white/72">{held ? "Resume" : "Hold"}</button></div> : null}
      {mode === "agent" && whispers.length ? <div className="mt-3 rounded-[12px] border border-[#b9b7ff]/20 bg-[#b9b7ff]/[0.07] p-3"><div className="text-[9px] font-semibold uppercase tracking-[0.14em] text-[#d9d8ff]">Private supervisor guidance</div><div className="mt-2 space-y-2">{whispers.map((whisper) => <div key={whisper.id} className="text-[12px] leading-5 text-white/78">{whisper.message}</div>)}</div></div> : null}
      {live ? <div className="mt-3 grid gap-2 text-[11px] text-white/65 sm:grid-cols-3"><div>State: <span className="text-[#8fdde0]">{live.listening} / {live.speaking}</span></div><div>Persona: <span className="text-white">{live.persona.name}</span></div><div>Voice: <span className="text-white">{live.persona.voice}</span></div></div> : null}
      {cognitive ? <div className="mt-3 grid gap-2 rounded-[12px] border border-[#b9b7ff]/16 bg-[#b9b7ff]/[0.05] p-3 text-[11px] text-white/68 sm:grid-cols-4"><div><span className="text-white/42">Intent</span><div className="mt-1 font-semibold capitalize text-white">{cognitive.intent}</div></div><div><span className="text-white/42">Sentiment</span><div className="mt-1 font-semibold capitalize text-white">{cognitive.sentiment}</div></div><div><span className="text-white/42">Emotion</span><div className="mt-1 font-semibold capitalize text-white">{cognitive.emotion}</div></div><div><span className="text-white/42">Detection</span><div className="mt-1 font-semibold text-white">{typeof cognitive.inference_ms === "number" ? `${cognitive.inference_ms.toFixed(1)} ms` : "Available"}</div></div></div> : null}
      {sales ? <div className="mt-3 grid gap-2 rounded-[12px] border border-[#f6c56f]/16 bg-[#f6c56f]/[0.05] p-3 text-[11px] text-white/68 sm:grid-cols-3"><div><span className="text-white/42">Objection</span><div className="mt-1 font-semibold capitalize text-white">{sales.objection_type.replaceAll("_", " ")}</div></div><div><span className="text-white/42">Buying signal</span><div className="mt-1 font-semibold capitalize text-white">{sales.buying_signal}</div></div><div><span className="text-white/42">Commitment</span><div className="mt-1 font-semibold text-white">{sales.commitment_confirmed ? "Stated" : "Not confirmed"}</div></div>{sales.recommended_strategy ? <div className="sm:col-span-3 text-white/52">Strategy: {sales.recommended_strategy}</div> : null}</div> : null}
      {events.some((event) => event.type === "barge_in") ? <div className="mt-3 rounded-[9px] bg-amber-300/10 px-3 py-2 text-[11px] text-amber-100">Customer interruption detected — prior audio cancelled.</div> : null}
      {transcript.length ? <div className="mt-3 max-h-44 space-y-2 overflow-y-auto rounded-[12px] border border-white/[0.06] bg-black/20 p-3">{transcript.map((event) => <div key={event.key} className="text-[12px] leading-5 text-white/72"><span className="mr-2 text-[9px] font-semibold uppercase tracking-[.12em] text-[#8fdde0]">{event.type === "response" ? "EchoAI" : "Customer"}</span>{String(event.data.text || "")}</div>)}</div> : null}
      {latency.length ? <div className="mt-3 text-[10px] text-white/46">Latency: {latency.map((event) => `${String(event.data.checkpoint)} ${String(event.data.elapsed_ms)}ms`).join(" · ")}</div> : null}
    </section>
  );
}
