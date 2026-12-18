"use client";

import { SantaCharacterSvg } from "./winter/WinterIcons";

export function HeroSection() {
  return (
    <section>
      <div className="mx-auto grid max-w-[1160px] grid-cols-1 items-center gap-12 px-6 pt-16 pb-6 lg:grid-cols-[1.05fr_0.95fr]">
        <div>
          <span className="inline-flex items-center gap-2 rounded-full border-2 border-[#bcd7ee] bg-white px-4 py-[3px] text-[15px] font-medium text-[#2d3f55]">
            <span className="h-2 w-2 rounded-full bg-[#f08a24]" aria-hidden="true" />
            Hindi &middot; English &middot; Hinglish Cooking Studio
          </span>

          <h1 className="mt-[22px] mb-[18px] font-[family-name:var(--font-display)] text-[clamp(40px,5.6vw,68px)] leading-[1.08] font-normal text-[#1f3a5f]">
            Turn casual kitchen stories into{" "}
            <em className="not-italic text-[#d6322e]">recipes anyone can cook.</em>
          </h1>

          <p className="mb-[26px] max-w-[60ch] text-[18px] leading-[1.65] text-[#2d3f55]">
            Most family recipes are never written down. They live in phone videos, spoken in
            Hinglish and measured andaaz se. Inside dadi&rsquo;s warm winter rasoi, Andaaz Se
            listens to the story, watches the kadhai, and turns everyday cooking clips into
            structured recipes with visual checkpoints.
          </p>

          <div className="flex flex-wrap gap-3">
            <a
              href="#upload"
              className="inline-flex items-center gap-2 rounded-full border-2 border-[#d6322e] bg-[#d6322e] px-7 py-[13px] text-[16px] font-semibold text-white no-underline transition-opacity hover:opacity-95"
            >
              Start recipe extraction
            </a>
            <a
              href="#sample"
              className="inline-flex items-center gap-2 rounded-full border-2 border-[#1f3a5f] bg-white px-7 py-[13px] text-[16px] font-semibold text-[#1f3a5f] no-underline transition-colors hover:bg-[#f4f9fd]"
            >
              Explore sample recipe
            </a>
          </div>

          <div className="mt-[34px] grid grid-cols-1 overflow-hidden rounded-[18px] border-[3px] border-[#1f3a5f] sm:grid-cols-3">
            <div className="px-[18px] py-3">
              <small className="block text-[14px] leading-[1.3] text-[#5a6f86]">Spoken cues</small>
              <b className="font-[family-name:var(--font-display)] text-[20px] font-normal text-[#1f3a5f]">
                3 languages
              </b>
            </div>
            <div className="border-t-2 border-[#bcd7ee] px-[18px] py-3 sm:border-t-0 sm:border-l-2">
              <small className="block text-[14px] leading-[1.3] text-[#5a6f86]">Visual clarity</small>
              <b className="font-[family-name:var(--font-display)] text-[20px] font-normal text-[#1f3a5f]">
                Stage checkpoints
              </b>
            </div>
            <div className="border-t-2 border-[#bcd7ee] px-[18px] py-3 sm:border-t-0 sm:border-l-2">
              <small className="block text-[14px] leading-[1.3] text-[#5a6f86]">Measurements</small>
              <b className="font-[family-name:var(--font-display)] text-[20px] font-normal text-[#1f3a5f]">
                Beginner-ready
              </b>
            </div>
          </div>
        </div>

        <div className="relative pt-[58px]">
          <SantaCharacterSvg className="absolute top-0 right-[34px] h-24 w-24" />
          <article className="relative z-1 rounded-[26px] border-[3px] border-[#1f3a5f] bg-white px-6 py-[22px]">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="mb-1.5 text-[14px] font-semibold tracking-[0.08em] text-[#d6322e] uppercase">
                  Memory to recipe
                </div>
                <h3 className="font-[family-name:var(--font-display)] text-[26px] leading-[1.2] font-normal text-[#1f3a5f]">
                  What a video becomes
                </h3>
              </div>
              <span className="shrink-0 rounded-full border-2 border-[#bcd7ee] bg-[#e6f1fa] px-3.5 py-0.5 text-[14px] font-semibold text-[#1f3a5f]">
                Multimodal preview
              </span>
            </div>

            <div className="mt-3.5 rounded-[14px] bg-[#e6f1fa] px-4 py-3 text-[16px]">
              <div className="flex justify-between gap-2.5 text-[14px] text-[#5a6f86]">
                <span>
                  <b className="font-[family-name:var(--font-mono)] text-[13px] font-semibold text-[#d6322e]">
                    02:14 &middot; Hinglish audio
                  </b>
                </span>
                <span>Spoken instruction</span>
              </div>
              <q className="mt-1 block italic text-[#1f3a5f]">
                Doodh tab daalna jab gajar chamakne lage, aur kadhai ke kinare lagne lage.
              </q>
            </div>

            <span className="mx-auto mt-3 block w-max rounded-full border-2 border-[#bcd7ee] bg-[#f4f9fd] px-4 py-[1px] text-[14px] text-[#1f3a5f]">
              Aligned with cooking frame &darr;
            </span>

            <div className="mt-3 rounded-[14px] border-l-[6px] border-[#d6322e] bg-[#fdeceb] px-4 py-3 text-[16px]">
              <div className="flex justify-between gap-2.5 text-[14px] text-[#5a6f86]">
                <b className="font-semibold text-[#d6322e]">Visual checkpoint &middot; Step 2</b>
                <span className="font-[family-name:var(--font-mono)] text-[13px]">
                  Before the milk
                </span>
              </div>
              <p className="mt-1 leading-[1.5] font-medium text-[#1f3a5f]">
                Carrots look glossy and deep red-orange, and just begin to catch at the edges of
                the kadhai.
              </p>
              <div className="mt-2.5 flex flex-wrap gap-2">
                <span className="rounded-full border-2 border-[#bcd7ee] bg-white px-3 text-[14px] text-[#2d3f55]">
                  Colour: deep red-orange
                </span>
                <span className="rounded-full border-2 border-[#bcd7ee] bg-white px-3 text-[14px] text-[#2d3f55]">
                  Heat: low-medium
                </span>
              </div>
            </div>
          </article>
        </div>
      </div>

      <div className="rasoi-shelf mt-16 w-full" aria-hidden="true" />
    </section>
  );
}
