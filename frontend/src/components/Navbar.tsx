import Link from "next/link";
import { BrandMark } from "./Icons";

const NAV_LINKS = [
  { href: "#upload", label: "Upload" },
  { href: "#how-it-works", label: "How it works" },
  { href: "#example-recipe", label: "Sample recipe" },
  { href: "#why-andaaz-se", label: "Why Andaaz Se" },
];

export function Navbar() {
  return (
    <header className="sticky top-0 z-30 border-b border-linen/80 bg-parchment/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3.5 sm:px-6 lg:px-8">
        <Link href="/" className="group flex items-center gap-3">
          <BrandMark className="h-9 w-9 transition-transform duration-300 group-hover:scale-105" />
          <div className="flex flex-col">
            <span className="font-[family-name:var(--font-display)] text-xl font-semibold tracking-tight text-tamarind">
              Andaaz Se
            </span>
            <span className="text-[11px] tracking-wide text-cinnamon">
              From memories to recipes
            </span>
          </div>
        </Link>

        <nav aria-label="Primary navigation" className="hidden items-center gap-7 md:flex">
          {NAV_LINKS.map((item) => (
            <a
              key={item.href}
              href={item.href}
              className="text-sm font-medium text-cinnamon transition-colors hover:text-carrot"
            >
              {item.label}
            </a>
          ))}
        </nav>

        <a
          href="#upload"
          className="inline-flex items-center rounded-full bg-tamarind px-4 py-2 text-sm font-medium text-parchment transition-colors hover:bg-carrot"
        >
          Try preview
        </a>
      </div>
    </header>
  );
}
