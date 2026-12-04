import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";

const tmp = process.env.TEMP;
const browserPrefix = process.env.ECHOAI_PLAYWRIGHT_PREFIX ?? join(tmp, "echoai-module7-browser");
const require = createRequire(join(browserPrefix, "package.json"));
const { chromium } = require("playwright-core");
const fixture = JSON.parse(readFileSync(join(tmp, "echoai-module7-fixture.json"), "utf8").replace(/^\uFEFF/, ""));
const site = "http://localhost:13000";
const backend = "http://127.0.0.1:18000";
const browser = await chromium.launch({ channel: "msedge" });

async function api(path, token, body, status = 200) {
  const response = await fetch(backend + "/api" + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", ...(token && { Authorization: "Bearer " + token }) },
    body: JSON.stringify(body),
  });
  const payload = await response.json();
  assert.equal(response.status, status, JSON.stringify(payload));
  return payload;
}

async function signIn(role) {
  const { access_token: token, user } = await api("/auth/login", null, fixture.users[role]);
  const context = await browser.newContext();
  await context.addCookies([{ name: "echoai_token", value: token, url: site }]);
  await context.addInitScript(({ token, user }) => {
    localStorage.setItem("echoai_token", token);
    localStorage.setItem("echoai_user", JSON.stringify(user));
  }, { token, user });
  return { token, page: await context.newPage() };
}

try {
  const [admin, supervisor, agent] = await Promise.all(["admin", "supervisor", "agent"].map(signIn));
  const { page } = admin;
  await page.goto(site + "/admin/analytics");
  await page.locator(`option[value="${fixture.campaign}"]`).waitFor({ state: "attached" });
  const campaignFilter = page.getByRole("combobox", { name: /^Campaign/ });
  await campaignFilter.selectOption(fixture.campaign);
  await page.getByText("No calls in the selected range.").waitFor();
  const distribution = page.getByRole("region", { name: "Sentiment distribution" });
  await api("/calls", admin.token, { campaign_id: fixture.campaign }, 201);
  await distribution.getByText("100%", { exact: true }).waitFor({ timeout: 15000 });
  assert.match(await distribution.innerText(), /unknown\s+100%/i);

  const call = await api("/calls", agent.token, { campaign_id: fixture.campaign, lead_id: fixture.lead }, 201);
  await api(`/calls/${call.id}/turns`, agent.token, {
    campaign_id: fixture.campaign, sequence: 0, speaker: "customer", transcript: "This is too expensive.",
  });
  await api(`/calls/${call.id}/complete`, agent.token, { outcome: "won" });
  await page.getByRole("heading", { name: "Daily call volume and sentiment" }).waitFor({ timeout: 15000 });
  await page.getByRole("heading", { name: "Lead conversion funnel" }).waitFor();
  await page.getByText("1/1 · 100%").waitFor();
  assert.match(await distribution.innerText(), /all 2 calls/);
  assert.match(await distribution.innerText(), /unknown\s+50%/i);
  assert.equal(await distribution.getByText("50%", { exact: true }).count(), 2);
  await page.getByRole("combobox", { name: /Trend view/ }).selectOption("share");
  await page.getByRole("img", { name: /unknown 50%/ }).waitFor();
  await page.getByRole("combobox", { name: /Trend view/ }).selectOption("volume");
  await page.getByRole("img", { name: /unknown 1$/ }).waitFor();
  console.log("PASS all-call sentiment percentages, unknown coverage, and daily share view");
  const agentRow = page.getByRole("table", { name: "Agent performance" }).getByRole("row", { name: /Fixture agent/ });
  await agentRow.waitFor();
  assert.match(await agentRow.innerText(), /100%/);
  await page.getByRole("table", { name: "Campaign performance" }).getByRole("row", { name: /Scoring fixture/ }).waitFor();
  await page.getByRole("combobox", { name: /Sort agent performance/ }).selectOption("calls");
  await page.getByRole("combobox", { name: /Sort campaign performance/ }).selectOption("escalations");
  console.log("PASS persisted calls update dashboard metrics via polling");

  const day = (await api(`/calls/${call.id}`, agent.token)).started_at.slice(0, 10);
  await page.getByLabel("Start date (UTC)").fill(day);
  await page.getByLabel("End date (UTC)").fill(day);
  const filtered = page.waitForResponse(response => response.url().includes("/api/analytics/overview")
    && new URL(response.url()).searchParams.get("start") === day
    && new URL(response.url()).searchParams.get("end") === day);
  await page.getByRole("button", { name: "Refresh analytics" }).click();
  assert.equal((await (await filtered).json()).summary.calls, 2);
  await page.getByLabel("End date (UTC)").fill("2001-01-01");
  await page.getByRole("alert").filter({ hasText: "Choose a start date" }).waitFor();
  await page.getByLabel("End date (UTC)").fill(day);
  await campaignFilter.selectOption(fixture.emptyCampaign);
  await page.getByText("No calls in the selected range.").waitFor();
  await page.route("**/api/analytics/overview?*", route => route.fulfill({
    status: 503, json: { detail: "Fixture analytics error" },
    headers: { "Access-Control-Allow-Origin": site },
  }));
  await page.getByRole("button", { name: "Refresh analytics" }).click();
  await page.getByRole("alert").filter({ hasText: "Fixture analytics error" }).waitFor();
  console.log("PASS date, campaign, refresh, empty and error states");

  await supervisor.page.goto(site + "/supervisor/performance");
  await supervisor.page.getByRole("heading", { name: "Performance Analytics" }).waitFor();
  await supervisor.page.getByRole("table", { name: "Agent performance" }).waitFor();
  await supervisor.page.getByRole("combobox", { name: /^Campaign/ }).selectOption(fixture.campaign);
  await supervisor.page.getByRole("region", { name: "Sentiment distribution" })
    .getByText("Share of all 2 calls", { exact: false }).waitFor();
  await api("/analytics/overview", agent.token, undefined, 403);
  await agent.page.goto(site + "/dashboard/leads/" + fixture.lead);
  await agent.page.getByRole("heading", { name: /Lead score \d+\/100/ }).waitFor();
  await agent.page.getByText("lead-rules-v1", { exact: false }).waitFor();
  assert.equal(await agent.page.getByRole("button", { name: "Recalculate score" }).count(), 0);
  await api(`/leads/${fixture.lead}/score/recalculate`, agent.token, {});
  await agent.page.getByText("Score history", { exact: true }).click();
  assert.equal((await api(`/leads/${fixture.lead}/score`, agent.token)).history.length, 2);

  await page.unroute("**/api/analytics/overview?*");
  await page.goto(site + "/admin/leads");
  const details = page.getByRole("button", { name: "Score details", exact: true });
  await details.first().click();
  await page.getByRole("heading", { name: /Lead score \d+\/100/ }).waitFor();
  await page.getByRole("button", { name: "Hide score details" }).click();
  assert.equal(await page.getByRole("heading", { name: /Lead score \d+\/100/ }).count(), 0);
  console.log("PASS supervisor analytics, role restrictions, read-only score UI, and recalculation API");
} finally {
  await browser.close();
}
