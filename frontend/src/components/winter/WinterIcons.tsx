import React from "react";

interface IconProps {
  className?: string;
}

export function AndaazLogoSvg({ className = "h-11 w-11" }: IconProps) {
  return (
    <svg viewBox="0 0 44 44" className={className} aria-hidden="true">
      <rect width="44" height="44" rx="12" fill="#1f3a5f" />
      <path d="M10 25h24c0 8-5 12-12 12s-12-4-12-12z" fill="#f08a24" />
      <path d="M13 20c1-10 8-11 13-9l-2 9z" fill="#d6322e" />
      <circle cx="27" cy="11" r="3" fill="#fff" />
      <rect x="11" y="19" width="17" height="4" rx="2" fill="#fff" />
    </svg>
  );
}

export function SantaCharacterSvg({ className = "h-24 w-24" }: IconProps) {
  return (
    <svg viewBox="0 0 92 92" className={className} aria-hidden="true">
      <g stroke="#1f3a5f" strokeWidth="3">
        <circle cx="46" cy="52" r="26" fill="#f6d2b8" />
        <path d="M20 58c0 28 52 28 52 0-10 8-42 8-52 0z" fill="#fff" />
        <path
          d="M22 50C22 18 40 8 58 12c8 2 12 12 12 20 0 6 0 12 2 18-16-8-34-8-50 0z"
          fill="#d6322e"
        />
        <rect x="18" y="42" width="56" height="12" rx="6" fill="#fff" />
        <circle cx="72" cy="14" r="8" fill="#fff" />
      </g>
      <circle cx="37" cy="60" r="2.8" fill="#1f3a5f" />
      <circle cx="55" cy="60" r="2.8" fill="#1f3a5f" />
    </svg>
  );
}

export function SantaStirringHalwaSvg({ className = "w-full max-w-[340px]" }: IconProps) {
  return (
    <svg
      viewBox="0 0 300 190"
      role="img"
      aria-label="Santa stirring a kadhai of halwa"
      className={className}
    >
      <rect y="158" width="300" height="32" rx="6" fill="#1f3a5f" />
      <g transform="translate(28, 36) scale(1.3043)">
        <g stroke="#1f3a5f" strokeWidth="3">
          <circle cx="46" cy="52" r="26" fill="#f6d2b8" />
          <path d="M20 58c0 28 52 28 52 0-10 8-42 8-52 0z" fill="#fff" />
          <path
            d="M22 50C22 18 40 8 58 12c8 2 12 12 12 20 0 6 0 12 2 18-16-8-34-8-50 0z"
            fill="#d6322e"
          />
          <rect x="18" y="42" width="56" height="12" rx="6" fill="#fff" />
          <circle cx="72" cy="14" r="8" fill="#fff" />
        </g>
        <circle cx="37" cy="60" r="2.8" fill="#1f3a5f" />
        <circle cx="55" cy="60" r="2.8" fill="#1f3a5f" />
      </g>
      <path d="M130 126l64-10" stroke="#1f3a5f" strokeWidth="5" strokeLinecap="round" />
      <path
        d="M160 118c0 22 20 34 54 34s54-12 54-34z"
        fill="#aab6c3"
        stroke="#1f3a5f"
        strokeWidth="4"
      />
      <ellipse cx="214" cy="118" rx="54" ry="9" fill="#f08a24" stroke="#1f3a5f" strokeWidth="3" />
      <g
        className="kadhai-steam"
        fill="none"
        stroke="#9fb6cc"
        strokeWidth="4"
        strokeLinecap="round"
      >
        <path d="M190 100c-6-8 6-12 0-22" />
        <path d="M214 98c-6-8 6-12 0-22" />
        <path d="M238 100c-6-8 6-12 0-22" />
      </g>
    </svg>
  );
}
