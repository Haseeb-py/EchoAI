"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { ApiError, apiGet, apiPost } from "@/lib/api-client";
import { clearAuthSession, getStoredAuthToken } from "@/lib/auth";

export default function SessionActivity() {
  const router = useRouter();
  useEffect(() => {
    let previous = "";
    let last = 0;
    const handleExpiry = (token: string, error: unknown) => {
      if (getStoredAuthToken() === token && error instanceof ApiError && [401, 403].includes(error.status)) {
        clearAuthSession();
        router.replace("/login");
      }
    };
    const onActivity = () => {
      const token = getStoredAuthToken();
      if (!token || (token === previous && Date.now() - last < 60000)) return;
      previous = token;
      last = Date.now();
      void apiPost("/api/auth/activity", undefined, token).catch(error => handleExpiry(token, error));
    };
    window.addEventListener("pointerdown", onActivity);
    window.addEventListener("keydown", onActivity);
    const timer = window.setInterval(() => {
      const token = getStoredAuthToken();
      if (token) void apiGet("/api/auth/session", token).catch(error => handleExpiry(token, error));
    }, 60000);
    return () => {
      window.removeEventListener("pointerdown", onActivity);
      window.removeEventListener("keydown", onActivity);
      window.clearInterval(timer);
    };
  }, [router]);
  return null;
}
