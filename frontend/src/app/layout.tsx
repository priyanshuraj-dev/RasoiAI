import type { Metadata } from "next";
import { Hind, Yatra_One } from "next/font/google";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { MotionProvider } from "@/components/winter/MotionProvider";
import { WinterKitchenBackdrop } from "@/components/winter/WinterKitchenBackdrop";
import { WinterTuneButton } from "@/components/winter/WinterTuneButton";
import "./globals.css";

const yatraOne = Yatra_One({
  weight: "400",
  subsets: ["latin"],
  variable: "--font-yatra",
  display: "swap",
});

const hind = Hind({
  weight: ["400", "500", "600"],
  subsets: ["latin"],
  variable: "--font-hind",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Andaaz Se · From memories to recipes",
  description:
    "Preserve traditional home-cooking knowledge. Convert Hindi, English, and Hinglish cooking videos into structured, beginner-friendly recipes with visual checkpoints.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${yatraOne.variable} ${hind.variable}`}>
      <body className="relative min-h-screen bg-[#ffffff] text-[#2d3f55] selection:bg-[#f08a24]/20 selection:text-[#1f3a5f]">
        <AuthProvider>
          <MotionProvider>
            <WinterKitchenBackdrop />
            <div className="relative z-10">{children}</div>
            <WinterTuneButton />
          </MotionProvider>
        </AuthProvider>
      </body>
    </html>
  );
}
