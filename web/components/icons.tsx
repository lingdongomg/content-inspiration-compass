import type { ReactNode } from "react";

export type IconName =
  | "overview"
  | "accounts"
  | "trends"
  | "works"
  | "comments"
  | "inspirations"
  | "calendar"
  | "demand"
  | "report"
  | "me"
  | "jobs"
  | "settings"
  | "compass"
  | "spark"
  | "check";

const PATHS: Record<IconName, ReactNode> = {
  overview: (
    <>
      <path d="M3 10.5 12 3l9 7.5" />
      <path d="M5 9.5V21h14V9.5" />
      <path d="M9.5 21v-6h5v6" />
    </>
  ),
  accounts: (
    <>
      <circle cx="9" cy="8" r="3.2" />
      <path d="M3 20c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5" />
      <path d="M16 5.6a3 3 0 0 1 0 5.6" />
      <path d="M18 14.8c2 .8 3 2.6 3 4.7" />
    </>
  ),
  trends: (
    <>
      <path d="M4 20h16" />
      <path d="M7 20V11" />
      <path d="M12 20V5" />
      <path d="M17 20v-6" />
    </>
  ),
  works: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="2.5" />
      <path d="M7 5v14" />
      <path d="M17 5v14" />
      <path d="M3 10h4" />
      <path d="M3 15h4" />
      <path d="M17 10h4" />
      <path d="M17 15h4" />
    </>
  ),
  comments: (
    <>
      <path d="M21 14a2.5 2.5 0 0 1-2.5 2.5H8L4 20v-3.5A2.5 2.5 0 0 1 3.5 14V6.5A2.5 2.5 0 0 1 6 4h12.5A2.5 2.5 0 0 1 21 6.5z" />
      <path d="M8 9h8" />
      <path d="M8 12.5h5" />
    </>
  ),
  inspirations: (
    <>
      <path d="M9 18h6" />
      <path d="M10 21h4" />
      <path d="M12 3a6.5 6.5 0 0 0-3.8 11.8c.5.4.8 1 .8 1.7V17h6v-.5c0-.7.3-1.3.8-1.7A6.5 6.5 0 0 0 12 3z" />
    </>
  ),
  me: (
    <>
      <circle cx="12" cy="12" r="9" />
      <circle cx="12" cy="10" r="3" />
      <path d="M6.8 18.6c1.1-1.8 3-2.8 5.2-2.8s4.1 1 5.2 2.8" />
    </>
  ),
  jobs: (
    <>
      <path d="M9 6h11" />
      <path d="M9 12h11" />
      <path d="M9 18h11" />
      <path d="m4 6 1.2 1.2L7.5 4.8" />
      <path d="m4 12 1.2 1.2 2.3-2.4" />
      <path d="m4 18 1.2 1.2 2.3-2.4" />
    </>
  ),
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
    </>
  ),
  compass: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="m15.5 8.5-2 5-5 2 2-5z" />
    </>
  ),
  spark: (
    <>
      <path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z" />
    </>
  ),
  check: <path d="m5 12.5 4.2 4.2L19 7" />,
  calendar: (
    <>
      <rect x="3" y="5" width="18" height="16" rx="2.5" />
      <path d="M3 10h18" />
      <path d="M8 3v4" />
      <path d="M16 3v4" />
    </>
  ),
  demand: (
    <>
      <path d="M4 5.5h16" />
      <path d="M4 12h10" />
      <path d="M4 18.5h7" />
      <circle cx="18" cy="17" r="3" />
      <path d="M18 15.5v1.5l1 1" />
    </>
  ),
  report: (
    <>
      <path d="M6 3h9l4 4v14H6z" />
      <path d="M15 3v4h4" />
      <path d="M9 13h6" />
      <path d="M9 17h6" />
      <path d="M9 9h2" />
    </>
  ),
};

export function Icon({
  name,
  className = "h-4 w-4",
}: {
  name: IconName;
  className?: string;
}) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      {PATHS[name]}
    </svg>
  );
}
