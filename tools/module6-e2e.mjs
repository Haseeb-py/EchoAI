import assert from "node:assert/strict";
import { readFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { resolve } from "node:path";

const tmp = process.env.TEMP;
const require = createRequire(join(tmp, "echoai-module6-browser", "package.json"));
const { chromium } = require("playwright-core");
const fixture = JSON.parse(readFileSync(join(tmp, "echoai-module6-fixture.json"), "utf8").replace(/^\uFEFF/, ""));
const evidence = join(tmp, "echoai-module6-evidence");
mkdirSync(evidence, { recursive: true });
const site = "http://localhost:13000";
const backend = "http://127.0.0.1:18000";
const browser = await chromium.launch({
  channel: "msedge",
  args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
    "--use-file-for-fake-audio-capture=" + join(tmp, "echoai-module6-risk.wav")],
});
const request = async (path, token, body, expected = 200) => {
  const response = await fetch(backend + "/api" + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", ...(token && { Authorization: "Bearer " + token }) },
    body: JSON.stringify(body),
  });
  const result = await response.json();
  assert.equal(response.status, expected, path + " " + (response.ok ? "" : JSON.stringify(result)));
  return result;
};
async function pageAs(key) {
  const { user, access_token: token } = await request("/auth/login", null, fixture.users[key]);
  const context = await browser.newContext({ permissions: ["microphone"] });
  await context.addCookies([{ name: "echoai_token", value: token, url: site }]);
  await context.addInitScript(({ token, user }) => {
    localStorage.setItem("echoai_token", token);
    localStorage.setItem("echoai_user", JSON.stringify(user));
    const Peer = window.RTCPeerConnection;
    window.testPeers = [];
    window.RTCPeerConnection = class extends Peer {
      constructor(...args) {
        super(...args);
        window.testPeers.push(this);
      }
    };
  }, { token, user });
  const page = await context.newPage();
  return { token, page, user };
}
const visible = (page, text, timeout = 30000) => page.getByText(text).first().waitFor({ timeout });
const button = (page, name) => page.getByRole("button", { name, exact: true });
let actor, callId, comparisonId;
try {
  const [agent, supervisor, admin, other] = await Promise.all(
    Object.keys(fixture.users).map(pageAs)
  );
  actor = admin;
  const { page: a } = agent;
  const { page: s } = supervisor;
  await s.goto(site + "/supervisor/alerts");
  await a.goto(site + "/dashboard/live?campaignId=" + fixture.campaign + "&leadId=" + fixture.lead);
  const created = a.waitForResponse(r => r.url().endsWith("/api/calls") && r.request().method() === "POST");
  await button(a, "Start Temporary Call").click();
  callId = (await (await created).json()).id;
  assert.ok(callId);
  await button(a, "Connect audio").click();
  await visible(a, /Connected to secure room/);
  await s.getByRole("button").filter({ hasText: "Customer requested human supervisor assistance" })
    .filter({ hasText: "Call " + callId.slice(0, 8) }).waitFor({ timeout: 60000 });
  const alerts = await request("/supervisor/alerts", supervisor.token);
  const alert = alerts.find(item => item.call_id === callId);
  assert.ok(alert);
  assert.equal(alert.takeover_requested, false);
  assert.equal(alert.events[0].action, "auto_triggered");
  console.log("PASS prerecorded speech through browser/WebRTC/STT created an alert without refresh");
  await s.screenshot({ path: join(evidence, "alert.png") });
  await request("/supervisor/alerts", agent.token, undefined, 403);
  await request("/supervisor/alerts/" + alert.id + "/takeover", agent.token, {}, 403);
  await request("/voice/sessions/" + callId + "/observe", agent.token, {}, 403);
  await other.page.goto(site + "/supervisor/activity");
  await other.page.waitForURL("**/unauthorized");
  comparisonId = (await request("/calls", other.token, {
    campaign_id: fixture.campaign, lead_id: fixture.comparisonLead,
  }, 201)).id;
  await request("/calls/" + comparisonId + "/turns", other.token, {
    campaign_id: fixture.campaign, sequence: 0, speaker: "customer",
    transcript: "I love this excellent product. This is wonderful, thank you!",
  });
  await s.goto(site + "/supervisor/activity");
  await visible(s, fixture.leadName);
  await visible(s, "Test Agent");
  await visible(s, /Sentiment:/);
  const activity = await request("/calls?status_filter=active", supervisor.token);
  const riskScore = activity.find(item => item.id === callId).sentiment_score;
  const comparisonScore = activity.find(item => item.id === comparisonId).sentiment_score;
  assert.ok(Number.isFinite(riskScore) && Number.isFinite(comparisonScore) && riskScore < comparisonScore);
  const callLinks = await s.getByRole("link", { name: "Open monitor" })
    .evaluateAll(links => links.map(link => link.getAttribute("href")));
  assert.ok(callLinks.indexOf("/supervisor/call/" + callId) < callLinks.indexOf("/supervisor/call/" + comparisonId));
  console.log("PASS active calls display measured sentiment and sort negative calls first");
  await s.locator(`a[href="/supervisor/call/${callId}"]`).click();
  await s.waitForURL("**/supervisor/call/" + callId);
  await visible(s, /human supervisor/i);
  await button(s, "Listen live").click();
  await visible(s, /supervisor observer mode/);
  await s.waitForFunction(async () => {
    for (const pc of window.testPeers) {
      for (const report of (await pc.getStats()).values()) {
        if (report.type === "inbound-rtp" && report.kind === "audio" && report.bytesReceived > 0) return true;
      }
    }
    return false;
  }, null, { timeout: 15000 });
  console.log("PASS active-call link, transcript, and actual observer inbound audio");
  const whisper = "Private coaching sentinel";
  await s.getByPlaceholder("Visible to the agent only").fill(whisper);
  await button(s, "Send").click();
  await visible(a, whisper);
  for (const token of [null, other.token, supervisor.token, admin.token]) {
    await request("/calls/" + callId + "/supervisor-messages", token, undefined, token ? 403 : 401);
  }
  for (const [action, next] of [["Mute", "Unmute"], ["Unmute", "Mute"], ["Hold", "Resume"], ["Resume", "Hold"]]) {
    await button(a, action).click();
    await button(a, next).waitFor();
  }
  console.log("PASS private whisper isolation and live mute/unmute/hold/resume controls");
  await button(s, "Acknowledge").click();
  await visible(s, /HIGH \/ acknowledged/i);
  await button(s, "Takeover").click();
  await button(s, "Join takeover").click();
  await visible(s, /as the active supervisor/);
  await visible(a, /taken over this call/);
  await request("/voice/sessions/" + callId + "/takeover", admin.token, {}, 409);
  await request("/voice/sessions/" + callId + "/end", agent.token, {}, 403);
  await s.waitForFunction(async () => {
    for (const pc of window.testPeers) {
      for (const report of (await pc.getStats()).values()) {
        if (report.type === "outbound-rtp" && report.kind === "audio" && report.bytesSent > 0) return true;
      }
    }
    return false;
  }, null, { timeout: 15000 });
  console.log("PASS manual takeover, agent disconnect, and actual supervisor outbound audio");
  const before = await request("/calls/" + callId, supervisor.token);
  const workerDir = resolve("VoicePipeline");
  const customerProcess = promisify(execFile)(join(workerDir, ".venv", "Scripts", "python.exe"),
    [resolve("tools/module6_customer.py"), callId], { cwd: workerDir, timeout: 50000 });
  const [customer] = await Promise.all([
    customerProcess,
    s.waitForFunction(() => Array.from(document.querySelectorAll("audio"))
      .some(audio => !audio.paused && audio.srcObject instanceof MediaStream), null, { timeout: 25000 }),
  ]);
  process.stdout.write(customer.stdout);
  await visible(s, /blue umbrella/i);
  const after = await request("/calls/" + callId, supervisor.token);
  assert.equal(after.turns.filter(turn => turn.speaker === "ai").length,
    before.turns.filter(turn => turn.speaker === "ai").length);
  assert.ok(after.turns.some(turn => turn.speaker === "customer" && /blue umbrella/i.test(turn.transcript)));
  console.log("PASS worker kept transcribing the customer while AI output stayed paused");
  await s.screenshot({ path: join(evidence, "takeover.png") });
  await s.getByPlaceholder("Optional audit note").fill("Synthetic scenario resolved");
  await button(s, "Resolve").click();
  await visible(s, /HIGH \/ resolved/i);
  await admin.page.goto(site + "/supervisor/escalations");
  await visible(admin.page, "Synthetic scenario resolved");
  const final = (await request("/supervisor/alerts", admin.token)).find(item => item.id === alert.id);
  assert.equal(final.status, "resolved");
  for (const action of ["acknowledge", "takeover", "resolve"]) {
    assert.ok(final.events.some(event => event.action === action && event.actor_id === supervisor.user.id), action);
  }
  await admin.page.screenshot({ path: join(evidence, "audit.png") });
  console.log("PASS resolve, admin audit, and actor attribution");
  await button(s, "End live call").click();
  await visible(s, "COMPLETED");
  console.log("PASS supervisor ended the transferred call");
} finally {
  try {
    if (callId && actor) await request("/voice/sessions/" + callId + "/end", actor.token, {});
    if (comparisonId && actor) await request("/voice/sessions/" + comparisonId + "/end", actor.token, {});
  } finally {
    await browser.close();
  }
}
