import type { Metadata, Viewport } from "next";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@fontsource-variable/sora";
import "@fontsource-variable/space-grotesk";
import "@fontsource/material-symbols-rounded/latin-400.css";
import "./globals.css";
import { RunProvider } from "../lib/runStore";
import { AuthGate } from "../components/auth/AuthGate";

export const metadata: Metadata = {
  title: "varimo",
  description: "Many originals from one master — video variant studio, Fast daily packs from your phone or desktop",
  appleWebApp: {
    capable: true,
    title: "varimo",
    statusBarStyle: "black-translucent",
  },
  formatDetection: { telephone: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#e7f1f2",
};

// Prevent static HTML shells from being cached by RunPod's CDN with stale JS refs.
export const dynamic = "force-dynamic";
export const revalidate = 0;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full flex flex-col bg-bg text-text">
        <RunProvider>
          <AuthGate>{children}</AuthGate>
        </RunProvider>
      </body>
    </html>
  );
}
