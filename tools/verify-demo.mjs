// Run against Start-EchoAI-Demo.bat, using an existing Playwright Core install.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { join } from "node:path";

const prefix = process.env.ECHOAI_PLAYWRIGHT_PREFIX;
if (!prefix) throw new Error("Set ECHOAI_PLAYWRIGHT_PREFIX to a directory with Playwright Core installed.");
const { chromium } = createRequire(join(prefix, "package.json"))("playwright-core");
const origin = "http://127.0.0.1:3000";
const browser = await chromium.launch({ channel: "msedge" });
const browserErrors = [];

async function signIn(login, path) {
  const context = await browser.newContext();
  await context.route(/^https?:/, route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  const page = await context.newPage();
  page.on("pageerror", error => browserErrors.push(`${page.url()}: ${error.message}`));
  page.on("console", message => {
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource:")) {
      browserErrors.push(`${page.url()}: ${message.text()}`);
    }
  });
  await page.goto(origin + "/");
  await page.getByRole("heading", { level: 1, name: /Voice Intelligence/ }).waitFor();
  await page.getByText("Demo workspace", { exact: true }).waitFor();
  await page.getByRole("link", { name: "Operator Login" }).click();
  await page.waitForURL(origin + "/login?fresh=1");
  await page.getByText("Demo workspace", { exact: true }).waitFor();
  const password = { admin: "AdminPass123", supervisor: "SupervisorPass123", agent: "AgentPass123", agent2: "AgentPass123" }[login];
  await page.getByPlaceholder("name@echoai.com").fill(`${login}@echoai.com`);
  await page.getByPlaceholder("Enter your password").fill(password);
  await page.getByRole("button", { name: "Authorize Entry" }).click();
  await page.waitForURL(origin + path);
  return page;
}

const get = (page, url) => page.request.get(origin + url, { headers: { "X-EchoAI-Browser": "1" } });
async function data(page, url) {
  const response = await get(page, url);
  assert.equal(response.status(), 200, url);
  return response.json();
}

