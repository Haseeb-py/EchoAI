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

test("conversation transcript remains visible after noisy transport events exceed the status buffer", () => {
  let events = mergeVoiceEvents([], "call-a", "stream-a", [transcript(1, "Customer turn one")]);
  for (let id = 2; id <= 80; id += 1) {
    events = mergeVoiceEvents(events, "call-a", "stream-a", [
      { id, type: "latency", data: { checkpoint: "audio", elapsed_ms: id } },
    ]);
  }
  assert.deepEqual(events.filter(event => event.type === "transcript").map(event => event.data.text), ["Customer turn one"]);
  assert.equal(events.filter(event => event.type === "latency").length, 40);
});

import { parsePlainTextNodes } from "../src/lib/script-import.ts";

test("TXT campaign headings become real stages and global voice rules are preserved", () => {
  const nodes = parsePlainTextNodes(`CAMPAIGN: SynchTravel
TYPE: Outbound

OPENING
Say exactly: "Hi, I'm Sarah."

VOICE RESPONSE RULES
Keep responses under 25 words.

DISCOVERY
Understand the customer's business.

PRODUCT GUIDANCE
Use approved knowledge.

BOUNDARIES
Do not invent prices.`);
  assert.deepEqual(nodes.map(n => n.type), ["opening", "discovery", "pitch"]);
  assert.equal(nodes[0].prompt, 'Say exactly: "Hi, I\'m Sarah."');
  assert.deepEqual(nodes[0].conversation_rules, ["Keep responses under 25 words.", "Do not invent prices."]);
  assert.equal(nodes[0].next_node_ids[0], nodes[1].id);
});

test("invalid structured upload does not silently become a default script", () => {
  assert.equal(parsePlainTextNodes("CAMPAIGN: Test\n\nDISCOVERY\nAsk about workflow."), null);
  assert.equal(parsePlainTextNodes("OPENING\nHello."), null);
});
