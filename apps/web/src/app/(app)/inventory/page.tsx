import Link from "next/link";
import { desc, eq, sql } from "drizzle-orm";

import { auth } from "@/lib/auth";
import { db } from "@/lib/db";
import { cards, inventoryItems, printings, sets } from "@drizzle/schema";

export const metadata = { title: "Inventory — MTG Portfolio" };

export default async function InventoryPage() {
  const session = await auth();
  const userId = session!.user.id;

  const rows = await db
    .select({
      printingId: printings.id,
      name: cards.name,
      setCode: printings.setCode,
      setName: sets.name,
      collectorNumber: printings.collectorNumber,
      rarity: printings.rarity,
      imageUriSmall: printings.imageUriSmall,
      count: sql<number>`count(${inventoryItems.id})::int`,
      lastAdded: sql<Date>`max(${inventoryItems.addedAt})`,
    })
    .from(inventoryItems)
    .innerJoin(printings, eq(printings.id, inventoryItems.printingId))
    .innerJoin(cards, eq(cards.oracleId, printings.oracleId))
    .innerJoin(sets, eq(sets.code, printings.setCode))
    .where(eq(inventoryItems.userId, userId))
    .groupBy(
      printings.id,
      cards.name,
      printings.setCode,
      sets.name,
      printings.collectorNumber,
      printings.rarity,
      printings.imageUriSmall,
    )
    .orderBy(desc(sql`max(${inventoryItems.addedAt})`));

  const total = rows.reduce((acc, r) => acc + r.count, 0);

  return (
    <div className="mx-auto max-w-5xl px-6 py-12">
      <header className="mb-8 flex items-baseline justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Inventory</h1>
          <p className="text-sm text-muted-foreground">
            {total.toLocaleString()} cards across {rows.length.toLocaleString()}{" "}
            unique printings
          </p>
        </div>
      </header>

      {rows.length === 0 ? (
        <div className="rounded-xl border border-border/60 bg-card/40 p-8 text-center text-sm text-muted-foreground">
          <p>No cards tracked yet.</p>
          <p className="mt-2">
            Browse{" "}
            <Link
              href="/titles"
              className="font-medium text-foreground underline-offset-4 hover:underline"
            >
              titles
            </Link>{" "}
            and add copies, or{" "}
            <Link
              href="/scan"
              className="font-medium text-foreground underline-offset-4 hover:underline"
            >
              scan a card
            </Link>
            .
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-border/60 rounded-xl border border-border/60 bg-card/40">
          {rows.map((r) => (
            <li key={r.printingId}>
              <Link
                href={`/cards/${r.printingId}`}
                className="flex items-center gap-3 px-4 py-3 hover:bg-accent/40"
              >
                <div className="h-12 w-9 shrink-0 overflow-hidden rounded bg-muted">
                  {r.imageUriSmall && (
                    /* eslint-disable-next-line @next/next/no-img-element */
                    <img
                      src={r.imageUriSmall}
                      alt=""
                      className="h-full w-full object-cover"
                      loading="lazy"
                    />
                  )}
                </div>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{r.name}</p>
                  <p className="truncate text-xs text-muted-foreground">
                    <span className="uppercase tracking-wider">
                      {r.setCode}
                    </span>{" "}
                    · #{r.collectorNumber} ·{" "}
                    <span className="capitalize">{r.rarity}</span>
                  </p>
                </div>
                <div className="shrink-0 text-right">
                  <p className="text-sm font-semibold text-accent">
                    {r.count}×
                  </p>
                  <p className="text-[10px] text-muted-foreground">
                    {r.lastAdded
                      ? new Date(r.lastAdded).toLocaleDateString()
                      : ""}
                  </p>
                </div>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
