import { AgentScreenShell } from "@/components/dashboard/AgentScreenShell";
import CrmLeadDetail from "@/components/shared/CrmLeadDetail";

export default function PersistedAgentLeadDetailPage({ leadId }: { leadId: string }) {
  return <AgentScreenShell activeKey="leads" contextLabel="Lead detail" eyebrow="Agent / CRM" title="Lead detail" description="Review interactions, scores, and scheduled follow-ups.">
    <CrmLeadDetail leadId={leadId} basePath="/dashboard/leads" />
  </AgentScreenShell>;
}
