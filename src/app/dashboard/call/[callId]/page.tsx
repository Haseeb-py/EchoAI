import PersistedCallDetailPage from "@/components/dashboard/PersistedCallDetailPage";

export default async function DashboardCallCockpitRoute({ params }: { params: Promise<{ callId: string }> }) {
  return <PersistedCallDetailPage callId={(await params).callId} />;
}
