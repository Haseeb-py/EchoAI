import { SupervisorScreenShell } from "@/components/supervisor/SupervisorScreenShell";
import CallAnalytics from "@/components/shared/CallAnalytics";

export default function PerformancePage() {
  return <SupervisorScreenShell activeKey="performance" contextLabel="Performance" eyebrow="Supervisor" title="Performance Analytics"
    description="Track agent and campaign performance from retained call data.">
    <CallAnalytics />
  </SupervisorScreenShell>;
}
