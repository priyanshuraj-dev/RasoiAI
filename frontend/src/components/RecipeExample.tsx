"use client";

import { useState } from "react";

const SAMPLE_INGREDIENTS = [
  {
    name: "Red winter carrots (desi gajar)",
    measured: "750 g, finely grated",
    quote: "“Ek kilo se thoda kam, lal wali gajar”",
  },
  {
    name: "Full-cream milk",
    measured: "500 ml (2 cups)",
    quote: "“Do gilaas malai wala doodh”",
  },
  {
    name: "Desi ghee",
    measured: "3 tbsp",
    quote: "“Do-teen chammach bhar ke ghee”",
  },
  {
    name: "Sugar",
    measured: "90 g (approx. ½ cup)",
    quote: "“Meetha andaaz se, gajar meethi ho toh kam”",
  },
  {
    name: "Green cardamom (elaichi)",
    measured: "4 pods, freshly crushed",
    quote: "“Chaar elaichi koot ke”",
  },
  {
    name: "Cashews & almonds",
    measured: "¼ cup, roughly chopped",
    quote: "“Mutthi bhar dry fruits”",
  },
];

const SAMPLE_STEPS = [
  {
    stepNumber: 1,
    timestamp: "00:48",
    title: "Roast the grated carrots in warm ghee",
    instruction:
      "Warm 2 tablespoons of ghee in a heavy-bottomed kadhai over medium heat. Add the grated carrots and sauté for 12 to 15 minutes until the water cooks off and they turn bright, glossy orange.",
    spokenQuote:
      "Pehle kadhai mein ghee garam karo, phir gajar daal ke bhuno jab tak rang khil jaye.",
    checkpoint:
      "Carrots shrink by about 20%, look glossy, and release gentle steam. This is how they should look before the milk goes in.",
    sensoryCue: "Sensory cue: a sweet, earthy aroma replaces the raw carrot smell.",
  },
  {
    stepNumber: 2,
    timestamp: "02:14",
    title: "Simmer slowly in full-cream milk",
    instruction:
      "Pour in the milk only once the carrots look glossy. Cook on low heat for 20 minutes, stirring every few minutes.",
    spokenQuote:
      "Doodh tab daalna jab gajar chamakne lage, phir dheemi aanch pe hilati raho.",
    checkpoint:
      "The milk is absorbed, with no liquid pooling at the base of the kadhai.",
    sensoryCue: "Sensory cue: the smell turns creamy and mellow.",
  },
  {
    stepNumber: 3,
    timestamp: "04:19",
    title: "Fold in sugar and let the mixture deepen",
    instruction:
      "Stir in the sugar. The mixture loosens as it melts, so keep cooking for 8 to 10 minutes until it thickens again.",
    spokenQuote: "Ab cheeni daalo, thoda paani chhodegi, phir bhunte raho.",
    checkpoint: "The halwa darkens to a rich red-orange and turns thick and sticky.",
    sensoryCue: "Sensory cue: a warm, caramel-like sweetness.",
  },
  {
    stepNumber: 4,
    timestamp: "05:38",
    title: "Finish with ghee-roasted nuts & crushed elaichi",
    instruction:
      "Add the crushed cardamom and the nuts roasted in a little ghee. Stir for 2 minutes, then switch off the heat.",
    spokenQuote: "Halwa kinare chhodne lage toh elaichi aur meva daal do.",
    checkpoint:
      "The halwa pulls away from the sides of the kadhai and shines with ghee.",
    sensoryCue: "Sensory cue: cardamom rises above the steam.",
  },
];

