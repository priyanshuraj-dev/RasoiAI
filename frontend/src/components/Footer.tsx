import { BackendStatusPill } from "./BackendStatusPill";
import { BrandMark } from "./Icons";

export function Footer() {
  return (
    <footer className="border-t border-linen bg-parchment py-12">
      <div className="mx-auto flex max-w-6xl flex-col gap-8 px-4 sm:px-6 lg:px-8">
        <div className="flex flex-col justify-between gap-6 sm:flex-row sm:items-center">
          <div className="flex items-center gap-3">
            <BrandMark className="h-8 w-8" />
            <div>
              <p className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                Andaaz Se
              </p>
              <p className="text-xs text-cinnamon">From memories to recipes.</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-6 text-sm text-cinnamon">
            <a href="#upload" className="transition-colors hover:text-carrot">
              Upload preview
            </a>
            <a href="#how-it-works" className="transition-colors hover:text-carrot">
              How it works
            </a>
            <a href="#example-recipe" className="transition-colors hover:text-carrot">
              Sample recipe
            </a>
            <a href="#why-andaaz-se" className="transition-colors hover:text-carrot">
              Why Andaaz Se
            </a>
          </div>
        </div>

        <div className="flex flex-col items-start justify-between gap-4 border-t border-linen/80 pt-6 sm:flex-row sm:items-center">
          <p className="text-xs text-cinnamon">
            Milestone 1 Foundation &middot; Multimodal recipe extraction &amp; AWS pipeline planned.
          </p>
          <BackendStatusPill />
        </div>
      </div>
    </footer>
  );
}
