import { unstable_cache } from "next/cache";
import { desc, eq, inArray, sql } from "drizzle-orm";

import { auth } from "@/lib/auth";
import { db } from "@/lib/db";
import { inventoryItems, printings, sets } from "@drizzle/schema";

import { TitlesBrowser } from "./titles_browser";

const PRIMARY_SET_TYPES = [
  "core",
  "expansion",
  "masters",
  "commander",
  "draft_innovation",
  "starter",
];

/**
 * The sets list (plus precomputed dominant_colors) is global and changes
 * only when Scryfall releases new sets. Cache for 30 minutes; in dev mode
 * a server restart also clears the cache.
 */
const getCachedSets = unstable_cache(
  async () => {
    return db
      .select()
      .from(sets)
      .where(inArray(sets.setType, PRIMARY_SET_TYPES))
      .orderBy(desc(sets.releasedAt));
  },
  ["titles-sets-v1"],
  { revalidate: 60 * 30 },
);

export const metadata = {
  title: "Titles — MTG Portfolio",
};

export default async function TitlesPage() {
  const session = await auth();
  const userId = session!.user.id;

  const [allSets, ownedCounts] = await Promise.all([
    getCachedSets(),
    db
      .select({
        setCode: printings.setCode,
        owned: sql<number>`count(*)::int`,
      })
      .from(inventoryItems)
      .innerJoin(printings, eq(printings.id, inventoryItems.printingId))
      .where(eq(inventoryItems.userId, userId))
      .groupBy(printings.setCode),
  ]);

  const ownedBySet = new Map(ownedCounts.map((r) => [r.setCode, r.owned]));

  if (allSets.length === 0) {
    return (
      <div className="mx-auto max-w-3xl px-6 py-24">
        <h1 className="text-2xl font-semibold tracking-tight">No titles yet</h1>
        <p className="mt-2 text-muted-foreground">
          The Scryfall corpus has not been imported. From the repo root, run:
        </p>
        <pre className="mt-4 overflow-x-auto rounded-lg border border-border/60 bg-muted/40 p-4 text-sm">
          <code>pnpm sync:scryfall</code>
        </pre>
        <p className="mt-4 text-sm text-muted-foreground">
          This downloads the ~140 MB default-cards bulk file and upserts
          ~30,000 printings into Neon. Takes 1 to 3 minutes.
        </p>
      </div>
    );
  }

  const ownedByParent = new Map<string, number>();
  const cardCountByParent = new Map<string, number>();
  for (const s of allSets) {
    const root = s.parentSetCode ?? s.code;
    ownedByParent.set(
      root,
      (ownedByParent.get(root) ?? 0) + (ownedBySet.get(s.code) ?? 0),
    );
    cardCountByParent.set(
      root,
      (cardCountByParent.get(root) ?? 0) + (s.cardCount ?? 0),
    );
  }

  const setsForClient = allSets.map((s) => ({
    code: s.code,
    name: s.name,
    releasedAt: s.releasedAt,
    setType: s.setType,
    parentSetCode: s.parentSetCode,
    cardCount: s.cardCount,
    iconSvgUri: s.iconSvgUri,
    owned: ownedBySet.get(s.code) ?? 0,
    ownedRolledUp: ownedByParent.get(s.code) ?? 0,
    cardCountRolledUp: cardCountByParent.get(s.code) ?? s.cardCount ?? 0,
    dominantColors: s.dominantColors ?? [],
  }));

  return (
    <div className="mx-auto max-w-7xl px-6 py-12">
      <TitlesBrowser sets={setsForClient} />
    </div>
  );
}
