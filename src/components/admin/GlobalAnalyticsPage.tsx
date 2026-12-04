import { AdminScreenShell } from "@/components/admin/AdminScreenShell";
import CallAnalytics from "@/components/shared/CallAnalytics";

export default function GlobalAnalyticsPage() {
  return <AdminScreenShell activeKey="analytics" contextLabel="Analytics" eyebrow="Admin" title="Global Analytics"
    description="Compare call activity, customer sentiment, and conversion across campaigns.">
    <CallAnalytics showAdminInsights />
  </AdminScreenShell>;
}
