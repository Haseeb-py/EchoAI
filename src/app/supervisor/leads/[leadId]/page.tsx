import { SupervisorScreenShell } from "@/components/supervisor/SupervisorScreenShell";
import CrmLeadDetail from "@/components/shared/CrmLeadDetail";

export default async function SupervisorLeadPage({ params }: { params: Promise<{ leadId: string }> }) {
  return <SupervisorScreenShell activeKey="leads" contextLabel="Lead detail" eyebrow="Supervisor / CRM" title="Lead detail" description="Review the lead's history and manage follow-ups.">
    <CrmLeadDetail leadId={(await params).leadId} basePath="/supervisor/leads" />
  </SupervisorScreenShell>;
}
