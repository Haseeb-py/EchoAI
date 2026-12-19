import { existsSync, mkdirSync, mkdtempSync } from "node:fs";
import { randomBytes } from "node:crypto";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { spawn, spawnSync } from "node:child_process";
import { setTimeout as delay } from "node:timers/promises";

const args = new Set(process.argv.slice(2));
const modes = ["--offline", "--demo", "--demo-cloud", "--demo-live", "--workspace"];
const allowed = new Set([...modes, "--check", "--open-browser", "--no-browser", "--help"]);
const root = dirname(fileURLToPath(import.meta.url));
const backend = join(root, "echoai-backend");
const voice = join(root, "VoicePipeline");
const next = join(root, "node_modules", "next", "dist", "bin", "next");
const windows = process.platform === "win32";
const ui = "http://127.0.0.1:3000";
const api = "http://127.0.0.1:8000";
const worker = "http://127.0.0.1:8081";
const check = args.has("--check");
const cloudDemo = args.has("--demo-cloud");
const liveDemo = args.has("--demo-live");
const demo = args.has("--demo") || cloudDemo || liveDemo || (!args.has("--workspace") && !args.has("--offline") && !check);
const offline = args.has("--offline") || check || (demo && !cloudDemo && !liveDemo);
const env = {
  ...process.env, NEXT_TELEMETRY_DISABLED: "1", ECHOAI_BACKEND_ORIGIN: api,
  NEXT_PUBLIC_ECHOAI_DEMO_MODE: demo ? "1" : "0",
};
const homeUrl = `${ui}/`;
const children = [];
let stopping = false;

function pythonFor(dir, venvs, imports, setup) {
  const paths = venvs.map(name => join(dir, name, windows ? "Scripts/python.exe" : "bin/python"));
  for (const path of paths) {
    if (!existsSync(path)) continue;
    const probe = spawnSync(path, ["-B", "-c", imports], { cwd: dir, stdio: "ignore", timeout: 15000 });
    if (probe.status === 0) return path;
  }
  throw new Error(`No working Python environment in ${dir}. ${setup}`);
}

async function assertFree(port) {
  await new Promise((resolve, reject) => {
    const server = createServer();
    server.once("error", error => reject(new Error(`Cannot listen on 127.0.0.1:${port} (${error.code}). Stop the existing service first.`)));
    server.listen(port, "127.0.0.1", () => server.close(resolve));
  });
}

function stop(code) {
  if (stopping) return;
  stopping = true;
  for (const child of [...children].reverse()) {
    if (!child.pid || child.exitCode !== null || child.signalCode !== null) continue;
    if (windows) {
      // Next dev starts a child server; terminate only the process trees we started.
      spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true, stdio: "ignore", timeout: 5000 });
    } else {
      try { process.kill(-child.pid, "SIGTERM"); } catch (error) {
        if (error.code !== "ESRCH") console.warn(`[echoai] Could not stop process ${child.pid}.`);
      }
    }
  }
  process.exitCode = code;
}

function start(label, executable, parameters, cwd) {
  console.log(`[echoai] Starting ${label}`);
  const child = spawn(executable, parameters, { cwd, env, stdio: "inherit", detached: !windows, windowsHide: true });
  children.push(child);
  child.once("error", error => { console.error(`[echoai] ${label}: ${error.message}`); stop(1); });
  child.once("exit", (code, signal) => {
    if (!stopping) {
      console.error(`[echoai] ${label} exited unexpectedly (${signal ?? code}).`);
      stop(code || 1);
    }
  });
}

async function waitFor(url, deadline) {
  while (!stopping && Date.now() < deadline) {
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2500) });
      const ok = response.ok;
      await response.body?.cancel();
      if (ok) return;
    } catch { /* The process may still be starting. */ }
    await delay(500);
  }
  if (!stopping) throw new Error(`Startup timed out waiting for ${url}. See service logs above.`);
}

