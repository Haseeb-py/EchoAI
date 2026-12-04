import type { Metadata } from "next";
import "./globals.css";
import SessionActivity from "@/components/auth/SessionActivity";

export const metadata: Metadata = {
  title: "EchoAI",
  description: "EchoAI Voice Intelligence Platform",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" data-scroll-behavior="smooth">
      <body className="antialiased"><SessionActivity />{children}</body>
    </html>
  );
}
