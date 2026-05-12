import {
  pgTable,
  text,
  integer,
  date,
  uuid,
  jsonb,
  numeric,
  customType,
  timestamp,
  bigserial,
  index,
} from "drizzle-orm/pg-core";

const bytea = customType<{ data: Uint8Array; driverData: Buffer }>({
  dataType() {
    return "bytea";
  },
});

export const sets = pgTable("sets", {
  code: text("code").primaryKey(),
  name: text("name").notNull(),
  releasedAt: date("released_at"),
  setType: text("set_type"),
  cardCount: integer("card_count"),
  iconSvgUri: text("icon_svg_uri"),
});

export const cards = pgTable("cards", {
  oracleId: uuid("oracle_id").primaryKey(),
  name: text("name").notNull(),
  manaCost: text("mana_cost"),
  cmc: numeric("cmc"),
  typeLine: text("type_line"),
  oracleText: text("oracle_text"),
  colors: text("colors").array(),
  colorIdentity: text("color_identity").array(),
  keywords: text("keywords").array(),
  raw: jsonb("raw").notNull(),
});

export const printings = pgTable(
  "printings",
  {
    id: uuid("id").primaryKey(),
    oracleId: uuid("oracle_id")
      .notNull()
      .references(() => cards.oracleId),
    setCode: text("set_code")
      .notNull()
      .references(() => sets.code),
    collectorNumber: text("collector_number").notNull(),
    rarity: text("rarity"),
    frame: text("frame"),
    borderColor: text("border_color"),
    finishes: text("finishes").array(),
    imageUriSmall: text("image_uri_small"),
    imageUriNormal: text("image_uri_normal"),
    imagePhash: bytea("image_phash"),
    lang: text("lang").default("en"),
  },
  (t) => [
    index("printings_set_idx").on(t.setCode),
    index("printings_oracle_idx").on(t.oracleId),
  ],
);

export const inventoryItems = pgTable(
  "inventory_items",
  {
    id: bigserial("id", { mode: "number" }).primaryKey(),
    printingId: uuid("printing_id")
      .notNull()
      .references(() => printings.id),
    source: text("source").notNull(),
    finish: text("finish").notNull().default("nonfoil"),
    condition: text("condition").default("NM"),
    addedAt: timestamp("added_at", { withTimezone: true }).defaultNow(),
    notes: text("notes"),
  },
  (t) => [index("inventory_printing_idx").on(t.printingId)],
);

export const syncState = pgTable("sync_state", {
  source: text("source").primaryKey(),
  manifestUpdatedAt: timestamp("manifest_updated_at", {
    withTimezone: true,
  }).notNull(),
  syncedAt: timestamp("synced_at", { withTimezone: true })
    .notNull()
    .defaultNow(),
});

export const decks = pgTable("decks", {
  id: bigserial("id", { mode: "number" }).primaryKey(),
  name: text("name").notNull(),
  format: text("format").notNull(),
  criteria: jsonb("criteria").notNull(),
  decklist: jsonb("decklist").notNull(),
  rationale: text("rationale"),
  createdAt: timestamp("created_at", { withTimezone: true }).defaultNow(),
});

export type SetRow = typeof sets.$inferSelect;
export type CardRow = typeof cards.$inferSelect;
export type PrintingRow = typeof printings.$inferSelect;
export type InventoryItemRow = typeof inventoryItems.$inferSelect;
export type DeckRow = typeof decks.$inferSelect;