async function verifyOfflineLogin() {
  // Exercise the same origin the browser uses, not just the direct backend.
  const signIn = await fetch(`${ui}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-EchoAI-Browser": "1" },
    body: JSON.stringify({ email: "admin@echoai.com", password: "AdminPass123" }),
    signal: AbortSignal.timeout(8000),
  });
  const cookie = signIn.headers.get("set-cookie") ?? "";
  const payload = await signIn.json();
  if (!signIn.ok || !cookie.includes("HttpOnly") || payload.access_token || payload.user?.role !== "admin") {
    throw new Error("The local browser login smoke test failed.");
  }
  const session = await fetch(`${ui}/api/auth/session`, {
    headers: { "X-EchoAI-Browser": "1", Cookie: cookie.split(";")[0] },
    signal: AbortSignal.timeout(8000),
  });
  if (session.status !== 204) throw new Error("The local login cookie did not authorize a session.");
  console.log("[echoai] Smoke check passed: all services, same-origin login, and authenticated session.");
  if (demo) {
    async function records(path) {
      const response = await fetch(`${ui}${path}`, {
        headers: { "X-EchoAI-Browser": "1", Cookie: cookie.split(";")[0] },
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) throw new Error(`Demo workspace check failed: ${path} returned ${response.status}.`);
      return response.json();
    }
    const [campaigns, scripts, knowledge] = await Promise.all([
      records("/api/admin/analytics/campaigns"), records("/api/admin/scripts"), records("/api/knowledge"),
    ]);
    const callCount = campaigns.reduce((total, row) => total + row.total_calls, 0);
    console.log(`[echoai] Demo workspace: ${callCount} calls, ${campaigns.length} campaigns, ${scripts.length} scripts, ${knowledge.length} knowledge entries.`);
    if (callCount < 500 || campaigns.length < 6 || scripts.length < 6 || knowledge.length < 12) {
      throw new Error("This database is missing demo records. To check a fresh fixture without overwriting this one, point ECHOAI_DEMO_DATABASE at a new echoai-demo.db in an existing local directory.");
    }
  }
}

async function main() {
  if (args.has("--help")) {
    console.log("Start-EchoAI.bat [--demo | --demo-cloud | --demo-live | --workspace | --offline] [--no-browser] [--check]");
    console.log("  --demo       Default: open the homepage with 500+ synthetic calls in a persistent local database.");
    console.log("  --workspace  Use the existing configured database and provider settings without adding demo data.");
    console.log("  --demo-cloud Use the same demo database with configured Groq for AI drafting; provider usage may incur charges.");
    console.log("  --demo-live  Use the same demo database with configured Groq, Deepgram and LiveKit; usage may incur charges.");
    console.log("  --offline    Use a fresh fixture database and disable cloud voice and AI.");
    console.log("  --check      Run the offline startup and sign-in smoke test, plus data checks with --demo, then stop.");
    return;
  }
  const unknown = [...args].find(arg => !allowed.has(arg));
  if (unknown) throw new Error(`Unknown option: ${unknown}. Use --help.`);
  if (modes.filter(mode => args.has(mode)).length > 1 || (check && (args.has("--workspace") || cloudDemo || liveDemo))) {
    throw new Error("Choose one workspace mode. --check is only available for --demo or --offline.");
  }
  if (Number(process.versions.node.split(".")[0]) < 22) throw new Error("Use Node.js 22 or newer.");
  if (env.ECHOAI_ENV?.trim().toLowerCase() === "production") throw new Error("This launcher is development-only.");
  if (!existsSync(next)) throw new Error("Next.js is missing. Run npm ci from the repository root.");
  const appPython = pythonFor(backend, [".venv", "venv"], "import bcrypt, fastapi, uvicorn, python_multipart",
    "Install dependencies with that environment's python -m pip install -r requirements.txt.");
  const voicePython = pythonFor(voice, [".venv", "venv"], "import echoai_voice, livekit.rtc, uvicorn",
    "Install the worker with that environment's python -m pip install -e . from VoicePipeline.");
  await Promise.all([3000, 8000, 8081].map(assertFree));

  let demoPath;
  if (offline || cloudDemo || liveDemo) {
    const defaultDemoDir = join(backend, ".local-demo");
    if (demo && !env.ECHOAI_DEMO_DATABASE) mkdirSync(defaultDemoDir, { recursive: true });
    const dbPath = demo
      ? (env.ECHOAI_DEMO_DATABASE ? resolve(env.ECHOAI_DEMO_DATABASE) : join(defaultDemoDir, "echoai-demo.db"))
      : join(mkdtempSync(join(tmpdir(), "echoai-manual-")), "fixture.db");
    if (demo) demoPath = dbPath;
    Object.assign(env, {
      DATABASE_URL: `sqlite:///${dbPath.replaceAll("\\", "/")}`,
      SECRET_KEY: randomBytes(32).toString("hex"),
      ECHOAI_INTERNAL_VOICE_SECRET: randomBytes(32).toString("hex"),
      ECHOAI_ENABLE_VOICE_DEMO: "0",
    });
    if (!liveDemo) Object.assign(env, { LIVEKIT_URL: "", LIVEKIT_API_KEY: "", LIVEKIT_API_SECRET: "", DEEPGRAM_API_KEY: "" });
    if (offline) Object.assign(env, { PYTHON_DOTENV_DISABLED: "1", GROQ_API_KEY: "" });
    else {
      env.PYTHON_DOTENV_DISABLED = "0";
      const providerKeys = liveDemo ? ["GROQ_API_KEY", "DEEPGRAM_API_KEY", "LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"] : ["GROQ_API_KEY"];
      for (const key of providerKeys) if (!env[key]) delete env[key];
    }
    console.log(`[echoai] ${liveDemo ? "Live demo" : cloudDemo ? "Cloud-enabled demo" : "Offline fixture"} database: ${dbPath}`);
    if (cloudDemo) console.log("[echoai] Groq drafting is enabled when configured; provider requests may incur charges. Voice providers remain disabled.");
    if (liveDemo) {
      console.log("[echoai] Live Groq, Deepgram and LiveKit are enabled when configured. Provider usage can incur charges, including queued post-call jobs.");
      for (const dir of [backend, voice]) if (!existsSync(join(dir, ".env"))) console.warn(`[echoai] ${dir} has no .env; configure the relevant provider credentials there or in the environment.`);
    }
  } else {
    console.log("[echoai] Regular workspace: demo records are not loaded. Run Start-EchoAI.bat without --workspace for the populated demo.");
    for (const dir of [backend, voice]) {
      if (!existsSync(join(dir, ".env"))) console.warn(`[echoai] ${dir} has no .env; voice requires provider settings in .env or the environment.`);
    }
  }
  env.VOICE_WORKER_URL = worker;
  env.ECHOAI_BACKEND_URL = api;
  if (offline || cloudDemo || liveDemo || env.ECHOAI_SEED_DEMO_USERS === "1") {
    const seedArgs = demo ? ["-B", "seed_demo.py", "--database", demoPath] : ["-B", "seed_test_users.py"];
    const seed = spawnSync(appPython, seedArgs, { cwd: backend, env, stdio: "inherit", windowsHide: true });
    if (seed.status !== 0) throw new Error("Could not seed the development accounts.");
  }

  start("VoicePipeline (8081)", voicePython, ["-B", "-m", "uvicorn", "echoai_voice.ui.server:app", "--host", "127.0.0.1", "--port", "8081"], voice);
  start("FastAPI (8000)", appPython, ["-B", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"], backend);
  start("Next.js (3000)", process.execPath, [next, "dev", "--hostname", "127.0.0.1", "--port", "3000"], root);
  const deadline = Date.now() + 90000;
  await Promise.all([waitFor(`${worker}/openapi.json`, deadline), waitFor(`${api}/api/ready`, deadline), waitFor(homeUrl, deadline)]);
  await waitFor(`${ui}/api/ready`, deadline);
  if (stopping) return;
  console.log(`[echoai] ${demo ? "Synthetic demo" : offline ? "Offline test" : "Regular"} workspace ready: ${homeUrl}`);
  if (check) {
    await verifyOfflineLogin();
    stop(0);
  } else if (windows && args.has("--open-browser") && !args.has("--no-browser")) {
    spawn("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", `Start-Process '${homeUrl}'`],
      { windowsHide: true, stdio: "ignore" }).on("error", () => console.warn("[echoai] Open the homepage manually."));
  }
}

process.on("SIGINT", () => stop(0));
process.on("SIGTERM", () => stop(0));
main().catch(error => { console.error(`[echoai] ${error.message}`); stop(1); });
