import PersistedSupervisorCallCockpitPage from "@/components/supervisor/PersistedSupervisorCallCockpitPage";

export default async function SupervisorCallCockpitRoute({ params }: { params: Promise<{ callId: string }> }) {
  return <PersistedSupervisorCallCockpitPage callId={(await params).callId} />;
}
