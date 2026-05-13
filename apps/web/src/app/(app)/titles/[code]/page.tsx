import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, Layers } from "lucide-react";
import { and, asc, eq, inArray, sql } from "drizzle-orm";

import { auth } from "@/lib/auth";
import { db } from "@/lib/db";
import { setAccentColor } from "@/lib/set_themes";
import {
  cards,
  inventoryItems,
  printings,
  sets,
} from "@drizzle/schema";

const RARITY_LABEL: Record<string, string> = {
  common: "C",
  uncommon: "U",
  rare: "R",
  mythic: "M",
  special: "S",
  bonus: "B",
};

const RARITY_TINT: Record<string, string> = {
  common: "text-slate-200 border-slate-500/60 bg-slate-900/70",
  uncommon: "text-cyan-200 border-cyan-500/60 bg-cyan-950/60",
  rare: "text-amber-200 border-amber-500/60 bg-amber-950/60",
  mythic: "text-orange-200 border-orange-500/60 bg-orange-950/60",
  special: "text-purple-200 border-purple-500/60 bg-purple-950/60",
  bonus: "text-emerald-200 border-emerald-500/60 bg-emerald-950/60",
};

type PrintingRow = {
  id: string;
  oracleId: string;
  name: string;
  manaCost: string | null;
  typeLine: string | null;
  collectorNumber: string;
  rarity: string | null;
  imageUriSmall: string | null;
};

type GroupedCard = PrintingRow & {
  variantCount: number;
};

