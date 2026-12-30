/** Studio tints (Mastarr's): a studio's page, and the page of someone whose films mostly come from one studio
 * (`studio` on the person page, people.top_studio), take the studio's colors in the header band: A24 black, Studio
 * Ghibli's sky, Marvel red. Matched on TMDB's company name. Studios not listed keep the plain header. */

export interface StudioTint {
  /** The header band's CSS background. */
  background: string;
  /** "light": a bright tint, with dark text on it. */
  ink: "dark" | "light";
  /** How much of the backdrop image still shows through (0 hides it). */
  backdrop: number;
}

const dark = (background: string, backdrop = 0.14): StudioTint => ({ background, ink: "dark", backdrop });

// Clouds drifting across a summer sky, the way Studio Ghibli paints them.
const GHIBLI_SKY = [
  "radial-gradient(90px 34px at 14% 64%, rgb(255 255 255 / 92%), transparent 72%)",
  "radial-gradient(130px 46px at 23% 70%, rgb(255 255 255 / 88%), transparent 72%)",
  "radial-gradient(80px 30px at 31% 66%, rgb(255 255 255 / 80%), transparent 72%)",
  "radial-gradient(150px 50px at 72% 34%, rgb(255 255 255 / 75%), transparent 72%)",
  "radial-gradient(100px 36px at 82% 30%, rgb(255 255 255 / 85%), transparent 72%)",
  "radial-gradient(200px 60px at 60% 92%, rgb(255 255 255 / 55%), transparent 72%)",
  "linear-gradient(180deg, #5fb0ea 0%, #9fd2f6 55%, #e3f4ff 100%)",
].join(", ");

// A starfield: the opening crawl's sky.
const STARS = [
  "radial-gradient(1.5px 1.5px at 12% 22%, #fff, transparent)",
  "radial-gradient(1px 1px at 28% 68%, #fff, transparent)",
  "radial-gradient(1.5px 1.5px at 46% 34%, #fff, transparent)",
  "radial-gradient(1px 1px at 63% 78%, #fff, transparent)",
  "radial-gradient(1px 1px at 77% 18%, #fff, transparent)",
  "radial-gradient(1.5px 1.5px at 88% 56%, #fff, transparent)",
  "radial-gradient(1px 1px at 94% 86%, #fff, transparent)",
  "radial-gradient(1px 1px at 5% 84%, #fff, transparent)",
  "#03050b",
].join(", ");

const TINTS: [string[], StudioTint][] = [
  [["a24"], dark("#000000", 0.1)],
  [["studio ghibli"], { background: GHIBLI_SKY, ink: "light", backdrop: 0 }],
  [["pixar", "pixar animation studios"], dark("linear-gradient(135deg, #0d2c54 0%, #123d73 60%, #1d5fa8 100%)")],
  [["walt disney pictures", "walt disney animation studios", "disney", "walt disney productions"], dark("linear-gradient(135deg, #081a52 0%, #0f2f8f 60%, #2a4fd6 100%)")],
  [["marvel studios", "marvel entertainment", "marvel enterprises"], dark("linear-gradient(135deg, #4a0707 0%, #a3121a 60%, #d42a2a 100%)")],
  [["lucasfilm", "lucasfilm ltd."], dark(STARS, 0)],
  [["dreamworks animation", "dreamworks pictures"], dark("linear-gradient(180deg, #0a1f44 0%, #1b4f9c 100%)")],
  [["warner bros. pictures", "warner bros.", "warner bros. entertainment"], dark("linear-gradient(135deg, #041a40 0%, #0a3b8c 70%, #6b5a2a 130%)")],
  [["universal pictures", "universal studios"], dark("radial-gradient(120% 140% at 50% 120%, #2a5fa8 0%, #0d1b2a 60%)")],
  [["paramount", "paramount pictures"], dark("linear-gradient(180deg, #0b2a6b 0%, #04163a 100%)")],
  [["columbia pictures"], dark("linear-gradient(180deg, #1b3a63 0%, #0b1424 100%)")],
  [["20th century studios", "20th century fox", "twentieth century fox"], dark("linear-gradient(180deg, #1e3a8a 0%, #0b1530 100%)")],
  [["blumhouse productions"], dark("linear-gradient(180deg, #000000 30%, #3a0000 100%)")],
  [["neon"], dark("linear-gradient(135deg, #120018 0%, #4a0631 70%, #ff2e88 160%)")],
  [["focus features"], dark("#141414")],
  [["searchlight pictures", "fox searchlight pictures"], dark("radial-gradient(80% 120% at 20% 0%, #3a3a3a 0%, #0e0e0e 70%)")],
  [["laika"], dark("linear-gradient(135deg, #1a0f2e 0%, #3d2466 100%)")],
  [["aardman", "aardman animations"], dark("linear-gradient(135deg, #6b2306 0%, #b23c0b 100%)")],
  [["legendary pictures", "legendary entertainment"], dark("#111827")],
  [["lionsgate", "lions gate films"], dark("linear-gradient(135deg, #18181b 0%, #3f3f46 100%)")],
  [["toho", "toho co., ltd."], dark("linear-gradient(135deg, #1c0a0a 0%, #7f1d1d 100%)")],
  [["amblin entertainment"], dark("radial-gradient(40% 60% at 78% 30%, #f5f3e7 0%, #c9c6b5 14%, #0c2340 38%, #020617 100%)")],
  [["illumination", "illumination entertainment"], { background: "linear-gradient(135deg, #ffd60a 0%, #f5b700 100%)", ink: "light", backdrop: 0 }],
  [["annapurna pictures"], dark("linear-gradient(135deg, #451a03 0%, #9a4508 100%)")],
  [["metro-goldwyn-mayer", "mgm"], dark("linear-gradient(135deg, #2b1d00 0%, #7a5d0e 100%)")],
  [["new line cinema"], dark("#0f172a")],
  [["hbo", "hbo films", "home box office"], dark("#000000", 0.1)],
  [["netflix"], dark("linear-gradient(135deg, #000000 40%, #7a0510 160%)")],
  [["amazon studios", "amazon mgm studios"], dark("linear-gradient(135deg, #0f1111 0%, #232f3e 100%)")],
  [["apple studios", "apple tv+", "apple original films"], dark("#000000", 0.1)],
  [["bad robot"], dark("linear-gradient(135deg, #450a0a 0%, #b91c1c 100%)")],
];

const BY_NAME = new Map(TINTS.flatMap(([names, tint]) => names.map((n) => [n, tint] as const)));

export function studioTint(name: string | null | undefined): StudioTint | null {
  if (!name) return null;
  return BY_NAME.get(name.trim().toLowerCase()) ?? null;
}
