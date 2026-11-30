import type { Metadata } from "next";
import LoginForm from "@/components/auth/LoginForm";

export const metadata: Metadata = {
  title: "Login | EchoAI",
  description: "Secure operator login for EchoAI.",
};

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{
    email?: string;
    registered?: string;
    next?: string;
    fresh?: string;
  }>;
}) {
  const query = await searchParams;
  return (
    <LoginForm
      initialEmail={typeof query.email === "string" ? query.email : ""}
      initialRegistered={query.registered === "1"}
      nextPath={typeof query.next === "string" ? query.next : ""}
      fresh={query.fresh === "1"}
    />
  );
}
