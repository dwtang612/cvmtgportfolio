import { cn } from "@/lib/utils";

export function Logo({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 64 64"
      xmlns="http://www.w3.org/2000/svg"
      className={cn("shrink-0", className)}
      aria-hidden
    >
      <circle
        cx={28}
        cy={32}
        r={28}
        fill="none"
        stroke="#c9a86a"
        strokeWidth={0.6}
        strokeOpacity={0.5}
        strokeDasharray="0.6 2.4"
      />
      <circle cx={28} cy={32} r={24} fill="#c9a86a" />
      <circle cx={40} cy={32} r={22} fill="#0e1430" />
      <circle
        cx={28}
        cy={32}
        r={24}
        fill="none"
        stroke="#3a2c1a"
        strokeWidth={1.5}
      />
      <circle
        cx={40}
        cy={32}
        r={22}
        fill="none"
        stroke="#4ea3b8"
        strokeWidth={1.2}
        strokeOpacity={0.7}
      />
      <circle
        cx={40}
        cy={32}
        r={17}
        fill="none"
        stroke="#4ea3b8"
        strokeWidth={0.4}
        strokeOpacity={0.4}
      />
      <g
        stroke="#c9a86a"
        strokeWidth={0.7}
        strokeLinecap="round"
        strokeOpacity={0.7}
        fill="none"
      >
        <path d="M56 10 V14 M54 12 H58" />
        <path d="M10 54 V57 M8.5 55.5 H11.5" />
        <path d="M4 18 V20 M3 19 H5" />
      </g>
    </svg>
  );
}
