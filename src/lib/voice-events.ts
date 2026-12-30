export type VoiceEvent = { id: number; type: string; data: Record<string, unknown> };
export type StoredVoiceEvent = VoiceEvent & { key: string; callId: string };

export function mergeVoiceEvents(
  current: StoredVoiceEvent[], callId: string, streamId: string | undefined, incoming: VoiceEvent[],
) {
  const events = current.filter(event => event.callId === callId);
  const seen = new Set(events.map(event => event.key));
  for (const event of incoming) {
    const key = JSON.stringify([callId, streamId ?? null, event.id]);
    if (seen.has(key)) continue;
    seen.add(key);
    events.push({ ...event, key, callId });
  }
  // Keep the full visible conversation for the call. Transport, latency, and
  // lifecycle events are noisy and may arrive several times per second; a
  // single rolling 40-event cap otherwise evicts transcript turns almost
  // immediately during an active voice session.
  const conversation = events.filter(event =>
    (event.type === "transcript" && Boolean(event.data.is_final)) || event.type === "response",
  );
  const recentStatus = events.filter(event =>
    !((event.type === "transcript" && Boolean(event.data.is_final)) || event.type === "response"),
  ).slice(-40);
  return [...conversation, ...recentStatus].sort((left, right) => left.id - right.id);
}
