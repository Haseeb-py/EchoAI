// Run against Start-EchoAI.bat --demo, using an existing Playwright Core install.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { join } from "node:path";

const prefix = process.env.ECHOAI_PLAYWRIGHT_PREFIX;
if (!prefix) throw new Error("Set ECHOAI_PLAYWRIGHT_PREFIX to a directory with Playwright Core installed.");
const { chromium } = createRequire(join(prefix, "package.json"))("playwright-core");
const origin = "http://127.0.0.1:3000";
const browser = await chromium.launch({ channel: "msedge" });

async function signIn(login, path) {
  const context = await browser.newContext();
  await context.route(/^https?:/, route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  const page = await context.newPage();
  await page.goto(origin + "/login");
  await page.getByPlaceholder("name@echoai.com").fill(`${login}@echoai-demo.example.com`);
  await page.getByPlaceholder("Enter your password").fill("DemoOnly123!");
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
  const all = await data(admin, "/api/crm/leads?page_size=50");
  const assigned = await data(agent, "/api/crm/leads?page_size=50");
  const other = await data(second, "/api/crm/leads?page_size=50");
  assert.equal(all.total, 28);
  assert.equal(assigned.total + other.total, all.total);
  assert.ok(assigned.total && other.total);
  assert.equal((await get(agent, `/api/crm/leads/${other.items[0].id}`)).status(), 403);
  assert.equal((await get(agent, "/api/analytics/overview")).status(), 403);
  assert.equal((await get(supervisor, "/api/admin/users")).status(), 403);
  assert.ok((await data(agent, "/api/crm/reminders")).total > 0);

  const history = await data(agent, "/api/calls?status_filter=terminal");
  assert.ok(history.length > 0);
  assert.equal((await get(second, `/api/calls/${history[0].id}`)).status(), 403);
  const interaction = await data(agent, `/api/calls/${history[0].id}`);
  assert.ok(interaction.summary && interaction.turns.length && interaction.intelligence_timeline.length && interaction.sales_timeline.length);
  assert.ok((await data(agent, `/api/leads/${history[0].lead_id}/score`)).current);
  await agent.goto(origin + "/dashboard/leads");
  await agent.getByText(/\[Demo\] Arborline Studio/).first().waitFor();

  assert.equal((await data(supervisor, "/api/calls?status_filter=active")).length, 2);
  assert.ok((await data(supervisor, "/api/supervisor/alerts")).some(alert => alert.status === "new"));
  const analytics = await data(supervisor, "/api/analytics/overview");
  assert.ok(analytics.agents.length === 2 && analytics.campaigns.length >= 3 && analytics.objections.length);
  await supervisor.goto(origin + "/supervisor/activity");
  await supervisor.getByText(/\[Demo\] Arborline Studio/).first().waitFor();

  const campaigns = await data(admin, "/api/admin/analytics/campaigns");
  assert.equal(campaigns.reduce((total, row) => total + row.total_calls, 0), 26);
  assert.ok(campaigns.some(row => row.status === "archived"));
  const csv = await get(admin, "/api/admin/reports/calls.csv");
  assert.equal(csv.status(), 200);
  assert.match(await csv.text(), /echoai-demo\.example\.com/);
  assert.ok((await data(admin, "/api/admin/users/events")).some(event => event.context.includes("[Demo]")));
  await admin.goto(origin + "/admin/campaigns");
  await admin.getByText("[Demo] Reporting Pilot", { exact: true }).first().waitFor();
  console.log("Demo UI and API verification passed for admin, supervisor, and both agents.");
} finally {
  await browser.close();
}