export default async function SetPage({
  params,
}: {
  params: Promise<{ code: string }>;
}) {
  const { code } = await params;
  const session = await auth();
  const userId = session!.user.id;

  const [setRow] = await db
    .select()
    .from(sets)
    .where(eq(sets.code, code))
    .limit(1);
  if (!setRow) notFound();

  // If this set is a parent (no parent_set_code), include any child sets'
  // cards too. If this set IS a child, just show its own cards.
  const childSets = setRow.parentSetCode
    ? []
    : await db
        .select({ code: sets.code, name: sets.name, setType: sets.setType })
        .from(sets)
        .where(eq(sets.parentSetCode, code));
  const allSetCodes = [code, ...childSets.map((c) => c.code)];

  const [allPrintings, ownedByOracleRows] = await Promise.all([
    db
      .select({
        id: printings.id,
        oracleId: printings.oracleId,
        setCode: printings.setCode,
        name: cards.name,
        manaCost: cards.manaCost,
        typeLine: cards.typeLine,
        collectorNumber: printings.collectorNumber,
        rarity: printings.rarity,
        imageUriSmall: printings.imageUriSmall,
      })
      .from(printings)
      .innerJoin(cards, eq(cards.oracleId, printings.oracleId))
      .where(inArray(printings.setCode, allSetCodes))
      .orderBy(
        sql`CAST(NULLIF(regexp_replace(${printings.collectorNumber}, '[^0-9]', '', 'g'), '') AS INTEGER) NULLS LAST`,
        asc(printings.collectorNumber),
      ),
    db
      .select({
        oracleId: printings.oracleId,
        owned: sql<number>`count(*)::int`,
      })
      .from(inventoryItems)
      .innerJoin(printings, eq(printings.id, inventoryItems.printingId))
      .where(
        and(
          eq(inventoryItems.userId, userId),
          inArray(printings.setCode, allSetCodes),
        ),
      )
      .groupBy(printings.oracleId),
  ]);

  // Group printings by oracle_id. First occurrence (lowest collector number) is the
  // canonical "primary" representation we show in the grid.
  const groupedMap = new Map<string, GroupedCard>();
  for (const p of allPrintings) {
    const existing = groupedMap.get(p.oracleId);
    if (existing) {
      existing.variantCount += 1;
    } else {
      groupedMap.set(p.oracleId, { ...p, variantCount: 1 });
    }
  }
  const grouped = Array.from(groupedMap.values());

  const ownedByOracle = new Map(
    ownedByOracleRows.map((r) => [r.oracleId, r.owned]),
  );
  const totalOwned = ownedByOracleRows.reduce((acc, r) => acc + r.owned, 0);

  return (
    <div className="mx-auto max-w-7xl px-6 py-12">
      <Link
        href="/titles"
        className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-3.5 w-3.5" /> Titles
      </Link>

      <header
        className="mt-4 flex flex-wrap items-start gap-4"
        style={{ ["--set-accent" as string]: setAccentColor(code) }}
      >
        <div
          className="flex h-14 w-14 shrink-0 items-center justify-center rounded-lg border border-border"
          style={{ backgroundColor: "color-mix(in oklch, var(--set-accent) 18%, var(--card))" }}
        >
          {setRow.iconSvgUri ? (
            /* eslint-disable-next-line @next/next/no-img-element */
            <img
              src={setRow.iconSvgUri}
              alt=""
              className="h-9 w-9 invert opacity-90"
              aria-hidden
            />
          ) : null}
        </div>
        <div className="min-w-0 flex-1">
          <h1 className="text-2xl font-semibold tracking-tight">
            {setRow.name}
          </h1>
          {childSets.length > 0 && (
            <p className="mt-1 text-xs uppercase tracking-wider text-muted-foreground">
              Including {childSets.length} related release
              {childSets.length === 1 ? "" : "s"}:{" "}
              {childSets.map((c, i) => (
                <span key={c.code}>
                  <Link
                    href={`/titles/${c.code}`}
                    className="underline-offset-4 hover:text-foreground hover:underline"
                  >
                    {c.name}
                  </Link>
                  {i < childSets.length - 1 ? " · " : ""}
                </span>
              ))}
            </p>
          )}
          <p className="mt-1 text-sm text-muted-foreground">
            <span className="uppercase tracking-wider">{setRow.code}</span>
            <span className="mx-2">·</span>
            {setRow.releasedAt}
            <span className="mx-2">·</span>
            {grouped.length.toLocaleString()} cards
            <span className="mx-1">/</span>
            {allPrintings.length.toLocaleString()} printings
            <span className="mx-2">·</span>
            <span className="font-medium text-foreground">
              <span style={{ color: "var(--set-accent)" }}>●</span>{" "}
              {totalOwned.toLocaleString()} owned
            </span>
          </p>
        </div>
      </header>

      <div className="mt-8 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
        {grouped.map((p) => {
          const owned = ownedByOracle.get(p.oracleId) ?? 0;
          const rarityClass =
            RARITY_TINT[p.rarity ?? ""] ?? "text-muted-foreground border-border";
          return (
            <Link
              key={p.oracleId}
              href={`/cards/${p.id}`}
              className="group relative overflow-hidden rounded-lg border border-border/60 bg-card transition-colors duration-200 hover:border-border hover:bg-secondary"
            >
              <div className="aspect-[488/680] w-full bg-muted">
                {p.imageUriSmall && (
                  /* eslint-disable-next-line @next/next/no-img-element */
                  <img
                    src={p.imageUriSmall}
                    alt={p.name}
                    className="h-full w-full object-cover"
                    loading="lazy"
                  />
                )}
              </div>
              <div className="absolute left-2 top-2 flex items-center gap-1">
                <span
                  className={`inline-flex h-5 min-w-5 items-center justify-center rounded-full border bg-background/80 px-1 text-[10px] font-semibold ${rarityClass}`}
                >
                  {RARITY_LABEL[p.rarity ?? ""] ?? "?"}
                </span>
              </div>
              {owned > 0 && (
                <div className="absolute right-2 top-2 rounded-full bg-accent px-2 py-0.5 text-[10px] font-semibold text-accent-foreground shadow-sm">
                  {owned}×
                </div>
              )}
              {p.variantCount > 1 && (
                <div className="absolute bottom-[3.25rem] right-2 inline-flex items-center gap-0.5 rounded-full border border-border/60 bg-background/80 px-1.5 py-0.5 text-[10px] text-muted-foreground backdrop-blur">
                  <Layers className="h-2.5 w-2.5" />
                  {p.variantCount}
                </div>
              )}
              <div className="border-t border-border/60 bg-background/80 p-2 backdrop-blur">
                <p className="truncate text-xs font-medium">{p.name}</p>
                <p className="truncate text-[10px] text-muted-foreground">
                  #{p.collectorNumber}
                </p>
              </div>
            </Link>
          );
        })}
      </div>
    </div>
  );
}
