import Link from "next/link";
import { Wand2 } from "lucide-react";
import { desc, eq } from "drizzle-orm";

import { buttonVariants } from "@/components/ui/button";
import { auth } from "@/lib/auth";
import { db } from "@/lib/db";
import { decks } from "@drizzle/schema";

export const metadata = { title: "Decks — MTG Portfolio" };

export default async function DecksPage() {
  const session = await auth();
  const userId = session!.user.id;

  const rows = await db
    .select()
    .from(decks)
    .where(eq(decks.userId, userId))
    .orderBy(desc(decks.createdAt));

  return (
    <div className="mx-auto max-w-5xl px-6 py-12">
      <header className="mb-8 flex items-baseline justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Decks</h1>
          <p className="text-sm text-muted-foreground">
            AI-generated decks from your criteria, optionally constrained to
            your inventory.
          </p>
        </div>
        <Link href="/decks/new" className={buttonVariants()}>
          <Wand2 className="mr-1 h-4 w-4" /> New deck
        </Link>
      </header>

      {rows.length === 0 ? (
        <div className="rounded-xl border border-border/60 bg-card/40 p-8 text-center text-sm text-muted-foreground">
          <p>No decks yet.</p>
          <p className="mt-2">
            Generate your first deck from criteria like format, colors, and
            archetype.
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-border/60 rounded-xl border border-border/60 bg-card/40">
          {rows.map((d) => (
            <li key={d.id}>
              <Link
                href={`/decks/${d.id}`}
                className="flex items-center justify-between px-4 py-3 text-sm hover:bg-accent/40"
              >
                <div>
                  <p className="font-medium">{d.name}</p>
                  <p className="text-xs text-muted-foreground">
                    <span className="capitalize">{d.format}</span>
                    <span className="mx-2">·</span>
                    {d.createdAt
                      ? new Date(d.createdAt).toLocaleDateString()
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