export function RecipeExample() {
  const [activeStep, setActiveStep] = useState<number>(1);

  return (
    <section id="sample" className="mx-auto max-w-[1160px] px-6 pt-[84px]">
      <div className="flex flex-wrap items-end justify-between gap-5">
        <div>
          <div className="mb-1.5 text-[14px] font-semibold tracking-[0.08em] text-[#d6322e] uppercase">
            Example output
          </div>
          <h2 className="font-[family-name:var(--font-display)] text-[clamp(30px,4.4vw,46px)] leading-[1.15] font-normal text-[#1f3a5f]">
            A structured recipe, straight from a family video
          </h2>
          <p className="mt-3 max-w-[60ch] text-[18px] leading-[1.65] text-[#2d3f55]">
            Select any cooking step below to see how spoken Hinglish cues pair with visual
            checkpoints.
          </p>
        </div>
        <span className="rounded-full border-2 border-[#bcd7ee] bg-[#e6f1fa] px-3.5 py-0.5 text-[14px] font-semibold text-[#1f3a5f]">
          Extracted from a 6m 42s Hinglish kitchen video
        </span>
      </div>

      <article className="mt-[34px] overflow-hidden rounded-[28px] border-[3px] border-[#1f3a5f] bg-white">
        <div className="rasoi-shelf-thin w-full" aria-hidden="true" />

        <div className="flex flex-wrap justify-between gap-5 px-7 py-6">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full bg-[#e6f1fa] px-3.5 text-[14px] font-medium text-[#2d3f55]">
                Hindi
              </span>
              <span className="rounded-full bg-[#e6f1fa] px-3.5 text-[14px] font-medium text-[#2d3f55]">
                Hinglish
              </span>
              <span className="rounded-full bg-[#e6f1fa] px-3.5 font-[family-name:var(--font-mono)] text-[13px] font-medium text-[#2d3f55]">
                Video 06:42
              </span>
            </div>
            <h3 className="my-1.5 font-[family-name:var(--font-display)] text-[clamp(28px,4vw,38px)] leading-[1.2] font-normal text-[#1f3a5f]">
              Dadi&rsquo;s Winter Gajar Ka Halwa
            </h3>
            <p className="max-w-[60ch] text-[17px] leading-[1.65] text-[#2d3f55]">
              Slow-simmered red winter carrots cooked in full-fat milk and ghee, finished with
              cardamom and roasted cashews. Translated from spoken family intuition into exact steps.
            </p>
          </div>

          <div className="flex gap-[26px] self-start rounded-[16px] border-2 border-[#bcd7ee] bg-[#f4f9fd] px-[22px] py-2.5 max-sm:gap-4">
            <div>
              <small className="block text-[12px] tracking-[0.06em] text-[#5a6f86] uppercase">
                Prep
              </small>
              <b className="text-[16px] font-semibold text-[#1f3a5f]">15 mins</b>
            </div>
            <div>
              <small className="block text-[12px] tracking-[0.06em] text-[#5a6f86] uppercase">
                Cook
              </small>
              <b className="text-[16px] font-semibold text-[#1f3a5f]">35 mins</b>
            </div>
            <div>
              <small className="block text-[12px] tracking-[0.06em] text-[#5a6f86] uppercase">
                Yield
              </small>
              <b className="text-[16px] font-semibold text-[#1f3a5f]">4 bowls</b>
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 border-t-2 border-[#bcd7ee] lg:grid-cols-[1fr_1.45fr]">
          <div className="border-b-2 border-[#bcd7ee] bg-[#f4f9fd] px-7 py-[26px] lg:border-r-2 lg:border-b-0">
            <h4 className="font-[family-name:var(--font-display)] text-[23px] font-normal text-[#1f3a5f]">
              Ingredients &amp; Andaaz Translation
            </h4>
            <p className="mt-0.5 mb-2 text-[14px] text-[#5a6f86]">
              Approximate beginner quantities alongside dadi&rsquo;s spoken words
            </p>
            <ul className="m-0 list-none p-0">
              {SAMPLE_INGREDIENTS.map((item) => (
                <li
                  key={item.name}
                  className="border-b border-[#bcd7ee] py-2.5 last:border-b-0"
                >
                  <div className="flex justify-between gap-3 font-medium text-[#1f3a5f]">
                    <span>{item.name}</span>
                    <span className="text-right font-semibold text-[#d6322e]">
                      {item.measured}
                    </span>
                  </div>
                  <em className="text-[14px] text-[#5a6f86]">{item.quote}</em>
                </li>
              ))}
            </ul>
          </div>

          <div className="px-7 py-[26px]">
            <h4 className="font-[family-name:var(--font-display)] text-[23px] font-normal text-[#1f3a5f]">
              Step-by-step Instructions &amp; Visual Checkpoints
            </h4>

            <div>
              {SAMPLE_STEPS.map((step) => {
                const isOpen = activeStep === step.stepNumber;
                return (
                  <div
                    key={step.stepNumber}
                    className={`mt-3 rounded-[16px] border-2 bg-white transition-colors ${
                      isOpen ? "border-[#d6322e]" : "border-[#bcd7ee]"
                    }`}
                  >
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      onClick={() => setActiveStep(isOpen ? 0 : step.stepNumber)}
                      className="flex w-full cursor-pointer items-center gap-3 px-[18px] py-3.5 text-left"
                    >
                      <b
                        className={`grid h-[30px] w-[30px] flex-none place-items-center rounded-full text-[15px] ${
                          isOpen ? "bg-[#d6322e] text-white" : "bg-[#e6f1fa] text-[#1f3a5f]"
                        }`}
                      >
                        {step.stepNumber}
                      </b>
                      <h5 className="flex-1 font-[family-name:var(--font-display)] text-[19px] leading-[1.3] font-normal text-[#1f3a5f]">
                        {step.title}
                      </h5>
                      <span className="font-[family-name:var(--font-mono)] text-[13px] text-[#5a6f86]">
                        {step.timestamp}
                      </span>
                    </button>

                    {isOpen && (
                      <div className="px-[18px] pb-[18px]">
                        <p className="text-[17px] leading-[1.65] text-[#2d3f55]">
                          {step.instruction}
                        </p>

                        <div className="mt-3.5 rounded-[14px] bg-[#e6f1fa] px-4 py-3 text-[16px]">
                          <div className="flex justify-between gap-2.5 text-[14px] text-[#5a6f86]">
                            <span>Spoken in video (Hinglish)</span>
                            <code className="font-[family-name:var(--font-mono)] text-[13px]">
                              @{step.timestamp}
                            </code>
                          </div>
                          <q className="mt-1 block italic text-[#1f3a5f]">{step.spokenQuote}</q>
                        </div>

                        <div className="mt-3.5 rounded-[14px] border-l-[6px] border-[#d6322e] bg-[#fdeceb] px-4 py-3 text-[16px]">
                          <div className="flex justify-between gap-2.5 text-[14px]">
                            <b className="font-semibold text-[#d6322e]">Visual checkpoint</b>
                          </div>
                          <p className="mt-1 text-[#2d3f55]">{step.checkpoint}</p>
                          <small className="mt-1 block text-[14px] text-[#5a6f86]">
                            {step.sensoryCue}
                          </small>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </article>
    </section>
  );
}
