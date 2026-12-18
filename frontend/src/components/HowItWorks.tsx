"use client";

export function HowItWorks() {
  return (
    <section id="how" className="mx-auto max-w-[1160px] px-6 pt-[84px]">
      <div className="mb-1.5 text-[14px] font-semibold tracking-[0.08em] text-[#d6322e] uppercase">
        How it works
      </div>
      <h2 className="font-[family-name:var(--font-display)] text-[clamp(30px,4.4vw,46px)] leading-[1.15] font-normal text-[#1f3a5f]">
        From spoken kitchen intuition to repeatable steps
      </h2>
      <p className="mt-3 max-w-[60ch] text-[18px] leading-[1.65] text-[#2d3f55]">
        Home cooks rarely pause to measure on camera. Andaaz Se combines what is said with what is
        happening on the stove.
      </p>

      <div className="mt-[34px] grid grid-cols-1 gap-[18px] sm:grid-cols-2 lg:grid-cols-4">
        <article className="rounded-[20px] border-2 border-[#bcd7ee] bg-white p-5">
          <div className="mb-3.5 flex items-center justify-between">
            <span className="grid h-[46px] w-[46px] place-items-center rounded-[14px] bg-[#fff4e6]">
              <svg
                width="24"
                height="24"
                viewBox="0 0 24 24"
                fill="none"
                stroke="#c4600a"
                strokeWidth="2"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2" />
              </svg>
            </span>
            <span className="font-[family-name:var(--font-mono)] text-[13px] text-[#5a6f86]">
              01
            </span>
          </div>
          <h3 className="mb-2 font-[family-name:var(--font-display)] text-[21px] leading-[1.25] font-normal text-[#1f3a5f]">
            Timestamped speech transcripts
          </h3>
          <p className="text-[16px] leading-[1.55] text-[#2d3f55]">
            Captures natural Hindi, English, and Hinglish narration with timestamps, keeping
            colloquial terms like tadka, bhuno, and andaaz se.
          </p>
        </article>

        <article className="rounded-[20px] border-2 border-[#bcd7ee] bg-white p-5">
          <div className="mb-3.5 flex items-center justify-between">
            <span className="grid h-[46px] w-[46px] place-items-center rounded-[14px] bg-[#fdeceb]">
              <svg
                width="24"
                height="24"
                viewBox="0 0 24 24"
                fill="none"
                stroke="#d6322e"
                strokeWidth="2"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <rect x="3" y="5" width="18" height="14" rx="3" />
                <path d="M8 5v14M16 5v14M3 12h18" />
              </svg>
            </span>
            <span className="font-[family-name:var(--font-mono)] text-[13px] text-[#5a6f86]">
              02
            </span>
          </div>
          <h3 className="mb-2 font-[family-name:var(--font-display)] text-[21px] leading-[1.25] font-normal text-[#1f3a5f]">
            Key cooking frame extraction
          </h3>
          <p className="text-[16px] leading-[1.55] text-[#2d3f55]">
            Finds meaningful visual changes in the pan: ghee shimmering, spices crackling, carrots
            turning glossy, and the halwa leaving the sides.
          </p>
        </article>

        <article className="rounded-[20px] border-2 border-[#bcd7ee] bg-white p-5">
          <div className="mb-3.5 flex items-center justify-between">
            <span className="grid h-[46px] w-[46px] place-items-center rounded-[14px] bg-[#eaf3ea]">
              <svg
                width="24"
                height="24"
                viewBox="0 0 24 24"
                fill="none"
                stroke="#5b8c5a"
                strokeWidth="2"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <path d="M4 7h10M4 17h10M18 7h2M18 17h2M14 7l4 10" />
              </svg>
            </span>
            <span className="font-[family-name:var(--font-mono)] text-[13px] text-[#5a6f86]">
              03
            </span>
          </div>
          <h3 className="mb-2 font-[family-name:var(--font-display)] text-[21px] leading-[1.25] font-normal text-[#1f3a5f]">
            Speech-to-visual alignment
          </h3>
          <p className="text-[16px] leading-[1.55] text-[#2d3f55]">
            Matches every spoken instruction with the exact moment on screen that it describes,
            using video and audio together.
          </p>
        </article>

        <article className="rounded-[20px] border-2 border-[#bcd7ee] bg-white p-5">
          <div className="mb-3.5 flex items-center justify-between">
            <span className="grid h-[46px] w-[46px] place-items-center rounded-[14px] bg-[#e6f1fa]">
              <svg
                width="24"
                height="24"
                viewBox="0 0 24 24"
                fill="none"
                stroke="#1f3a5f"
                strokeWidth="2"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <rect x="5" y="3" width="14" height="18" rx="3" />
                <path d="M9 8h6M9 12h6M9 16h3" />
              </svg>
            </span>
            <span className="font-[family-name:var(--font-mono)] text-[13px] text-[#5a6f86]">
              04
            </span>
          </div>
          <h3 className="mb-2 font-[family-name:var(--font-display)] text-[21px] leading-[1.25] font-normal text-[#1f3a5f]">
            Structured recipe &amp; checkpoints
          </h3>
          <p className="text-[16px] leading-[1.55] text-[#2d3f55]">
            Generates clear ingredient quantities, step-by-step instructions, and visual checkpoints
            so beginners know what done looks like.
          </p>
        </article>
      </div>
    </section>
  );
}
