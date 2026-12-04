import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";

export type CallSupervision = {
  status: string;
  takeover_active: boolean;
  takeover_pending: boolean;
  supervisor_name: string | null;
  may_join: boolean;
  alert: { id: string; reason: string; severity: string; status: "new" | "acknowledged" | "resolved" } | null;
};

export function useCallSupervision(callId: string | null) {
  const [snapshot, setSnapshot] = useState<{ callId: string; status: CallSupervision } | null>(null);
  useEffect(() => {
    if (!callId) return;
    let stopped = false;
    let timer: number | undefined;
    async function poll() {
      try {
        const status = await apiGet<CallSupervision>(`/api/calls/${callId}/supervision`, getStoredAuthToken());
        if (stopped) return;
        setSnapshot({ callId: callId!, status });
        if (status.status !== "active") return;
      } catch { /* Keep the last confirmed state and retry transient failures. */ }
      if (!stopped) timer = window.setTimeout(() => void poll(), 750);
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [callId]);
  return snapshot?.callId === callId ? snapshot.status : null;
}
