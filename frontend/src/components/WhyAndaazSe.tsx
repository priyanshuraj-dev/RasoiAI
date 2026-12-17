const PILLARS = [
  {
    title: "Preserve unwritten family wisdom",
    body: "Grandmothers and home cooks rarely follow measuring spoons. They cook by color, sizzle, and aroma — Andaaz Se captures those fleeting kitchen moments before they are forgotten.",
  },
  {
    title: "Built for Hindi, English & Hinglish",
    body: "Real Indian kitchens blend languages mid-sentence. Our pipeline is designed around natural code-switching rather than forcing cooks into formal English scripts.",
  },
  {
    title: "Confidence for first-time cooks",
    body: "Instead of vague instructions like 'cook until done', beginners get visual checkpoints showing exactly what the tadka, masala, or dough should look like at each stage.",
  },
];

export function WhyAndaazSe() {
  return (
    <section
      id="why-andaaz-se"
      className="border-t border-linen/80 bg-cream/45 py-16 lg:py-20"
    >
      <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
        <div className="grid gap-10 lg:grid-cols-12 lg:items-start">
          <div className="lg:col-span-5">
            <p className="text-xs font-semibold uppercase tracking-widest text-carrot">
              Why Andaaz Se
            </p>
            <h2 className="mt-2 font-[family-name:var(--font-display)] text-3xl font-semibold tracking-tight text-tamarind sm:text-4xl">
              Because the best recipes live in memories, not measuring cups
            </h2>
            <p className="mt-4 text-base leading-relaxed text-cinnamon">
              &ldquo;Andaaz se&rdquo; means cooking by intuition and experience. Our goal is to
              honor that intuition while making every dish approachable for the next generation.
            </p>
          </div>

          <div className="grid gap-5 lg:col-span-7">
            {PILLARS.map((pillar, index) => (
              <div
                key={pillar.title}
                className="rounded-2xl border border-linen bg-parchment p-6"
              >
                <div className="flex items-start gap-4">
                  <span className="font-[family-name:var(--font-mono)] text-xs font-semibold text-turmeric">
                    0{index + 1}
                  </span>
                  <div>
                    <h3 className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                      {pillar.title}
                    </h3>
                    <p className="mt-2 text-sm leading-relaxed text-cinnamon">
                      {pillar.body}
                    </p>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
