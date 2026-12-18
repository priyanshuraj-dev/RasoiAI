"use client";

import { SantaStirringHalwaSvg } from "./winter/WinterIcons";

const PILLARS = [
  {
    number: "01",
    title: "Preserve unwritten family wisdom",
    body: "Grandmothers and home cooks rarely follow measuring spoons. They cook by colour, sizzle, and aroma. Andaaz Se captures those fleeting kitchen moments before they are forgotten.",
  },
  {
    number: "02",
    title: "Built for Hindi, English & Hinglish",
    body: "Real Indian kitchens blend languages mid-sentence. Our pipeline is designed around natural code-switching rather than forcing cooks into formal English scripts.",
  },
  {
    number: "03",
    title: "Confidence for first-time cooks",
    body: "Instead of vague instructions like “cook until done”, beginners get visual checkpoints showing exactly what the tadka, masala, or halwa should look like at each stage.",
  },
];

export function WhyAndaazSe() {
  return (
    <section id="why" className="mx-auto max-w-[1160px] px-6 pt-[84px]">
      <div className="grid grid-cols-1 items-start gap-11 lg:grid-cols-[1fr_1.25fr]">
        <div>
          <div className="mb-1.5 text-[14px] font-semibold tracking-[0.08em] text-[#d6322e] uppercase">
            Why Andaaz Se
          </div>
          <h2 className="font-[family-name:var(--font-display)] text-[clamp(30px,4.4vw,46px)] leading-[1.15] font-normal text-[#1f3a5f]">
            Because the best recipes live in memories, not measuring cups
          </h2>
          <p className="mt-3 max-w-[60ch] text-[18px] leading-[1.65] text-[#2d3f55]">
            &ldquo;Andaaz se&rdquo; means cooking by intuition and experience. Our goal is to honor
            that intuition while making every dish approachable for the next generation.
          </p>

          <SantaStirringHalwaSvg className="mt-[22px] w-full max-w-[340px]" />
        </div>

        <div>
          {PILLARS.map((pillar) => (
            <article
              key={pillar.number}
              className="mb-4 grid grid-cols-[44px_1fr] gap-x-3.5 gap-y-1.5 rounded-[20px] border-2 border-[#bcd7ee] bg-white px-6 py-[22px] last:mb-0"
            >
              <span className="mt-[3px] grid h-[26px] w-10 place-items-center rounded-lg bg-[#fff4e6] font-[family-name:var(--font-mono)] text-[13px] font-semibold text-[#a8570a]">
                {pillar.number}
              </span>
              <h3 className="font-[family-name:var(--font-display)] text-[22px] font-normal text-[#1f3a5f]">
                {pillar.title}
              </h3>
              <p className="col-start-2 text-[16.5px] leading-[1.65] text-[#2d3f55]">
                {pillar.body}
              </p>
            </article>
          ))}
        </div>
      </div>
    </section>
  );
}
