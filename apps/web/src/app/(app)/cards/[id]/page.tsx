import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { and, asc, eq, ne, sql } from "drizzle-orm";

import { auth } from "@/lib/auth";
import { db } from "@/lib/db";
import {
  cards,
  inventoryItems,
  printings,
  sets,
} from "@drizzle/schema";

import { ManaCost } from "@/components/mana_cost";

import { InventoryControls } from "./inventory_controls";

export default async function CardPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const session = await auth();
  const userId = session!.user.id;

  const [row] = await db
    .select({
      printingId: printings.id,
      oracleId: printings.oracleId,
      collectorNumber: printings.collectorNumber,
      rarity: printings.rarity,
      finishes: printings.finishes,
      imageUriNormal: printings.imageUriNormal,
      imageUriSmall: printings.imageUriSmall,
      setCode: printings.setCode,
      setName: sets.name,
      setIcon: sets.iconSvgUri,
      name: cards.name,
      manaCost: cards.manaCost,
      typeLine: cards.typeLine,
      oracleText: cards.oracleText,
      colors: cards.colors,
    })
    .from(printings)
    .innerJoin(cards, eq(cards.oracleId, printings.oracleId))
    .innerJoin(sets, eq(sets.code, printings.setCode))
    .where(eq(printings.id, id))
    .limit(1);
  if (!row) notFound();

  const [copies, variants] = await Promise.all([
    db
      .select({
        id: inventoryItems.id,
        source: inventoryItems.source,
        finish: inventoryItems.finish,
        condition: inventoryItems.condition,
        addedAt: inventoryItems.addedAt,
      })
      .from(inventoryItems)
      .where(
        and(
          eq(inventoryItems.userId, userId),
          eq(inventoryItems.printingId, id),
        ),
      )
      .orderBy(asc(inventoryItems.addedAt)),
    db
      .select({
        id: printings.id,
        collectorNumber: printings.collectorNumber,
        imageUriSmall: printings.imageUriSmall,
        frame: printings.frame,
        borderColor: printings.borderColor,
        finishes: printings.finishes,
        owned: sql<number>`coalesce((
          select count(*)::int from ${inventoryItems}
          where ${inventoryItems.printingId} = ${printings.id}
            and ${inventoryItems.userId} = ${userId}
        ), 0)`,
      })
      .from(printings)
      .where(
        and(
          eq(printings.oracleId, row.oracleId),
          eq(printings.setCode, row.setCode),
          ne(printings.id, id),
        ),
      )
      .orderBy(
        sql`CAST(NULLIF(regexp_replace(${printings.collectorNumber}, '[^0-9]', '', 'g'), '') AS INTEGER) NULLS LAST`,
        asc(printings.collectorNumber),
      ),
  ]);

  return (
    <div className="mx-auto max-w-5xl px-6 py-12">
      <Link
        href={`/titles/${row.setCode}`}
        className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="h-3.5 w-3.5" /> {row.setName}
      </Link>

      <div className="mt-4 grid gap-8 md:grid-cols-[minmax(0,260px)_1fr]">
        <div className="overflow-hidden rounded-xl border border-border/60 bg-card/40">
          <div className="aspect-[488/680] w-full bg-muted">
            {row.imageUriNormal && (
              /* eslint-disable-next-line @next/next/no-img-element */
              <img
                src={row.imageUriNormal}
                alt={row.name}
                className="h-full w-full object-cover"
              />
            )}
          </div>
        </div>

        <div className="space-y-6">
          <header>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              {row.setIcon && (
                /* eslint-disable-next-line @next/next/no-img-element */
                <img
                  src={row.setIcon}
                  alt=""
                  className="h-4 w-4 invert opacity-80"
                  aria-hidden
                />
              )}
              <span className="uppercase tracking-wider">{row.setCode}</span>
              <span>·</span>
              <span>#{row.collectorNumber}</span>
              <span>·</span>
              <span className="capitalize">{row.rarity}</span>
            </div>
            <h1 className="mt-2 flex flex-wrap items-baseline gap-3 text-2xl font-semibold tracking-tight">
              <span>{row.name}</span>
              {row.manaCost && (
                <ManaCost cost={row.manaCost} className="text-base" />
              )}
            </h1>
            {row.typeLine && (
              <p className="text-sm text-muted-foreground">{row.typeLine}</p>
            )}
          </header>

          {row.oracleText && (
            <div className="rounded-xl border border-border/60 bg-card/40 p-4">
              <p className="whitespace-pre-line text-sm leading-relaxed">
                {row.oracleText}
              </p>
            </div>
          )}

          <InventoryControls
            printingId={row.printingId}
            initialCopies={copies}
          />
        </div>
      </div>

      {variants.length > 0 && (
        <section className="mt-10">
          <h2 className="text-sm font-medium uppercase tracking-[0.08em] text-muted-foreground">
            Other treatments in {row.setName}
          </h2>
          <div className="mt-3 grid grid-cols-3 gap-3 sm:grid-cols-4 md:grid-cols-6 lg:grid-cols-8">
            {variants.map((v) => (
              <Link
                key={v.id}
                href={`/cards/${v.id}`}
                className="group relative overflow-hidden rounded-md border border-border/60 bg-card transition-colors duration-200 hover:border-border hover:bg-secondary"
              >
                <div className="aspect-[488/680] w-full bg-muted">
                  {v.imageUriSmall && (
                    /* eslint-disable-next-line @next/next/no-img-element */
                    <img
                      src={v.imageUriSmall}
                      alt=""
                      className="h-full w-full object-cover"
                      loading="lazy"
                    />
                  )}
                </div>
                {v.owned > 0 && (
                  <div className="absolute right-1 top-1 rounded-full bg-accent px-1.5 py-0.5 text-[10px] font-semibold text-accent-foreground shadow-sm">
                    {v.owned}×
                  </div>
                )}
                <p className="truncate border-t border-border/60 bg-background/80 px-1.5 py-1 text-[10px] text-muted-foreground backdrop-blur">
                  #{v.collectorNumber}
                  {v.borderColor === "borderless" && (
                    <span className="ml-1 text-accent">borderless</span>
                  )}
                </p>
              </Link>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
