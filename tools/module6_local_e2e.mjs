// Browser + real loopback WebRTC; synthetic speech providers only.
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { promisify } from "node:util";

const fixtureDir = process.env.ECHOAI_MODULE6_FIXTURE_DIR;
if (!fixtureDir || process.env.LIVEKIT_URL !== "ws://127.0.0.1:17880") throw new Error("Select the loopback fixture");
const { chromium } = createRequire(join(process.env.ECHOAI_PLAYWRIGHT_PREFIX, "package.json"))("playwright-core");
const fixture = JSON.parse(readFileSync(join(fixtureDir, "fixture.json"), "utf8").replace(/^\uFEFF/, ""));
const wave = join(fixtureDir, "microphone-fixture.wav");
const samples = 48000 * 10;
const pcm = Buffer.alloc(44 + samples * 2);
pcm.write("RIFF", 0); pcm.writeUInt32LE(pcm.length - 8, 4); pcm.write("WAVEfmt ", 8);
pcm.writeUInt32LE(16, 16); pcm.writeUInt16LE(1, 20); pcm.writeUInt16LE(1, 22);
pcm.writeUInt32LE(48000, 24); pcm.writeUInt32LE(96000, 28); pcm.writeUInt16LE(2, 32);
pcm.writeUInt16LE(16, 34); pcm.write("data", 36); pcm.writeUInt32LE(samples * 2, 40);
for (let i = 0; i < samples; i++) pcm.writeInt16LE(Math.round(9000 * Math.sin(2 * Math.PI * i * 420 / 48000)), 44 + i * 2);
writeFileSync(wave, pcm);

const agentOrigin = "http://127.0.0.1:13000";
const supervisorOrigin = "http://localhost:13000";
const browser = await chromium.launch({ channel: "msedge", args: [
  "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
  "--autoplay-policy=no-user-gesture-required", `--use-file-for-fake-audio-capture=${wave}`,
] });
const tabs = await browser.newContext({ permissions: ["microphone"] });
await tabs.route(/^https?:/, route => [agentOrigin, supervisorOrigin, "http://127.0.0.1:17880", "http://localhost:17880"]
  .includes(new URL(route.request().url()).origin) ? route.continue() : route.abort());
await tabs.addInitScript(() => {
  const Peer = window.RTCPeerConnection;
  window.testPeers = [];
  window.RTCPeerConnection = class extends Peer {
    constructor(...args) { super(...args); window.testPeers.push(this); }
  };
});

async function signIn(origin, key, home) {
  const page = await tabs.newPage();
  await page.goto(origin + "/login");
  await page.getByPlaceholder("name@echoai.com").fill(fixture.users[key].email);
  await page.getByPlaceholder("Enter your password").fill(fixture.users[key].password);
  await page.getByRole("button", { name: "Authorize Entry" }).click();
  await page.waitForURL(origin + home);
  return page;
}

const req = (page, origin, path, method = "GET") =>
  page.request.fetch(origin + "/api" + path, { method, headers: { "X-EchoAI-Browser": "1" } });
const button = (page, name) => page.getByRole("button", { name, exact: true });
const visible = (page, value) => page.getByText(value).first().waitFor({ timeout: 25000 });

