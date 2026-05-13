import { loadEnvConfig } from "@next/env";
loadEnvConfig(process.cwd());

import { Readable } from "node:stream";
import { eq, sql } from "drizzle-orm";
import { drizzle } from "drizzle-orm/postgres-js";
import postgres from "postgres";
import StreamArray from "stream-json/streamers/StreamArray.js";

import * as schema from "../drizzle/schema";

const { sets, cards, printings, syncState } = schema;

const SCRYFALL_BULK_MANIFEST = "https://api.scryfall.com/bulk-data";
const SCRYFALL_SETS = "https://api.scryfall.com/sets";
const BATCH_SIZE = 500;
const SCRYFALL_DELAY_MS = 100;
const SYNC_SOURCE = "scryfall_default_cards";
const USER_AGENT = "cvmtgportfolio/0.1 (https://github.com/dwtang/cvmtgportfolio)";

type ScryfallCard = {
  id: string;
  oracle_id?: string;
  name: string;
  lang: string;
  mana_cost?: string;
  cmc?: number;
  type_line?: string;
  oracle_text?: string;
  colors?: string[];
  color_identity?: string[];
  keywords?: string[];
  set: string;
  collector_number: string;
  rarity?: string;
  frame?: string;
  border_color?: string;
  finishes?: string[];
  image_uris?: { small?: string; normal?: string };
  card_faces?: Array<{ image_uris?: { small?: string; normal?: string } }>;
};

type ScryfallSet = {
  code: string;
  name: string;
  released_at?: string;
  set_type: string;
  parent_set_code?: string;
  card_count: number;
  icon_svg_uri?: string;
};

type ScryfallSearchPage = {
  data: ScryfallCard[];
  has_more: boolean;
  next_page?: string;
};

type Db = ReturnType<typeof drizzle<typeof schema>>;

async function scryfallFetch(url: string): Promise<Response> {
  const res = await fetch(url, {
    headers: { "User-Agent": USER_AGENT, Accept: "application/json" },
  });
  if (!res.ok) {
    throw new Error(`Scryfall ${url} returned ${res.status}: ${await res.text()}`);
  }
  return res;
}

const cardsConflictSet = {
  name: sql`excluded.name`,
  manaCost: sql`excluded.mana_cost`,
  cmc: sql`excluded.cmc`,
  typeLine: sql`excluded.type_line`,
  oracleText: sql`excluded.oracle_text`,
  colors: sql`excluded.colors`,
  colorIdentity: sql`excluded.color_identity`,
  keywords: sql`excluded.keywords`,
  raw: sql`excluded.raw`,
};

const printingsConflictSet = {
  oracleId: sql`excluded.oracle_id`,
  setCode: sql`excluded.set_code`,
  collectorNumber: sql`excluded.collector_number`,
  rarity: sql`excluded.rarity`,
  frame: sql`excluded.frame`,
  borderColor: sql`excluded.border_color`,
  finishes: sql`excluded.finishes`,
  imageUriSmall: sql`excluded.image_uri_small`,
  imageUriNormal: sql`excluded.image_uri_normal`,
  lang: sql`excluded.lang`,
};

function cardToInsert(card: ScryfallCard) {
  return {
    oracleId: card.oracle_id!,
    name: card.name,
    manaCost: card.mana_cost ?? null,
    cmc: card.cmc != null ? String(card.cmc) : null,
    typeLine: card.type_line ?? null,
    oracleText: card.oracle_text ?? null,
    colors: card.colors ?? null,
    colorIdentity: card.color_identity ?? null,
    keywords: card.keywords ?? null,
    raw: card as unknown as Record<string, unknown>,
  };
}

function printingToInsert(card: ScryfallCard) {
  const faceImages = card.card_faces?.[0]?.image_uris;
  return {
    id: card.id,
    oracleId: card.oracle_id!,
    setCode: card.set,
    collectorNumber: card.collector_number,
    rarity: card.rarity ?? null,
    frame: card.frame ?? null,
    borderColor: card.border_color ?? null,
    finishes: card.finishes ?? null,
    imageUriSmall: card.image_uris?.small ?? faceImages?.small ?? null,
    imageUriNormal: card.image_uris?.normal ?? faceImages?.normal ?? null,
    lang: card.lang ?? "en",
  };
}

/**
 * After cards/printings are populated, compute the dominant 1-3 colors per
 * set from the cards.colors array. Stored back on sets.dominant_colors so
 * the /titles page doesn't have to run the expensive unnest+groupby on
 * every request.
 */
