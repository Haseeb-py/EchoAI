"use client";

import Link from "next/link";
import { FormEvent, useState } from "react";
import { apiPost } from "@/lib/api-client";

export default function RecoverPage() {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");

  async function recover(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await apiPost("/api/auth/recover", { email: values.get("email"), code: values.get("code"), password: values.get("password") });
      setDone(true);
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to reset the password."); }
    finally { setBusy(false); }
  }

  return <main className="mx-auto max-w-lg space-y-5 px-6 py-16 text-white">
    <h1 className="text-3xl font-semibold">Recover your account</h1>
    <p>Enter the single-use code your workspace administrator issued.</p>
    {error && <p role="alert">{error}</p>}
    {done ? <p role="status">Password changed. You can sign in now.</p> : <form onSubmit={recover} className="grid gap-4">
      <label>Email<input name="email" required type="email" autoComplete="email" className="block w-full rounded bg-slate-800 px-3 py-2" /></label>
      <label>Recovery code<input name="code" required type="password" autoComplete="one-time-code" className="block w-full rounded bg-slate-800 px-3 py-2" /></label>
      <label>New password<input name="password" required type="password" minLength={8} maxLength={128}
        autoComplete="new-password" className="block w-full rounded bg-slate-800 px-3 py-2" /></label>
      <button disabled={busy} type="submit" className="rounded bg-indigo-600 px-4 py-2">Change password</button>
    </form>}
    <Link href="/login" className="text-indigo-300 underline">Back to sign in</Link>
  </main>;
}
