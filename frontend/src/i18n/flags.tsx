import { type ReactNode, type SVGProps, useId } from "react";
import type { LanguageCode } from "@/i18n";

/** A flag beside each language: the country most of its speakers live in (Persian: Iran's Lion and Sun flag). Drawn
 * here, 3:2, so they look the same on every system (Windows has no flag emoji). */

const W = 30;
const H = 20;

function Frame({ children, label, ...props }: SVGProps<SVGSVGElement> & { label: string; children: ReactNode }) {
  const clip = `flag${useId().replace(/:/g, "")}`;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} data-no-translate {...props}>
      <title>{label}</title>
      <clipPath id={clip}>
        <rect width={W} height={H} rx={2.5} />
      </clipPath>
      <g clipPath={`url(#${clip})`}>{children}</g>
      <rect width={W} height={H} rx={2.5} fill="none" stroke="currentColor" strokeOpacity={0.15} />
    </svg>
  );
}

function Star({ x, y, r, rotate = 0, fill }: { x: number; y: number; r: number; rotate?: number; fill: string }) {
  const points = Array.from({ length: 10 }, (_, i) => {
    const angle = ((i * 36 - 90 + rotate) * Math.PI) / 180;
    const radius = i % 2 ? r * 0.4 : r;
    return `${(x + radius * Math.cos(angle)).toFixed(2)},${(y + radius * Math.sin(angle)).toFixed(2)}`;
  });
  return <polygon points={points.join(" ")} fill={fill} />;
}

