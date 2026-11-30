import PersistedAgentLeadDetailPage from "@/components/dashboard/PersistedAgentLeadDetailPage";

export default async function DashboardLeadDetailRoute({ params }: { params: Promise<{ leadId: string }> }) {
  return <PersistedAgentLeadDetailPage leadId={(await params).leadId} />;
}
