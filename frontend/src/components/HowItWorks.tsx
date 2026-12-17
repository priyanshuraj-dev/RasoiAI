import {
  FramesIcon,
  RecipeBookIcon,
  SparkAlignIcon,
  WaveformIcon,
} from "./Icons";

const PIPELINE_STEPS = [
  {
    number: "01",
    title: "Timestamped speech transcripts",
    description:
      "Captures natural Hindi, English, and Hinglish narration with timestamps — preserving colloquial terms like tadka, bhuno, and andaaz se.",
    icon: WaveformIcon,
    accentClass: "bg-turmeric/15 text-turmeric",
  },
  {
    number: "02",
    title: "Key cooking frame extraction",
    description:
      "Identifies meaningful visual transitions in the pan — oil shimmering, spices crackling, batter consistency, and caramelization.",
    icon: FramesIcon,
    accentClass: "bg-carrot/15 text-carrot",
  },
  {
    number: "03",
    title: "Speech-to-visual alignment",
    description:
      "Matches every spoken instruction with the exact visual moment it describes, using multimodal understanding instead of audio alone.",
    icon: SparkAlignIcon,
    accentClass: "bg-curry/15 text-curry",
  },
  {
    number: "04",
    title: "Structured recipe & checkpoints",
    description:
      "Generates clear ingredient proportions, step-by-step instructions, and visual checkpoints so beginners know exactly what done looks like.",
    icon: RecipeBookIcon,
    accentClass: "bg-terracotta/15 text-terracotta",
  },
];

export function HowItWorks() {
  return (
    <section
      id="how-it-works"
      className="border-y border-linen/80 bg-cream/55 py-16 lg:py-20"
    >
      <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
        <div className="max-w-2xl">
          <p className="text-xs font-semibold uppercase tracking-widest text-carrot">
            How It Works
          </p>
          <h2 className="mt-2 font-[family-name:var(--font-display)] text-3xl font-semibold tracking-tight text-tamarind sm:text-4xl">
            From spoken kitchen intuition to repeatable steps
          </h2>
          <p className="mt-3 text-base text-cinnamon">
            Home cooks rarely pause to measure on camera. Andaaz Se combines what is said with
            what is happening on the stove.
          </p>
        </div>

        <div className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
          {PIPELINE_STEPS.map((step) => {
            const Icon = step.icon;
            return (
              <article
                key={step.number}
                className="flex flex-col rounded-2xl border border-linen bg-parchment p-6 transition-transform duration-200 hover:-translate-y-0.5"
              >
                <div className="flex items-center justify-between">
                  <div
                    className={`flex h-11 w-11 items-center justify-center rounded-xl ${step.accentClass}`}
                  >
                    <Icon className="h-5 w-5" />
                  </div>
                  <span className="font-[family-name:var(--font-mono)] text-xs font-medium text-cinnamon">
                    {step.number}
                  </span>
                </div>

                <h3 className="mt-5 font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                  {step.title}
                </h3>
                <p className="mt-2.5 text-sm leading-relaxed text-cinnamon">
                  {step.description}
                </p>
              </article>
            );
          })}
        </div>
      </div>
    </section>
  );
}
