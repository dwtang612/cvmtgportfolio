/**
 * Hand-curated accent colors per major MTG set.
 *
 * These colors evoke each set's signature flavor (Innistrad's blood reds,
 * Theros' bronze, Neon Dynasty's neon magenta, etc.). Sets not listed here
 * fall back to a tarnished-gold default at the call site.
 *
 * All values are hex so they can be applied inline via React style props.
 * Lookup is case-insensitive.
 */
const SET_ACCENT_MAP: Record<string, string> = {
  // Innistrad cycle - blood crimson and autumn
  isd: "#b53216",
  dka: "#b53216",
  avr: "#b53216",
  soi: "#b53216",
  emn: "#b53216",
  mid: "#c2532a",
  vow: "#9c1f3d",

  // Theros - bronze marble
  ths: "#c9a86a",
  bng: "#c9a86a",
  jou: "#c9a86a",
  thb: "#7fb8c4",

  // Ixalan - tropical green and gold
  xln: "#3d8a4f",
  rix: "#d4a830",
  lci: "#3d8a4f",

  // Dominaria - parchment classic
  dom: "#d4b97e",
  dmu: "#d4b97e",

  // Kaladesh - copper
  kld: "#cc7a2e",
  aer: "#cc7a2e",

  // Amonkhet - desert gold
  akh: "#d4b97e",
  hou: "#9c4a1f",

  // Kamigawa: Neon Dynasty - neon magenta
  neo: "#d33fb4",

  // Eldraine - storybook blue
  eld: "#3a5fb8",
  woe: "#5b87cf",

  // Strixhaven - mixed school purple
  stx: "#b86fc4",

  // Kaldheim - frost blue
  khm: "#7a9cc9",

  // Modern Horizons cycle
  mh1: "#7fb8c4",
  mh2: "#7fb8c4",
  mh3: "#9c79c4",

  // Lord of the Rings - middle-earth mossy
  ltr: "#5e8a3d",

  // Bloomburrow - cottagecore pastel green
  blb: "#9cb87a",

  // Duskmourn - 80s horror neon
  dsk: "#d33fb4",

  // Outlaws of Thunder Junction - dust red
  otj: "#9c4a1f",

  // Khans of Tarkir cycle
  ktk: "#b08a3d",
  frf: "#b08a3d",
  dtk: "#b08a3d",

  // Ravnica
  rtr: "#b08a3d",
  gtc: "#cc4f3d",
  dgm: "#b08a3d",
  rna: "#7a9cc9",
  rav: "#b08a3d",
  grn: "#5e8a3d",
  mkm: "#3a5fb8",

  // Foundations - classic Magic
  fdn: "#d4b97e",

  // Phyrexia - glistening oil green
  one: "#7fc4a8",

  // Shadowmoor (the theme itself)
  shm: "#7fc4d6",

  // Lorwyn
  lrw: "#9cb87a",
  mor: "#9cb87a",

  // War of the Spark
  war: "#c2532a",

  // Streets of New Capenna
  snc: "#c9a86a",

  // Brothers' War
  bro: "#9c4a1f",

  // March of the Machine
  mom: "#cc4f3d",
  mat: "#cc4f3d",

  // 2025 standard expansions
  dft: "#d33fb4", // Aetherdrift - neon racing magenta
  tdm: "#b08a3d", // Tarkir: Dragonstorm - dragon gold (kept from earlier draft)
  fin: "#5aaad6", // Final Fantasy - crystal cyan-blue
  eoe: "#5b6fb8", // Edge of Eternities - deep space violet
  om1: "#c9a86a", // Through the Omenpaths - multicolor gold
  spm: "#cc2b3d", // Marvel's Spider-Man - costume red
  tla: "#4a9cc4", // Avatar: The Last Airbender - Aang water/air blue
  big: "#9c4a1f", // The Big Score - dust red (Thunder Junction follow-up)

  // 2026 expansions / Universes Beyond
  ecl: "#7fc4d6", // Lorwyn Eclipsed - dusk cyan (the namesake of our theme!)
  tmt: "#3d8a4f", // Teenage Mutant Ninja Turtles - turtle green
  sos: "#b86fc4", // Secrets of Strixhaven - school purple
  om2: "#c9a86a", // Through the Omenpaths 2 - multicolor gold
  msh: "#cc2b3d", // Marvel Super Heroes - Marvel red
  hob: "#5e8a3d", // The Hobbit - Middle-earth mossy green

  // 2024 add-ons / spinoffs
  acr: "#9c1f3d", // Assassin's Creed - hidden-blade crimson
  clu: "#5b87cf", // Ravnica: Clue Edition - mystery blue
  j25: "#d4b97e", // Foundations Jumpstart - Foundations gold

  // Older blocks I missed
  mrd: "#9c9c9c", // Mirrodin - chrome silver
  dst: "#5a5a5a", // Darksteel - dark metal
  "5dn": "#c9a86a", // Fifth Dawn - white-gold
  chk: "#7fa86a", // Champions of Kamigawa - jade and cherry
  bok: "#c2532a", // Betrayers of Kamigawa
  sok: "#a5752a", // Saviors of Kamigawa
  csp: "#8fc4d6", // Coldsnap - ice blue
  tsp: "#9c79c4", // Time Spiral - purple time-shifted
  plc: "#b86fc4", // Planar Chaos
  fut: "#7a9cc9", // Future Sight - silver/blue
  eve: "#b53216", // Eventide - dusk crimson
  ala: "#c9a86a", // Shards of Alara - multicolor gold
  con: "#e6dfb5", // Conflux - white
  arb: "#c9a86a", // Alara Reborn
  zen: "#cc7a2e", // Zendikar - desert tan
  wwk: "#7fb8c4", // Worldwake
  roe: "#9c79c4", // Rise of the Eldrazi - eldrazi purple
  som: "#9c9c9c", // Scars of Mirrodin - metallic
  mbs: "#5e8a3d", // Mirrodin Besieged - phyrexian green
  nph: "#3a2233", // New Phyrexia - phyrexian black
  bfz: "#d4b97e", // Battle for Zendikar - sandstone
  ogw: "#9c79c4", // Oath of the Gatewatch - eldrazi purple

  // Universes Beyond
  who: "#3a5fb8", // Doctor Who - TARDIS blue
  ltc: "#5e8a3d", // LOTR Commander
  "40k": "#cc2b3d", // Warhammer 40k - Imperium red
  pip: "#d4a830", // Fallout - vault yellow

  // Joke / silver-border / un-sets
  unf: "#d33fb4", // Unfinity - circus magenta
  ust: "#c9c9c9", // Unstable - silver
};

const DEFAULT_ACCENT = "#c9a86a";

/**
 * Stable string hash (djb2). Same input always produces the same number.
 */
function hashCode(input: string): number {
  let hash = 5381;
  for (let i = 0; i < input.length; i++) {
    hash = ((hash << 5) + hash + input.charCodeAt(i)) >>> 0;
  }
  return hash;
}

/**
 * Generate a deterministic, varied accent color for a set we don't have a
 * hand-curated entry for. Uses OKLCH so the lightness and chroma stay uniform
 * across all generated colors — only the hue varies. Result is a vibrant but
 * not garish accent that reads well on the dusk background.
 */
function deterministicAccent(code: string): string {
  const hue = hashCode(code) % 360;
  return `oklch(0.66 0.14 ${hue})`;
}

export function setAccentColor(code: string | null | undefined): string {
  if (!code) return DEFAULT_ACCENT;
  const lower = code.toLowerCase();
  return SET_ACCENT_MAP[lower] ?? deterministicAccent(lower);
}