async function recomputeDominantColors(db: Db) {
  console.log("→ Computing dominant colors per set");
  const rows = await db.execute(sql`
    SELECT
      p.set_code as set_code,
      unnest(c.colors) as color,
      count(*)::int as card_count
    FROM ${cards} c
    JOIN ${printings} p ON p.oracle_id = c.oracle_id
    WHERE p.lang = 'en'
    GROUP BY p.set_code, color
  `);

  const bySet = new Map<string, Map<string, number>>();
  for (const r of rows as unknown as Array<{
    set_code: string;
    color: string;
    card_count: number;
  }>) {
    let inner = bySet.get(r.set_code);
    if (!inner) {
      inner = new Map();
      bySet.set(r.set_code, inner);
    }
    inner.set(r.color, r.card_count);
  }

  let updated = 0;
  for (const [setCode, counts] of bySet) {
    const total = Array.from(counts.values()).reduce((a, b) => a + b, 0);
    if (total === 0) continue;
    const dominant = Array.from(counts.entries())
      .filter(([, c]) => c / total >= 0.12)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .map(([color]) => color);

    await db
      .update(sets)
      .set({ dominantColors: dominant })
      .where(eq(sets.code, setCode));
    updated++;
  }

  console.log(`✓ Computed dominant colors for ${updated} sets`);
}

async function upsertSets(db: Db, setsList: ScryfallSet[]) {
  if (!setsList.length) return;
  await db
    .insert(sets)
    .values(
      setsList.map((s) => ({
        code: s.code,
        name: s.name,
        releasedAt: s.released_at ?? null,
        setType: s.set_type,
        parentSetCode: s.parent_set_code ?? null,
        cardCount: s.card_count,
        iconSvgUri: s.icon_svg_uri ?? null,
      })),
    )
    .onConflictDoUpdate({
      target: sets.code,
      set: {
        name: sql`excluded.name`,
        releasedAt: sql`excluded.released_at`,
        setType: sql`excluded.set_type`,
        parentSetCode: sql`excluded.parent_set_code`,
        cardCount: sql`excluded.card_count`,
        iconSvgUri: sql`excluded.icon_svg_uri`,
      },
    });
}

/**
 * Full bulk re-ingest. Downloads the ~140 MB default_cards file and upserts
 * every printing. Use for the initial sync or with --bulk to force.
 */
async function bulkSync(db: Db, downloadUri: string) {
  console.log(`→ Streaming ${downloadUri}`);
  const cardsRes = await scryfallFetch(downloadUri);
  if (!cardsRes.body) throw new Error("Scryfall download has no body");

  const nodeStream = Readable.fromWeb(cardsRes.body as never);
  const parser = StreamArray.withParser();

  let cardsBatch: Array<typeof cards.$inferInsert> = [];
  let printingsBatch: Array<typeof printings.$inferInsert> = [];
  const seenOracleIds = new Set<string>();
  let totalCards = 0;
  let totalPrintings = 0;
  let totalSkipped = 0;

  const flushCards = async () => {
    if (!cardsBatch.length) return;
    await db
      .insert(cards)
      .values(cardsBatch)
      .onConflictDoUpdate({ target: cards.oracleId, set: cardsConflictSet });
    totalCards += cardsBatch.length;
    cardsBatch = [];
  };

  const flushPrintings = async () => {
    if (!printingsBatch.length) return;
    await db
      .insert(printings)
      .values(printingsBatch)
      .onConflictDoUpdate({ target: printings.id, set: printingsConflictSet });
    totalPrintings += printingsBatch.length;
    printingsBatch = [];
  };

  nodeStream.pipe(parser);
  for await (const entry of parser) {
    const card = entry.value as ScryfallCard;
    if (card.lang !== "en" || !card.oracle_id) {
      totalSkipped++;
      continue;
    }
    if (!seenOracleIds.has(card.oracle_id)) {
      seenOracleIds.add(card.oracle_id);
      cardsBatch.push(cardToInsert(card));
      if (cardsBatch.length >= BATCH_SIZE) await flushCards();
    }
    printingsBatch.push(printingToInsert(card));
    if (printingsBatch.length >= BATCH_SIZE) {
      await flushCards();
      await flushPrintings();
      process.stdout.write(
        `\r  ${totalCards.toLocaleString()} cards, ${totalPrintings.toLocaleString()} printings...`,
      );
    }
  }

  await flushCards();
  await flushPrintings();
  process.stdout.write("\r");
  console.log(
    `✓ Bulk: ${totalCards.toLocaleString()} cards, ${totalPrintings.toLocaleString()} printings (skipped ${totalSkipped.toLocaleString()})`,
  );
}

/**
 * Per-set delta sync. Compares local printing counts against Scryfall's
 * reported card_count and only fetches cards for sets that are behind.
 * Uses the /cards/search endpoint, paginated and rate-limited per Scryfall.
 */
