import type { SVGProps } from "react";

export function T3Wordmark(props: SVGProps<SVGSVGElement>) {
  return (
    <svg {...props} viewBox="0 0 28 24" xmlns="http://www.w3.org/2000/svg">
      <path
        d="M20 5a9 9 0 1 0 0 14M17 9a4.25 4.25 0 1 0 0 6"
        stroke="currentColor"
        strokeLinecap="round"
        strokeWidth={3}
        fill="none"
      />
      <circle cx={22} cy={12} r={2} fill="currentColor" />
    </svg>
  );
}
