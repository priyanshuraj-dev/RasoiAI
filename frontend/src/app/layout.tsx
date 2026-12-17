import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Andaaz Se — From memories to recipes",
  description:
    "Preserve traditional home-cooking knowledge. Convert Hindi, English, and Hinglish cooking videos into structured, beginner-friendly recipes with visual checkpoints.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-parchment text-tamarind selection:bg-turmeric/20 selection:text-tamarind">
        {children}
      </body>
    </html>
  );
}
