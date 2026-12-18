"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { formatNavbarIdentity } from "@/lib/amplifyConfig";
import { useAuth } from "./auth/AuthProvider";
import { AndaazLogoSvg } from "./winter/WinterIcons";

const NAV_LINKS = [
  { href: "/#upload", label: "Upload" },
  { href: "/#how", label: "How it works" },
  { href: "/#sample", label: "Sample recipe" },
  { href: "/#why", label: "Why Andaaz Se" },
];

const LIGHT_COLORS = ["#d6322e", "#f08a24", "#5b8c5a", "#bcd7ee"];

export function Navbar() {
  const pathname = usePathname();
  const { status, user, isConfigured, login, signup, logout } = useAuth();
  const displayIdentity = formatNavbarIdentity(user?.email);
  const isRecipesPage = pathname === "/recipes";

  return (
    <header className="sticky top-0 z-20 border-b-[3px] border-[#1f3a5f] bg-[rgba(255,255,255,0.93)] backdrop-blur-[8px]">
      <div className="mx-auto flex max-w-[1160px] items-center justify-between gap-4 px-6 py-2.5">
        <Link href="/" className="flex shrink-0 items-center gap-3 no-underline">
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

        <nav aria-label="Main" className="hidden items-center lg:flex">
          {NAV_LINKS.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="mx-3 text-[17px] font-medium text-[#1f3a5f] no-underline transition-colors hover:text-[#d6322e]"
            >
              {item.label}
            </Link>
          ))}
          {status === "authenticated" && (
            <Link
              href="/recipes"
              className={`mx-3 text-[17px] font-semibold no-underline transition-colors ${
                isRecipesPage
                  ? "text-[#d6322e] underline decoration-2 underline-offset-4"
                  : "text-[#1f3a5f] hover:text-[#d6322e]"
              }`}
            >
              My Recipes
            </Link>
          )}
        </nav>

        <div className="flex shrink-0 items-center gap-2.5">
          {status === "loading" ? (
            <span className="inline-flex items-center gap-2 rounded-full border-2 border-[#bcd7ee] bg-[#f4f9fd] px-3.5 py-1.5 text-[14px] font-medium text-[#5a6f86]">
              <span className="h-2 w-2 animate-pulse rounded-full bg-[#f08a24]" aria-hidden="true" />
              Session...
            </span>
          ) : status === "authenticated" && user ? (
            <>
              <Link
                href="/recipes"
                className={`inline-flex items-center rounded-full border-2 px-3.5 py-1.5 text-[14px] font-semibold no-underline transition-colors lg:hidden ${
                  isRecipesPage
                    ? "border-[#d6322e] bg-[#fdeceb] text-[#d6322e]"
                    : "border-[#bcd7ee] bg-white text-[#1f3a5f] hover:border-[#1f3a5f]"
                }`}
              >
                My Recipes
              </Link>
              <span
                title={displayIdentity}
                className="hidden max-w-[220px] items-center gap-2 truncate rounded-full border-2 border-[#bcd7ee] bg-[#e6f1fa] px-3.5 py-1.5 text-[14px] font-semibold text-[#1f3a5f] sm:inline-flex"
              >
                <span className="h-2 w-2 shrink-0 rounded-full bg-[#5b8c5a]" aria-hidden="true" />
                <span className="truncate">{displayIdentity}</span>
              </span>
              <button
                type="button"
                onClick={() => {
                  void logout();
                }}
                className="cursor-pointer rounded-full border-2 border-[#1f3a5f] bg-white px-4 py-2 text-[15px] font-semibold text-[#1f3a5f] transition-colors hover:border-[#d6322e] hover:bg-[#fdeceb] hover:text-[#d6322e]"
              >
                Log out
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                disabled={!isConfigured}
                onClick={() => {
                  void login();
                }}
                className="cursor-pointer rounded-full border-2 border-[#1f3a5f] bg-white px-4 py-2 text-[15px] font-semibold text-[#1f3a5f] transition-colors hover:bg-[#f4f9fd] disabled:cursor-not-allowed disabled:opacity-45"
              >
                Sign in
              </button>
              <button
                type="button"
                disabled={!isConfigured}
                onClick={() => {
                  void signup();
                }}
                className="inline-flex cursor-pointer items-center gap-2 rounded-full border-2 border-[#1f3a5f] bg-[#1f3a5f] px-4 py-2 text-[15px] font-semibold text-white transition-opacity hover:opacity-95 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <span className="h-2 w-2 rounded-full bg-[#f08a24]" aria-hidden="true" />
                Sign up
              </button>
            </>
          )}
        </div>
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
