import { BackendStatusPill } from "./BackendStatusPill";
import { AndaazLogoSvg } from "./winter/WinterIcons";

export function Footer() {
  return (
    <footer className="mt-[84px]">
      <div className="rasoi-shelf w-full" aria-hidden="true" />
      <div className="mx-auto max-w-[1160px] px-6 pt-[34px] pb-11">
        <div className="flex flex-wrap items-center justify-between gap-5">
          <a href="#top" className="flex items-center gap-3 no-underline">
            <AndaazLogoSvg className="h-11 w-11 shrink-0" />
            <span>
              <b className="block font-[family-name:var(--font-display)] text-[24px] leading-[1.1] font-normal text-[#1f3a5f]">
                Andaaz Se
              </b>
              <small className="block text-[13px] leading-[1.2] text-[#5a6f86]">
                From memories to recipes &middot; Cozy Winter Rasoi
              </small>
            </span>
          </a>

          <nav aria-label="Footer" className="flex flex-wrap items-center gap-6">
            <a
              href="#upload"
              className="text-[16px] font-medium text-[#1f3a5f] no-underline hover:text-[#d6322e]"
            >
              Upload studio
            </a>
            <a
              href="#how"
              className="text-[16px] font-medium text-[#1f3a5f] no-underline hover:text-[#d6322e]"
            >
              How it works
            </a>
            <a
              href="#sample"
              className="text-[16px] font-medium text-[#1f3a5f] no-underline hover:text-[#d6322e]"
            >
              Sample recipe
            </a>
            <a
              href="#why"
              className="text-[16px] font-medium text-[#1f3a5f] no-underline hover:text-[#d6322e]"
            >
              Why Andaaz Se
            </a>
          </nav>
        </div>

        <div className="mt-[22px] flex flex-wrap items-center justify-between gap-4 border-t border-[#bcd7ee] pt-5 text-[14px] text-[#5a6f86]">
          <span>
            Andaaz Se &middot; Multimodal recipe extraction from Hindi, English, and Hinglish
            home-cooking videos.
          </span>
          <BackendStatusPill />
        </div>
      </div>
    </footer>
  );
}
