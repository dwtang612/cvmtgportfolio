"use server";

import { and, eq } from "drizzle-orm";
import { revalidatePath } from "next/cache";
import { z } from "zod";

import { auth } from "@/lib/auth";
import { db } from "@/lib/db";
import { inventoryItems, printings } from "@drizzle/schema";

const addSchema = z.object({
  printingId: z.string().uuid(),
  source: z.enum([
    "collector_booster",
    "play_booster",
    "draft_booster",
    "set_booster",
    "singles",
    "unknown",
  ]),
  finish: z.enum(["nonfoil", "foil", "etched"]).default("nonfoil"),
  condition: z.enum(["NM", "LP", "MP", "HP", "DMG"]).default("NM"),
  notes: z.string().max(500).optional(),
});

export async function addCopyAction(input: z.input<typeof addSchema>) {
  const session = await auth();
  if (!session?.user) throw new Error("Not authenticated");

  const parsed = addSchema.safeParse(input);
  if (!parsed.success) {
    return { ok: false as const, error: "Invalid input" };
  }

  const [exists] = await db
    .select({ id: printings.id })
    .from(printings)
    .where(eq(printings.id, parsed.data.printingId))
    .limit(1);
  if (!exists) {
    return { ok: false as const, error: "Printing not found" };
  }

  const [inserted] = await db
    .insert(inventoryItems)
    .values({
      userId: session.user.id,
      printingId: parsed.data.printingId,
      source: parsed.data.source,
      finish: parsed.data.finish,
      condition: parsed.data.condition,
      notes: parsed.data.notes,
    })
    .returning({ id: inventoryItems.id });

  revalidatePath(`/cards/${parsed.data.printingId}`);
  revalidatePath("/inventory");
  return { ok: true as const, id: inserted.id };
}

const removeSchema = z.object({ itemId: z.number().int().positive() });

export async function removeCopyAction(input: z.input<typeof removeSchema>) {
  const session = await auth();
  if (!session?.user) throw new Error("Not authenticated");

  const parsed = removeSchema.safeParse(input);
  if (!parsed.success) {
    return { ok: false as const, error: "Invalid input" };
  }

  const [deleted] = await db
    .delete(inventoryItems)
    .where(
      and(
        eq(inventoryItems.id, parsed.data.itemId),
        eq(inventoryItems.userId, session.user.id),
      ),
    )
    .returning({ id: inventoryItems.id, printingId: inventoryItems.printingId });

  if (!deleted) {
    return { ok: false as const, error: "Not found" };
  }

  revalidatePath(`/cards/${deleted.printingId}`);
  revalidatePath("/inventory");
  return { ok: true as const };
}
