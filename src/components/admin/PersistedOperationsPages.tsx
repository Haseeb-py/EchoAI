import { AdminScreenShell } from "@/components/admin/AdminScreenShell";
import CrmDirectory from "@/components/shared/CrmDirectory";

export function PersistedLeadsPage() {
  return <AdminScreenShell activeKey="leads" contextLabel="Leads" eyebrow="Admin" title="Leads & CRM" description="Manage assignments, interactions and follow-ups.">
    <CrmDirectory basePath="/admin/leads" admin />
  </AdminScreenShell>;
}
