import React from "react";

export function BrandMark({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 40 40"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <rect width="40" height="40" rx="12" fill="#2A1E17" />
      <path
        d="M10 21.5C10 26.8 14.4 30.5 20 30.5C25.6 30.5 30 26.8 30 21.5H10Z"
        fill="#D98A1E"
      />
      <path
        d="M14.5 17.2C14.5 14.8 16.3 13.7 16.3 11.4M20 17.2C20 14.2 22 12.8 22 10M25.5 17.2C25.5 14.8 27.1 13.7 27.1 11.6"
        stroke="#FAF6EE"
        strokeWidth="2"
        strokeLinecap="round"
      />
      <path
        d="M8.5 21.5H31.5"
        stroke="#FAF6EE"
        strokeWidth="2"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function UploadCloudIcon({ className = "h-6 w-6" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M12 16V7M12 7L8.5 10.5M12 7L15.5 10.5"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M20 16.5C21.3807 15.8051 22 14.4748 22 13C22 10.7909 20.2091 9 18 9C17.8138 9 17.6306 9.01273 17.4512 9.03737C16.6476 6.13514 13.991 4 10.8 4C6.98924 4 3.9 7.08924 3.9 10.9C3.9 11.1744 3.91602 11.445 3.9472 11.711C2.77533 12.4061 2 13.6691 2 15.1C2 17.2539 3.74609 19 5.9 19H18.5"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function WaveformIcon({ className = "h-5 w-5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M4 10V14M8 7V17M12 4V20M16 8V16M20 10V14"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function FramesIcon({ className = "h-5 w-5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <rect
        x="3"
        y="5"
        width="18"
        height="14"
        rx="2.5"
        stroke="currentColor"
        strokeWidth="1.75"
      />
      <path
        d="M7 5V19M17 5V19M3 9.5H7M3 14.5H7M17 9.5H21M17 14.5H21"
        stroke="currentColor"
        strokeWidth="1.5"
      />
    </svg>
  );
}

export function SparkAlignIcon({ className = "h-5 w-5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M4 7H14M4 12H20M4 17H11"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
      <circle cx="18" cy="7" r="2.2" fill="currentColor" />
      <circle cx="15.5" cy="17" r="2.2" stroke="currentColor" strokeWidth="1.6" />
    </svg>
  );
}

export function RecipeBookIcon({ className = "h-5 w-5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M5 4.5C5 3.67157 5.67157 3 6.5 3H18.5C19.3284 3 20 3.67157 20 4.5V19.5C20 20.3284 19.3284 21 18.5 21H6.5C5.67157 21 5 20.3284 5 19.5V4.5Z"
        stroke="currentColor"
        strokeWidth="1.75"
      />
      <path
        d="M9 7.5H16M9 11.5H16M9 15.5H13.5"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function CheckEyeIcon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M2.5 12C4.5 7.8 8 5.5 12 5.5C16 5.5 19.5 7.8 21.5 12C19.5 16.2 16 18.5 12 18.5C8 18.5 4.5 16.2 2.5 12Z"
        stroke="currentColor"
        strokeWidth="1.75"
      />
      <circle cx="12" cy="12" r="2.75" stroke="currentColor" strokeWidth="1.75" />
    </svg>
  );
}

export function FilmIcon({ className = "h-5 w-5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <rect
        x="2.75"
        y="4.5"
        width="18.5"
        height="15"
        rx="2.5"
        stroke="currentColor"
        strokeWidth="1.75"
      />
      <path
        d="M10 9.5L15 12L10 14.5V9.5Z"
        fill="currentColor"
      />
    </svg>
  );
}

export function RefreshIcon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M20 11A8 8 0 0 0 6.3 5.3L4 7.5M4 4V7.5H7.5M4 13A8 8 0 0 0 17.7 18.7L20 16.5M20 20V16.5H16.5"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function TrashIcon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M4.5 7H19.5M9.5 4H14.5M7 7L7.8 19.2C7.86 19.93 8.47 20.5 9.2 20.5H14.8C15.53 20.5 16.14 19.93 16.2 19.2L17 7"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function AlertCircleIcon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.75" />
      <path
        d="M12 8V12.5M12 16H12.01"
        stroke="currentColor"
        strokeWidth="1.9"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function CheckCircleIcon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.75" />
      <path
        d="M8.5 12.5L10.8 14.8L15.8 9.5"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
