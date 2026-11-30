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
  return events.slice(-40);
}