try {
  const agent = await signIn(agentOrigin, "agent", "/dashboard");
  const supervisor = await signIn(supervisorOrigin, "supervisor", "/supervisor");
  assert.equal((await req(agent, agentOrigin, "/supervisor/alerts")).status(), 403);
  await supervisor.goto(supervisorOrigin + "/supervisor/alerts");
  await agent.goto(agentOrigin + "/dashboard/live?campaignId=" + fixture.campaign + "&leadId=" + fixture.lead);
  const created = agent.waitForResponse(response => response.url() === agentOrigin + "/api/calls" && response.request().method() === "POST");
  await button(agent, "Start Temporary Call").click();
  const { id: callId } = await (await created).json();
  assert.ok(callId);
  await button(agent, "Connect audio").click();
  await visible(agent, /Connected to secure room/);
  await visible(agent, /Call escalated: Severe negative customer sentiment detected/);
  await visible(supervisor, /Severe negative customer sentiment detected/);
  assert.equal((await (await req(agent, agentOrigin, `/calls/${callId}/supervision`)).json()).takeover_active, false);
  console.log("PASS same-browser role isolation, browser microphone RTP to worker, and automatic threshold alert on both screens.");

  await supervisor.goto(supervisorOrigin + "/supervisor/activity");
  await supervisor.locator(`a[href="/supervisor/call/${callId}"]`).click();
  await button(supervisor, "Listen live").click();
  await visible(supervisor, /supervisor observer mode/);
  await supervisor.getByPlaceholder("Visible to the agent only").fill("Local private coaching fixture");
  await button(supervisor, "Send").click();
  await visible(agent, "Local private coaching fixture");
  for (const [action, next] of [["Mute", "Unmute"], ["Unmute", "Mute"], ["Hold", "Resume"], ["Resume", "Hold"]]) {
    await button(agent, action).click();
    await button(agent, next).waitFor();
  }
  await button(supervisor, "Acknowledge").click();
  await visible(agent, /acknowledged the alert/);
  await button(supervisor, "Takeover").click();
  await visible(agent, /A supervisor is joining/);
  const beforeJoin = await req(supervisor, supervisorOrigin, `/voice/sessions/${callId}/takeover/confirm`, "POST");
  assert.equal(beforeJoin.ok(), false);
  assert.equal((await (await req(agent, agentOrigin, `/calls/${callId}/supervision`)).json()).takeover_active, false);
  assert.equal(await button(agent, "Mute").isEnabled(), true);
  await supervisor.evaluate(() => {
    const device = navigator.mediaDevices;
    window.fixtureGetUserMedia = device.getUserMedia;
    device.getUserMedia = async () => { throw new DOMException("Fixture denied microphone access", "NotAllowedError"); };
  });
  await button(supervisor, "Join takeover").click();
  await visible(agent, /acknowledged the alert/);
  assert.equal((await (await req(agent, agentOrigin, `/calls/${callId}/supervision`)).json()).takeover_active, false);
  assert.equal(await button(agent, "Mute").isEnabled(), true);
  await supervisor.evaluate(() => { navigator.mediaDevices.getUserMedia = window.fixtureGetUserMedia; });
  await button(supervisor, "Takeover").click();
  await visible(agent, /A supervisor is joining/);
  await button(supervisor, "Join takeover").click();
  await visible(supervisor, /as the active supervisor/);
  await visible(agent, "Call transferred to Test Supervisor.");
  await visible(agent, /Your microphone and audio session are disconnected/);
  assert.equal(await button(agent, "Complete Call").isDisabled(), true);
  assert.equal((await req(agent, agentOrigin, `/voice/sessions/${callId}/end`, "POST")).status(), 403);
  assert.equal(await agent.evaluate(() => window.testPeers.every(peer => peer.connectionState === "closed")), true);
  console.log("PASS observation, coaching, mute/hold, failed confirmation, denied mic rollback, and successful retry.");

  const detail = async () => (await req(supervisor, supervisorOrigin, `/calls/${callId}`)).json();
  const before = (await detail()).turns.filter(turn => turn.speaker === "ai").length;
  const inbound = supervisor.waitForFunction(async () => {
    for (const pc of window.testPeers.filter(peer => peer.connectionState === "connected")) {
      for (const stat of (await pc.getStats()).values()) {
        if (stat.type === "inbound-rtp" && stat.kind === "audio" && stat.totalAudioEnergy > 0) return true;
      }
    }
    return false;
  }, null, { timeout: 35000 });
  const customer = promisify(execFile)(resolve("VoicePipeline/.venv/Scripts/python.exe"),
    ["-B", resolve("tools/module6_local_customer.py"), callId], { timeout: 38000 });
  const [result] = await Promise.all([customer, inbound]);
  process.stdout.write(result.stdout);
  await visible(supervisor, "The independent customer is still on the call.");
  assert.equal((await detail()).turns.filter(turn => turn.speaker === "ai").length, before);
  await supervisor.getByPlaceholder("Optional audit note").fill("Local WebRTC handoff verified.");
  await button(supervisor, "Resolve").click();
  await visible(supervisor, /HIGH \/ resolved/i);
  await button(supervisor, "End live call").click();
  await visible(supervisor, "COMPLETED");
  const alerts = await (await req(supervisor, supervisorOrigin, "/supervisor/alerts")).json();
  const alert = alerts.find(item => item.call_id === callId);
  assert.equal(alert.resolution_note, "Local WebRTC handoff verified.");
  for (const action of ["auto_triggered", "acknowledge", "takeover", "resolve"]) {
    assert.ok(alert.events.some(event => event.action === action), action);
  }
  console.log("PASS audible audio in both directions, customer transcription after handoff, no AI replies, audit, and supervisor termination.");
} finally {
  await browser.close();
}
