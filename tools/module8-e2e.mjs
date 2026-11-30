import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";

const temp = process.env.TEMP;
const prefix = process.env.ECHOAI_PLAYWRIGHT_PREFIX ?? join(temp, "echoai-module8-browser");
const { chromium } = createRequire(join(prefix, "package.json"))("playwright-core");
const fixture = JSON.parse(readFileSync(join(process.env.ECHOAI_FIXTURE_DIR ?? temp, "echoai-module8-fixture.json"), "utf8").replace(/^\uFEFF/, ""));
const site = "http://localhost:13000";
const browser = await chromium.launch({ channel: "msedge" });

async function api(path, token, body, expected = 200, method = body === undefined ? "GET" : "POST") {
  const response = await fetch("http://127.0.0.1:18000/api" + path, {
    method, body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", ...(token && { Authorization: "Bearer " + token }) },
  });
  const payload = await response.json();
  assert.equal(response.status, expected, JSON.stringify(payload));
  return payload;
}

async function signIn(role) {
  const { access_token: token, user } = await api("/auth/login", null, fixture.users[role]);
  const context = await browser.newContext();
  await context.route(/^https?:/, route => new URL(route.request().url()).origin === site ? route.continue() : route.abort());
  const page = await context.newPage();
  await page.goto(site + "/login");
  await page.getByPlaceholder("name@echoai.com").fill(fixture.users[role].email);
  await page.getByPlaceholder("Enter your password").fill(fixture.users[role].password);
  await page.getByRole("button", { name: "Authorize Entry" }).click();
  await page.waitForURL(site + (role === "admin" ? "/admin" : role === "supervisor" ? "/supervisor" : "/dashboard"));
  const cookie = (await context.cookies(site)).find(item => item.name === "echoai_browser_session");
  assert.equal(cookie?.httpOnly, true);
  assert.equal(await page.evaluate(() => localStorage.getItem("echoai_token")), null);
  return { user, token, page };
}

