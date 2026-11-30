import assert from "node:assert/strict";
import test from "node:test";
import { mergeVoiceEvents } from "../src/lib/voice-events.ts";

const transcript = (id, text) => ({ id, type: "transcript", data: { text, is_final: true } });

test("overlapping snapshots and an observer reconnect keep one copy of each event", () => {
  const first = mergeVoiceEvents([], "call-a", "stream-a", [transcript(273, "One")]);
  const next = mergeVoiceEvents(first, "call-a", "stream-a", [
    transcript(273, "One"), transcript(274, "Two"), transcript(274, "Two"),
  ]);
  assert.deepEqual(next.map(event => event.data.text), ["One", "Two"]);
  assert.equal(next[0], first[0]);
  assert.deepEqual(mergeVoiceEvents(next, "call-a", "stream-a", [transcript(273, "One")]), next);
});

test("new streams can reuse the numeric ID without rekeying the previous entry", () => {
  const previous = mergeVoiceEvents([], "call-a", "stream-a", [transcript(273, "Earlier")]);
  const combined = mergeVoiceEvents(previous, "call-a", "stream-b", [transcript(273, "New stream")]);
  assert.equal(combined.length, 2);
  assert.equal(combined[0].key, previous[0].key);
  assert.notEqual(combined[0].key, combined[1].key);
  const otherCall = mergeVoiceEvents(combined, "call-b", "stream-b", [transcript(273, "Other call")]);
  assert.deepEqual(otherCall.map(event => event.data.text), ["Other call"]);
});
