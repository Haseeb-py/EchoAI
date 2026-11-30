"use client";

import { useEffect, useState } from "react";
import { SupervisorScreenShell } from "@/components/supervisor/SupervisorScreenShell";
import { Card } from "@/components/ui/ui-components";
import { apiGet, apiPut } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";

type Preference = {
  refresh_seconds: number;
  alert_sounds_enabled: boolean;
  in_app_notifications_enabled: boolean;
  default_landing_route: "/supervisor" | "/supervisor/activity" | "/supervisor/escalations";
};

export default function SupervisorSettingsPage() {
  const [settings, setSettings] = useState<Preference | null>(null);
  const [message, setMessage] = useState("Loading preferences…");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    apiGet<Preference>("/api/supervisor/preferences", getStoredAuthToken())
      .then(data => { setSettings(data); setMessage(""); })
      .catch(error => setMessage(error instanceof Error ? error.message : "Unable to load preferences."));
  }, []);

  async function save() {
    if (!settings) return;
    setSaving(true);
    try {
      setSettings(await apiPut<Preference>("/api/supervisor/preferences", settings, getStoredAuthToken()));
      setMessage("Default landing page saved.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unable to save preferences.");
    } finally {
      setSaving(false);
    }
  }

  return <SupervisorScreenShell activeKey="settings" contextLabel="Settings" eyebrow="Supervisor / Preferences" title="Supervisor Settings" description="Choose where to land after signing in. Live escalation views refresh every five seconds.">
    <Card className="max-w-lg !p-5">
      {settings && <form onSubmit={event => { event.preventDefault(); void save(); }} className="space-y-3">
        <label className="block">Default landing page
          <select className="mt-2 block w-full rounded border border-white/15 bg-[#191c28] p-2" disabled={saving}
            value={settings.default_landing_route}
            onChange={event => setSettings({ ...settings, default_landing_route: event.target.value as Preference["default_landing_route"] })}>
            <option value="/supervisor">Overview</option>
            <option value="/supervisor/activity">Live activity</option>
            <option value="/supervisor/escalations">Escalations</option>
          </select>
        </label>
        <button type="submit" disabled={saving} className="rounded bg-[#b9b7ff] px-4 py-2 text-[#20264b] disabled:opacity-50">Save</button>
      </form>}
      <p role="status" className="mt-3 text-sm text-white/70">{message}</p>
    </Card>
  </SupervisorScreenShell>;
}
