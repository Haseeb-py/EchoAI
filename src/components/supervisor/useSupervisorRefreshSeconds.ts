"use client";

/**
 * Supervisor live views have a fixed cadence: the SRS requires active calls,
 * transcripts, and escalations to refresh every five seconds.  Keeping this
 * behind a hook preserves one shared policy across all supervisor screens.
 */
export function useSupervisorRefreshSeconds() {
  return 5;
}
