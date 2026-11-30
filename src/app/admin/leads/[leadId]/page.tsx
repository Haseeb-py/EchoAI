import { AdminScreenShell } from "@/components/admin/AdminScreenShell";
import CrmLeadDetail from "@/components/shared/CrmLeadDetail";

export default async function AdminLeadPage({ params }: { params: Promise<{ leadId: string }> }) {
  return <AdminScreenShell activeKey="leads" contextLabel="Lead detail" eyebrow="Admin / CRM" title="Lead detail" description="Review the lead's history and manage follow-ups.">
    <CrmLeadDetail leadId={(await params).leadId} basePath="/admin/leads" />
  </AdminScreenShell>;
}