async function deltaSync(db: Db, scryfallSets: ScryfallSet[]) {
  const localCounts = await db
    .select({
      setCode: printings.setCode,
      count: sql<number>`count(*)::int`,
    })
    .from(printings)
    .groupBy(printings.setCode);
  const countMap = new Map(localCounts.map((r) => [r.setCode, r.count]));

  const setsNeedingSync = scryfallSets.filter((s) => {
    const local = countMap.get(s.code) ?? 0;
    return local < (s.card_count ?? 0);
  });

  if (setsNeedingSync.length === 0) {
    console.log("✓ All sets up to date at the printing level");
    return;
  }

  console.log(
    `→ Delta-syncing ${setsNeedingSync.length} set${setsNeedingSync.length === 1 ? "" : "s"}: ${setsNeedingSync
      .map((s) => s.code.toUpperCase())
      .join(", ")}`,
  );

  let grandTotalCards = 0;
  let grandTotalPrintings = 0;

  for (const set of setsNeedingSync) {
    let nextUrl: string | null = `https://api.scryfall.com/cards/search?q=set%3A${set.code}&unique=prints&order=set&include_extras=true&include_variations=true`;
    let setCards = 0;
    let setPrintings = 0;

    while (nextUrl) {
      const res = await scryfallFetch(nextUrl);
      const page = (await res.json()) as ScryfallSearchPage;

      const cardsBatch: Array<typeof cards.$inferInsert> = [];
      const printingsBatch: Array<typeof printings.$inferInsert> = [];
      const seenOracleIds = new Set<string>();

      for (const card of page.data) {
        if (card.lang !== "en" || !card.oracle_id) continue;
        if (!seenOracleIds.has(card.oracle_id)) {
          seenOracleIds.add(card.oracle_id);
          cardsBatch.push(cardToInsert(card));
        }
        printingsBatch.push(printingToInsert(card));
      }

      if (cardsBatch.length) {
        await db
          .insert(cards)
          .values(cardsBatch)
          .onConflictDoUpdate({ target: cards.oracleId, set: cardsConflictSet });
        setCards += cardsBatch.length;
      }
      if (printingsBatch.length) {
        await db
          .insert(printings)
          .values(printingsBatch)
          .onConflictDoUpdate({
            target: printings.id,
            set: printingsConflictSet,
          });
        setPrintings += printingsBatch.length;
      }

      nextUrl = page.has_more ? (page.next_page ?? null) : null;
      if (nextUrl) await new Promise((r) => setTimeout(r, SCRYFALL_DELAY_MS));
    }

    console.log(
      `  ${set.code.toUpperCase()}  +${setCards} cards, +${setPrintings} printings`,
    );
    grandTotalCards += setCards;
    grandTotalPrintings += setPrintings;
  }

  console.log(
    `✓ Delta: ${grandTotalCards.toLocaleString()} cards touched, ${grandTotalPrintings.toLocaleString()} printings touched`,
  );
}

async function main() {
  const databaseUrl = process.env.DATABASE_URL;
  if (!databaseUrl) {
    throw new Error("DATABASE_URL is not set (add it to apps/web/.env.local)");
  }

  const force = process.argv.includes("--force");
  const bulkMode = process.argv.includes("--bulk");
  const client = postgres(databaseUrl, { prepare: false, max: 5 });
  const db = drizzle(client, { schema });

  try {
    console.log("→ Fetching Scryfall bulk-data manifest");
    const manifestRes = await scryfallFetch(SCRYFALL_BULK_MANIFEST);
    const manifest = (await manifestRes.json()) as {
      data: Array<{ type: string; download_uri: string; updated_at: string }>;
    };
    const defaultCards = manifest.data.find((d) => d.type === "default_cards");
    if (!defaultCards) {
      throw new Error("Scryfall manifest is missing the default_cards entry");
    }
    const remoteUpdatedAt = new Date(defaultCards.updated_at);

    const existing = await db
      .select()
      .from(syncState)
      .where(eq(syncState.source, SYNC_SOURCE));
    const lastSync = existing[0];

    if (!force && lastSync && new Date(lastSync.manifestUpdatedAt) >= remoteUpdatedAt) {
      console.log(
        `✓ Already up to date (manifest ${remoteUpdatedAt.toISOString()}, last sync ${
          lastSync.syncedAt?.toISOString() ?? "?"
        })`,
      );
      return;
    }

    console.log("→ Fetching sets list");
    const setsRes = await scryfallFetch(SCRYFALL_SETS);
    const setsPayload = (await setsRes.json()) as { data: ScryfallSet[] };
    await upsertSets(db, setsPayload.data);
    console.log(`✓ Upserted ${setsPayload.data.length} sets`);

    const isInitialSync = !lastSync;
    if (bulkMode || isInitialSync) {
      console.log(
        isInitialSync ? "→ Initial sync, using bulk file" : "→ --bulk flag, using bulk file",
      );
      await bulkSync(db, defaultCards.download_uri);
    } else {
      console.log("→ Incremental sync (per-set search API)");
      await deltaSync(db, setsPayload.data);
    }

    await recomputeDominantColors(db);

    await db
      .insert(syncState)
      .values({ source: SYNC_SOURCE, manifestUpdatedAt: remoteUpdatedAt })
      .onConflictDoUpdate({
        target: syncState.source,
        set: { manifestUpdatedAt: remoteUpdatedAt, syncedAt: new Date() },
      });

    console.log(`✓ Sync complete. Manifest timestamp: ${remoteUpdatedAt.toISOString()}`);
  } finally {
    await client.end();
  }
}

main().catch((err) => {
  console.error("Sync failed:", err);
  process.exit(1);
});
