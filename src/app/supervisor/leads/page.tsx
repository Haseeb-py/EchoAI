import { SupervisorScreenShell } from "@/components/supervisor/SupervisorScreenShell";
import CrmDirectory from "@/components/shared/CrmDirectory";

export default function SupervisorLeadsPage() {
  return <SupervisorScreenShell activeKey="leads" contextLabel="Leads" eyebrow="Supervisor" title="Leads & CRM" description="Review team leads and due follow-ups.">
    <CrmDirectory basePath="/supervisor/leads" />
  </SupervisorScreenShell>;
}
