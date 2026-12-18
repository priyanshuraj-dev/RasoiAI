"use client";

import Link from "next/link";
import { AndaazLogoSvg } from "./winter/WinterIcons";

const NAV_LINKS = [
  { href: "#upload", label: "Upload" },
  { href: "#how", label: "How it works" },
  { href: "#sample", label: "Sample recipe" },
  { href: "#why", label: "Why Andaaz Se" },
];

const LIGHT_COLORS = ["#d6322e", "#f08a24", "#5b8c5a", "#bcd7ee"];

export function Navbar() {
  return (
    <header className="sticky top-0 z-20 border-b-[3px] border-[#1f3a5f] bg-[rgba(255,255,255,0.93)] backdrop-blur-[8px]">
      <div className="mx-auto flex max-w-[1160px] items-center justify-between gap-4 px-6 py-2.5">
        <Link href="#top" className="flex items-center gap-3 no-underline">
          <AndaazLogoSvg className="h-11 w-11 shrink-0" />
          <span className="flex flex-col">
            <b className="block font-[family-name:var(--font-display)] text-[24px] leading-[1.1] font-normal text-[#1f3a5f]">
              Andaaz Se
            </b>
            <small className="block text-[13px] leading-[1.2] text-[#5a6f86]">
              From memories to recipes
            </small>
          </span>
        </Link>

        <nav aria-label="Main" className="hidden items-center md:flex">
          {NAV_LINKS.map((item) => (
            <a
              key={item.href}
              href={item.href}
              className="mx-3.5 text-[18px] font-medium text-[#1f3a5f] no-underline transition-colors hover:text-[#d6322e]"
            >
              {item.label}
            </a>
          ))}
        </nav>

        <a
          href="#upload"
          className="inline-flex items-center gap-2 rounded-full border-2 border-[#1f3a5f] bg-[#1f3a5f] px-[22px] py-2.5 text-[16px] font-semibold text-white no-underline transition-opacity hover:opacity-95"
        >
          <span className="h-2 w-2 rounded-full bg-[#f08a24]" aria-hidden="true" />
          Try studio
        </a>
      </div>

      {/* Festive lights under the header */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute top-full right-0 left-0 flex justify-around"
      >
        {Array.from({ length: 26 }).map((_, index) => (
          <i
            key={index}
            className="festive-light block h-[19px] w-[12px] rounded-t-[50%] rounded-b-[55%]"
            style={{ backgroundColor: LIGHT_COLORS[index % 4] }}
          />
        ))}
      </div>
    </header>
  );
}
