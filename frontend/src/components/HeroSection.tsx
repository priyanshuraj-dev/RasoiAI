export function HeroSection() {
  return (
    <section className="relative overflow-hidden border-b border-linen/70">
      <div className="mx-auto grid max-w-6xl gap-10 px-4 py-16 sm:px-6 sm:py-20 lg:grid-cols-12 lg:items-center lg:gap-12 lg:px-8 lg:py-24">
        <div className="animate-rise lg:col-span-7">
          <div className="inline-flex items-center gap-2 rounded-full border border-turmeric/35 bg-cream px-3.5 py-1.5 text-xs font-medium text-cinnamon">
            <span className="h-2 w-2 rounded-full bg-turmeric" aria-hidden="true" />
            Hindi &middot; English &middot; Hinglish Cooking Videos
          </div>

          <h1 className="mt-6 font-[family-name:var(--font-display)] text-4xl leading-[1.12] font-semibold tracking-tight text-tamarind sm:text-5xl lg:text-[3.4rem]">
            Turn casual kitchen stories into{" "}
            <span className="italic text-carrot">recipes anyone can cook.</span>
          </h1>

          <p className="mt-5 max-w-2xl text-base leading-relaxed text-cinnamon sm:text-lg">
            Most family recipes are never written down &mdash; they live in phone videos,
            spoken in Hinglish, measured <span className="italic text-tamarind">andaaz se</span>.
            Andaaz Se listens to the story, watches the kadhai, and transforms everyday
            cooking videos into structured recipes with clear visual checkpoints.
          </p>

          <div className="mt-8 flex flex-wrap items-center gap-4">
            <a
              href="#upload"
              className="inline-flex items-center justify-center rounded-full bg-carrot px-6 py-3 text-sm font-semibold text-parchment shadow-sm transition-all duration-200 hover:-translate-y-0.5 hover:bg-terracotta"
            >
              Preview video upload
            </a>
            <a
              href="#example-recipe"
              className="inline-flex items-center justify-center rounded-full border border-linen bg-cream/70 px-6 py-3 text-sm font-semibold text-tamarind transition-colors hover:border-turmeric/50 hover:bg-cream"
            >
              Explore sample recipe
            </a>
          </div>

          <dl className="mt-10 grid max-w-xl grid-cols-3 gap-4 border-t border-linen pt-6">
            <div>
              <dt className="text-xs text-cinnamon">Spoken cues</dt>
              <dd className="mt-1 font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                3 languages
              </dd>
            </div>
            <div>
              <dt className="text-xs text-cinnamon">Visual clarity</dt>
              <dd className="mt-1 font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                Stage checkpoints
              </dd>
            </div>
            <div>
              <dt className="text-xs text-cinnamon">Measurements</dt>
              <dd className="mt-1 font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                Beginner-ready
              </dd>
            </div>
          </dl>
        </div>

        <div className="animate-rise-delay-1 lg:col-span-5">
          <div className="rounded-3xl border border-linen bg-cream/85 p-6 shadow-sm">
            <div className="flex items-center justify-between border-b border-linen pb-4">
              <div>
                <p className="text-xs font-medium uppercase tracking-wider text-carrot">
                  Memory to Recipe
                </p>
                <p className="mt-0.5 font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                  What a video becomes
                </p>
              </div>
              <span className="rounded-full bg-curry/15 px-3 py-1 text-xs font-medium text-curry">
                Multimodal preview
              </span>
            </div>

            <div className="mt-5 space-y-4">
              <div className="rounded-2xl border border-linen bg-parchment p-4">
                <div className="flex items-center justify-between text-xs text-cinnamon">
                  <span className="font-[family-name:var(--font-mono)] font-medium text-carrot">
                    02:14 &middot; Hinglish Audio
                  </span>
                  <span>Spoken instruction</span>
                </div>
                <p className="mt-2 text-sm italic leading-relaxed text-tamarind">
                  &ldquo;Jab tak masale se tel alag na ho jaye, tab tak dheemi aanch pe bhunte rehna.&rdquo;
                </p>
              </div>

              <div className="flex items-center justify-center text-xs font-medium text-cinnamon">
                <span className="rounded-full border border-linen bg-parchment px-3 py-1">
                  Aligned with cooking frame &darr;
                </span>
              </div>

              <div className="rounded-2xl border border-turmeric/35 bg-parchment p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wide text-turmeric">
                    Visual Checkpoint &middot; Step 3
                  </span>
                  <span className="font-[family-name:var(--font-mono)] text-xs text-cinnamon">
                    8–10 mins
                  </span>
                </div>
                <p className="mt-2 text-sm font-medium text-tamarind">
                  Sauté the onion-tomato base on low heat until glossy oil beads separate along the pan edges.
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <span className="rounded-full bg-cream px-2.5 py-1 text-xs text-cinnamon">
                    Color: Deep terracotta
                  </span>
                  <span className="rounded-full bg-cream px-2.5 py-1 text-xs text-cinnamon">
                    Heat: Low-medium
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