const syntheticContact = "+92 (300) 991-2026";
const name = "Browser prospect " + fixture.suffix;
const customer = "We need automated reporting for a team of twelve. Please email the reporting plan to browser-fixture@example.com tomorrow at ten.";
try {
  const [admin, supervisor, agent, other] = await Promise.all(["admin", "supervisor", "agent", "other"].map(signIn));
  await admin.page.goto(site + "/admin/leads");
  await admin.page.getByLabel("Lead name", { exact: true }).fill(name);
  await admin.page.getByLabel("Contact", { exact: true }).fill(syntheticContact);
  await admin.page.getByRole("combobox", { name: /^Lead campaign/ }).selectOption(fixture.campaign);
  await admin.page.getByRole("combobox", { name: /^Initial owner/ }).selectOption(agent.user.id);
  await admin.page.getByRole("button", { name: "Create lead", exact: true }).click();
  const leadLink = admin.page.getByRole("link", { name, exact: true });
  await leadLink.waitFor();
  const leadId = (await leadLink.getAttribute("href")).split("/").at(-1);
  const path = "/crm/leads/" + leadId;
  const agentPath = site + "/dashboard/leads/" + leadId;
  await api(path, other.token, undefined, 403);
  await api("/admin/leads/" + leadId, agent.token, { assigned_agent_id: null }, 403, "PUT");

  const beforeSearch = performance.now();
  const search = await api("/crm/leads?q=3009912026", agent.token);
  const searchMs = Math.round(performance.now() - beforeSearch);
  assert.equal(search.items[0].id, leadId);
  await agent.page.goto(site + "/dashboard/leads");
  await agent.page.getByLabel("Search by name or contact").fill("3009912026");
  await agent.page.getByRole("combobox", { name: /^Lead temperature/ }).selectOption("unscored");
  await agent.page.getByRole("link", { name, exact: true }).click();
  await agent.page.getByLabel("Follow-up note").fill("Unsubmitted draft");
  await api(path + "/status", supervisor.token, { status: "qualified" }, 200, "PUT");
  await agent.page.getByText("Status · qualified", { exact: true }).waitFor();
  assert.equal(await agent.page.getByLabel("Follow-up note").inputValue(), "Unsubmitted draft");
  console.log(`PASS browser creation, assignment, phone search, temperature filter, and audited status change (local search ${searchMs} ms)`);

  const call = await api("/calls", agent.token, { campaign_id: fixture.campaign, lead_id: leadId }, 201);
  await api(`/calls/${call.id}/turns`, agent.token, {
    campaign_id: fixture.campaign, sequence: 0, speaker: "customer", transcript: customer,
  });
  await api(`/voice/sessions/${call.id}/end`, agent.token, {});
  await agent.page.getByRole("button", { name: "Schedule suggestion", exact: true }).waitFor({ timeout: 90000 });
  const interaction = (await api(path, agent.token)).calls.find(item => item.id === call.id);
  assert.equal(interaction.status, "disconnected");
  assert.ok(interaction.summary);
  assert.notEqual(interaction.analysis_status, "unavailable", "AI provider did not return a narrative summary");
  assert.equal(await agent.page.getByLabel("Follow-up note").inputValue(), "Unsubmitted draft");
  await agent.page.getByRole("button", { name: "View transcript and sentiment", exact: true }).click();
  await agent.page.getByText(customer, { exact: true }).waitFor();
  await agent.page.getByText("browser-fixture@example.com", { exact: false }).first().waitFor();
  await agent.page.getByRole("heading", { name: /Lead score \d+\/100/ }).waitFor();
  await agent.page.getByText("Overall sentiment", { exact: true }).waitFor();
  console.log("PASS automatic disconnect analysis, CRM live refresh, preserved draft, transcript, sentiment and lead score");

  const suggestion = agent.page.getByRole("button", { name: "Schedule suggestion", exact: true });
  await suggestion.click();
  await agent.page.getByLabel("Follow-up note").fill("CRM browser due reminder");
  await agent.page.getByRole("combobox", { name: /^Priority/ }).selectOption("high");
  const due = await agent.page.evaluate(() => {
    const date = new Date(Date.now() + 17000);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
  });
  await agent.page.getByLabel("Reminder date and time (local)").fill(due);
  await agent.page.getByRole("button", { name: "Save reminder", exact: true }).click();
  await agent.page.getByText(/high priority/).waitFor();
  await agent.page.getByRole("link", { name: "Back to leads", exact: true }).click();
  await agent.page.waitForURL(site + "/dashboard/leads");
  await agent.page.getByRole("heading", { name: "Follow-up reminders", exact: true }).waitFor();
  await agent.page.getByText("CRM browser due reminder", { exact: true }).waitFor({ timeout: 45000 });
  assert.equal((await api("/crm/reminders", other.token)).total, 0);
  assert.equal((await api(path, supervisor.token)).follow_ups[0].due, true);
  await supervisor.page.goto(site + "/supervisor/leads/" + leadId);
  const task = supervisor.page.getByRole("article").filter({ hasText: "CRM browser due reminder" });
  await task.getByText(/due now/i).waitFor();
  await task.getByRole("button", { name: "Complete follow-up", exact: true }).click();
  await task.getByText(/completed/i).waitFor();
  await agent.page.getByText("CRM browser due reminder", { exact: true }).waitFor({ state: "hidden", timeout: 20000 });
  const detail = await api(path, agent.token);
  assert.equal(detail.follow_ups[0].completed_by, supervisor.user.id);
  assert.equal(detail.follow_ups[0].status, "completed");
  console.log("PASS scheduling, automatic due reminder, scoped access, supervisor completion and retained history");

  await admin.page.goto(site + "/admin/reports");
  await admin.page.getByRole("combobox", { name: "Campaign" }).selectOption(fixture.campaign);
  const [download] = await Promise.all([
    admin.page.waitForEvent("download"),
    admin.page.getByRole("button", { name: "Download Call History CSV" }).click(),
  ]);
  let csv = "";
  for await (const chunk of await download.createReadStream()) csv += chunk.toString();
  assert.ok(csv.includes(call.id));
  assert.equal(csv.trim().split("\n").length, 2);

  const issued = await api("/admin/users/" + agent.user.id + "/reset-password", admin.token, {});
  const recoveryPage = await agent.page.context().newPage();
  const updatedPassword = "Temporary-recovered-fixture-only";
  await recoveryPage.goto(site + "/recover");
  await recoveryPage.getByLabel("Email", { exact: true }).fill(fixture.users.agent.email);
  await recoveryPage.getByLabel("Recovery code").fill(issued.recovery_code);
  await recoveryPage.getByLabel("New password").fill(updatedPassword);
  await recoveryPage.getByRole("button", { name: "Change password" }).click();
  await recoveryPage.getByText("Password changed. You can sign in now.").waitFor();
  await api(path, agent.token, undefined, 401);
  await api("/auth/login", null, { email: fixture.users.agent.email, password: updatedPassword });
  console.log("PASS filtered CSV download, browser password recovery and revocation of the previous session");
} finally {
  await browser.close();
}