try {
  const [admin, supervisor, agent, second] = await Promise.all([
    signIn("admin", "/admin"), signIn("supervisor", "/supervisor"),
    signIn("agent", "/dashboard"), signIn("agent2", "/dashboard"),
  ]);
  await admin.getByText("Demo workspace", { exact: true }).waitFor();
  await admin.getByText("Total Campaigns", { exact: true }).locator("..").getByText("06", { exact: true }).waitFor();
  const all = await data(admin, "/api/crm/leads?page_size=50");
  const assigned = await data(agent, "/api/crm/leads?page_size=50");
  const other = await data(second, "/api/crm/leads?page_size=50");
  assert.equal((await data(supervisor, "/api/crm/leads?page_size=50")).total, all.total);
  assert.equal(all.total, 543);
  assert.equal(assigned.total + other.total, all.total);
  assert.ok(assigned.total && other.total);
  assert.equal((await get(agent, `/api/crm/leads/${other.items[0].id}`)).status(), 403);
  assert.equal((await get(agent, "/api/analytics/overview")).status(), 403);
  assert.equal((await get(supervisor, "/api/admin/users")).status(), 403);
  assert.ok((await data(agent, "/api/crm/reminders")).total > 0);

  const history = await data(agent, "/api/calls?status_filter=terminal");
  assert.ok(history.length > 0 && history.every(call => call.summary && call.cognitive?.primary_intent && call.sales));
  assert.equal((await get(second, `/api/calls/${history[0].id}`)).status(), 403);
  const interaction = await data(agent, `/api/calls/${history[0].id}`);
  assert.ok(interaction.summary && interaction.turns.length && interaction.intelligence_timeline.length && interaction.sales_timeline.length);
  for (const role of [admin, supervisor]) {
    const shared = await data(role, `/api/calls/${history[0].id}`);
    assert.equal(shared.summary, interaction.summary);
    assert.deepEqual(shared.turns, interaction.turns);
  }
  assert.ok((await data(agent, `/api/leads/${history[0].lead_id}/score`)).current);
  await agent.goto(origin + `/dashboard/call/${history[0].id}`);
  await agent.getByText(interaction.summary, { exact: true }).waitFor();
  await agent.getByText("Cognitive intelligence", { exact: true }).waitFor();
  const leadPath = `/api/crm/leads/${history[0].lead_id}`;
  // Exercise the state that used to expose the Retry AI analysis button.
  await supervisor.route(`**${leadPath}`, async route => {
    const response = await route.fetch();
    const lead = await response.json();
    await route.fulfill({ response, json: {
      ...lead,
      calls: lead.calls.map(call => ({ ...call, analysis_status: "unavailable", can_retry_analysis: true })),
    } });
  });
  for (const [page, section] of [[admin, "admin"], [supervisor, "supervisor"], [agent, "dashboard"]]) {
    await page.goto(origin + `/${section}/leads/${history[0].lead_id}`);
    await page.getByRole("heading", { name: /Lead score \d+\/100/ }).waitFor();
    if (page === supervisor) await page.getByText("AI narrative analysis was unavailable for this interaction.").waitFor();
    assert.equal(await page.getByRole("button", { name: /retry|regenerate|recalculate/i }).count(), 0);
    await page.getByRole("button", { name: "View transcript and sentiment" }).click();
    await page.getByText("Overall sentiment", { exact: true }).waitFor();
  }
  await agent.goto(origin + "/dashboard/leads");
  await agent.getByText(/\[Demo\]/).first().waitFor();

  assert.equal((await data(supervisor, "/api/calls?status_filter=active")).length, 2);
  assert.ok((await data(supervisor, "/api/supervisor/alerts")).some(alert => alert.status === "new"));
  const analytics = await data(supervisor, "/api/analytics/overview");
  assert.equal(analytics.summary.calls, 540);
  assert.equal(analytics.summary.handled, 538);
  assert.equal(analytics.summary.conversion_rate, Math.round(1000 * analytics.summary.converted / 538) / 10);
  assert.ok(analytics.agents.length === 2 && analytics.campaigns.length === 5 && analytics.objections.length >= 5);
  assert.ok(analytics.objections.filter(row => row.converted > 0).length >= 3);
  assert.equal(analytics.trend.reduce((total, day) => total + day.calls, 0), 540);
  await supervisor.goto(origin + "/supervisor/activity");
  await supervisor.getByText(/\[Demo\] Arborline Studio/).first().waitFor();

  const campaigns = await data(admin, "/api/admin/analytics/campaigns");
  assert.equal(campaigns.reduce((total, row) => total + row.total_calls, 0), 540);
  assert.equal(campaigns.length, 6);
  assert.ok(campaigns.some(row => row.status === "archived"));
  const configured = await data(admin, "/api/admin/campaigns");
  assert.equal(configured.reduce((total, row) => total + row.lead_count, 0), all.total);
  const scripts = await data(admin, "/api/admin/scripts");
  const personas = await data(admin, "/api/admin/personas");
  assert.equal(scripts.length, 6);
  assert.equal(personas.length, 6);
  for (const campaign of configured) {
    assert.ok(scripts.some(script => script.id === campaign.script_id && script.title.includes(campaign.name)));
    assert.ok(personas.some(persona => persona.id === campaign.persona_id));
  }
  const csv = await get(admin, "/api/admin/reports/calls.csv");
  assert.equal(csv.status(), 200);
  assert.match(await csv.text(), /echoai-demo\.example\.com/);
  assert.ok((await data(admin, "/api/admin/users/events")).some(event => event.context.includes("[Demo]")));
  const knowledge = await data(admin, "/api/knowledge");
  assert.equal(knowledge.length, 12);
  const document = knowledge.find(entry => entry.campaign_id && entry.filename === "reporting-campaign-demo.txt");
  const download = await get(admin, `/api/knowledge/${document.id}/document`);
  assert.equal(download.status(), 200);
  assert.match(await download.text(), /14-day pilot/);
  assert.equal((await get(agent, `/api/knowledge/${document.id}/document`)).status(), 403);
  await admin.goto(origin + "/admin/knowledge");
  await admin.getByText(document.title, { exact: true }).waitFor();
  await admin.goto(origin + "/admin/analytics");
  await admin.getByRole("img", { name: /Call volume by sentiment/ }).waitFor();
  const comparison = admin.getByRole("heading", { name: "Campaign conversion" }).locator("..");
  await comparison.getByText("[Demo] Team Onboarding", { exact: true }).waitFor();
  await admin.getByText("540", { exact: true }).waitFor();
  const screenshotPath = process.env.ECHOAI_DEMO_ANALYTICS_SCREENSHOT;
  if (screenshotPath) await admin.screenshot({ path: screenshotPath, fullPage: true });
  await admin.setViewportSize({ width: 390, height: 844 });
  const chart = await admin.getByRole("img", { name: /Call volume by sentiment/ }).boundingBox();
  assert.ok(chart && chart.x >= 0 && chart.x + chart.width <= 390, JSON.stringify(chart));
  await admin.setViewportSize({ width: 1280, height: 720 });
  await admin.getByText("Inspect daily sentiment values").click();
  await admin.getByRole("heading", { name: "Daily call volume and sentiment" }).waitFor();
  await admin.getByLabel("Campaign", { exact: true }).selectOption({ label: "[Demo] Reporting Pilot" });
  await admin.getByText("128", { exact: true }).first().waitFor();
  assert.equal(await comparison.getByText("[Demo] Team Onboarding", { exact: true }).count(), 0);
  await admin.getByLabel("Campaign", { exact: true }).selectOption({ label: "[Demo] Quarterly Handover" });
  await admin.getByText("No calls in the selected range.").waitFor();
  await admin.getByLabel("Campaign", { exact: true }).selectOption("");
  await admin.getByRole("img", { name: /Call volume by sentiment/ }).waitFor();
  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  await admin.getByLabel("End date (UTC)").fill(tomorrow);
  await admin.getByLabel("Start date (UTC)").fill(tomorrow);
  await admin.getByText("No calls in the selected range.").waitFor();
  await admin.goto(origin + "/admin/campaigns");
  for (const campaign of configured) await admin.getByRole("heading", { name: campaign.name, exact: true }).waitFor();
  const campaignCard = name => admin.getByRole("heading", { name, exact: true }).locator("xpath=../../../..");
  await campaignCard("[Demo] Reporting Pilot").getByText("129", { exact: true }).waitFor();
  await campaignCard("[Demo] Reporting Pilot").getByRole("button", { name: "Open Setup" }).click();
  await admin.getByText("Pause this active campaign before changing its script, persona, or prompt configuration.").waitFor();
  await campaignCard("[Demo] Renewal Check-in").getByRole("button", { name: "Open Setup" }).click();
  await admin.getByText("[Demo] Renewal Check-in script", { exact: true }).first().waitFor();
  await admin.goto(origin + "/");
  await admin.getByRole("heading", { level: 1, name: /Voice Intelligence/ }).waitFor();
  assert.equal(admin.url(), origin + "/");
  await admin.getByRole("link", { name: "Operator Login" }).click();
  await admin.waitForURL(origin + "/login?fresh=1");
  await admin.getByRole("button", { name: "Authorize Entry" }).waitFor();
  assert.deepEqual(browserErrors, []);
  console.log("Demo UI and API verification passed for admin, supervisor, and both agents.");
} finally {
  await browser.close();
}
