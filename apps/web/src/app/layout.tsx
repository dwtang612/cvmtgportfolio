import type { Metadata } from "next";
import {
  EB_Garamond,
  Geist_Mono,
  Marcellus,
  Nunito,
} from "next/font/google";

import { SiteHeader } from "@/components/site_header";

import "./globals.css";

const nunito = Nunito({
  variable: "--font-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

const ebGaramond = EB_Garamond({
  variable: "--font-display",
  subsets: ["latin"],
  weight: ["500", "600", "700"],
  style: ["normal", "italic"],
});

const marcellus = Marcellus({
  variable: "--font-plaque",
  subsets: ["latin"],
  weight: ["400"],
});

export const metadata: Metadata = {
  title: "MTG Portfolio",
  description:
    "Inventory, computer-vision card recognition, and AI deck building for Magic: The Gathering collections.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${nunito.variable} ${geistMono.variable} ${ebGaramond.variable} ${marcellus.variable} h-full antialiased`}
    >
      <body className="min-h-full bg-background text-foreground flex flex-col">
        <SiteHeader />
        <main className="flex-1">{children}</main>
      </body>
    </html>
  );
}