const FLAGS: Record<LanguageCode, { label: string; draw: () => ReactNode }> = {
  en: {
    label: "United States",
    draw: () => (
      <>
        {Array.from({ length: 13 }, (_, i) => (
          <rect key={i} y={(i * H) / 13} width={W} height={H / 13 + 0.05} fill={i % 2 ? "#ffffff" : "#b22234"} />
        ))}
        <rect width={12} height={(7 * H) / 13} fill="#3c3b6e" />
        {Array.from({ length: 4 }, (_, row) =>
          Array.from({ length: 5 }, (_, col) => <circle key={`${row}-${col}`} cx={1.4 + col * 2.3 + (row % 2) * 1.1} cy={1.4 + row * 2.4} r={0.45} fill="#ffffff" />),
        )}
      </>
    ),
  },
  zh: {
    label: "China",
    draw: () => (
      <>
        <rect width={W} height={H} fill="#de2910" />
        <Star x={5} y={5} r={3} fill="#ffde00" />
        <Star x={10} y={2} r={1} rotate={23} fill="#ffde00" />
        <Star x={12} y={4} r={1} rotate={45} fill="#ffde00" />
        <Star x={12} y={7} r={1} rotate={70} fill="#ffde00" />
        <Star x={10} y={9} r={1} rotate={20} fill="#ffde00" />
      </>
    ),
  },
  hi: {
    label: "India",
    draw: () => (
      <>
        <rect width={W} height={H / 3} fill="#ff9933" />
        <rect y={H / 3} width={W} height={H / 3} fill="#ffffff" />
        <rect y={(2 * H) / 3} width={W} height={H / 3} fill="#138808" />
        <circle cx={W / 2} cy={H / 2} r={2.6} fill="none" stroke="#000080" strokeWidth={0.6} />
        {Array.from({ length: 12 }, (_, i) => {
          const a = (i * 30 * Math.PI) / 180;
          return <line key={i} x1={W / 2} y1={H / 2} x2={W / 2 + 2.6 * Math.cos(a)} y2={H / 2 + 2.6 * Math.sin(a)} stroke="#000080" strokeWidth={0.25} />;
        })}
      </>
    ),
  },
  es: {
    label: "Spain",
    draw: () => (
      <>
        <rect width={W} height={H} fill="#aa151b" />
        <rect y={H / 4} width={W} height={H / 2} fill="#f1bf00" />
        <rect x={7} y={7.2} width={3.2} height={5.6} rx={0.6} fill="#aa151b" opacity={0.85} />
      </>
    ),
  },
  ar: {
    label: "Saudi Arabia",
    draw: () => (
      <>
        <rect width={W} height={H} fill="#006c35" />
        <path d="M8 7.5c1.2-1 2.2.8 3.4-.2s2.2.8 3.4-.2 2.2.8 3.4-.2 2.2.8 3.4-.2" fill="none" stroke="#ffffff" strokeWidth={0.9} strokeLinecap="round" />
        <path d="M9 13.2h11.5l1.8-.9" fill="none" stroke="#ffffff" strokeWidth={0.8} strokeLinecap="round" />
      </>
    ),
  },
  fr: {
    label: "France",
    draw: () => (
      <>
        <rect width={W / 3} height={H} fill="#002395" />
        <rect x={W / 3} width={W / 3} height={H} fill="#ffffff" />
        <rect x={(2 * W) / 3} width={W / 3} height={H} fill="#ed2939" />
      </>
    ),
  },
  bn: {
    label: "Bangladesh",
    draw: () => (
      <>
        <rect width={W} height={H} fill="#006a4e" />
        <circle cx={13.5} cy={H / 2} r={6} fill="#f42a41" />
      </>
    ),
  },
  pt: {
    label: "Brazil",
    draw: () => (
      <>
        <rect width={W} height={H} fill="#009c3b" />
        <polygon points={`${W / 2},2 ${W - 2.5},${H / 2} ${W / 2},${H - 2} 2.5,${H / 2}`} fill="#ffdf00" />
        <circle cx={W / 2} cy={H / 2} r={4.4} fill="#002776" />
        <path d="M10.8 9.2c2.8-.6 5.8-.2 8.3 1.3" fill="none" stroke="#ffffff" strokeWidth={0.8} />
      </>
    ),
  },
  ru: {
    label: "Russia",
    draw: () => (
      <>
        <rect width={W} height={H / 3} fill="#ffffff" />
        <rect y={H / 3} width={W} height={H / 3} fill="#0039a6" />
        <rect y={(2 * H) / 3} width={W} height={H / 3} fill="#d52b1e" />
      </>
    ),
  },
  ur: {
    label: "Pakistan",
    draw: () => (
      <>
        <rect width={W} height={H} fill="#01411c" />
        <rect width={7.5} height={H} fill="#ffffff" />
        <circle cx={19.2} cy={10.4} r={5} fill="#ffffff" />
        <circle cx={20.6} cy={9.2} r={4.3} fill="#01411c" />
        <Star x={22.6} y={7.4} r={1.7} rotate={-35} fill="#ffffff" />
      </>
    ),
  },
  fa: {
    // Iran's Lion and Sun flag: green, white and red, a lion holding a sword before the rising sun, in gold
    label: "Iran (Lion and Sun)",
    draw: () => (
      <>
        <rect width={W} height={H / 3} fill="#239f40" />
        <rect y={H / 3} width={W} height={H / 3} fill="#ffffff" />
        <rect y={(2 * H) / 3} width={W} height={H / 3} fill="#da0000" />
        <g fill="#d9a400" stroke="#b07f00" strokeWidth={0.12}>
          {/* the sun, rising behind the lion's back */}
          {Array.from({ length: 12 }, (_, i) => {
            const a = ((i * 30 - 90) * Math.PI) / 180;
            return <line key={i} x1={16.4 + 1.3 * Math.cos(a)} y1={8.6 + 1.3 * Math.sin(a)} x2={16.4 + 2.15 * Math.cos(a)} y2={8.6 + 2.15 * Math.sin(a)} stroke="#d9a400" strokeWidth={0.32} strokeLinecap="round" />;
          })}
          <circle cx={16.4} cy={8.6} r={1.3} />
          {/* the lion, walking left: body, head and mane, legs, tail */}
          <path d="M11.6 10.4c.6-.5 1.6-.6 2.4-.4 1.4.3 3.1.2 4.4 0 .6-.1 1 .3 1 .8l-.1 1.2-.4 1.2h-.6l.2-1.2-.6.2-.4 1h-.6l.3-1.1c-1.2.2-2.4.2-3.5 0l-.5 1.1h-.6l.3-1.2-.5-.1-.6 1.3h-.6l.4-1.5c-.3-.4-.3-.9-.1-1.3z" />
          <circle cx={11.4} cy={9.9} r={1.05} />
          <path d="M19.3 10.3c.8-.3 1.3-1 1.2-1.8.4.4.5 1.2.1 1.8l-.5.5z" />
          {/* the sword, raised in the right forepaw */}
          <line x1={11.9} y1={11} x2={9.2} y2={7.4} stroke="#8a6a1a" strokeWidth={0.36} strokeLinecap="round" />
          <line x1={10.3} y1={9.3} x2={9.5} y2={9.9} stroke="#8a6a1a" strokeWidth={0.3} strokeLinecap="round" />
        </g>
      </>
    ),
  },
};

export function Flag({ code, className }: { code: LanguageCode; className?: string }) {
  const flag = FLAGS[code];
  return (
    <Frame label={flag.label} className={className}>
      {flag.draw()}
    </Frame>
  );
}
