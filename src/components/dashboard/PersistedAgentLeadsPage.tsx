import { AgentScreenShell } from "@/components/dashboard/AgentScreenShell";
import CrmDirectory from "@/components/shared/CrmDirectory";

export default function PersistedAgentLeadsPage() {
  return <AgentScreenShell activeKey="leads" contextLabel="Leads" eyebrow="Agent" title="Leads & CRM" description="Review your assigned leads and due follow-ups.">
    <CrmDirectory basePath="/dashboard/leads" />
  </AgentScreenShell>;
}
