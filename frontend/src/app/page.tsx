import { Footer } from "@/components/Footer";
import { HeroSection } from "@/components/HeroSection";
import { HowItWorks } from "@/components/HowItWorks";
import { Navbar } from "@/components/Navbar";
import { RecipeExample } from "@/components/RecipeExample";
import { UploadShowcase } from "@/components/UploadShowcase";
import { WhyAndaazSe } from "@/components/WhyAndaazSe";

export default function HomePage() {
  return (
    <div id="top" className="relative flex min-h-screen flex-col">
      <Navbar />
      <main className="relative flex-1">
        <HeroSection />
        <UploadShowcase />
        <HowItWorks />
        <RecipeExample />
        <WhyAndaazSe />
      </main>
      <Footer />
    </div>
  );
}
