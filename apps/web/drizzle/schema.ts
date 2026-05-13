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
  primaryKey,
} from "drizzle-orm/pg-core";

const bytea = customType<{ data: Uint8Array; driverData: Buffer }>({
  dataType() {
    return "bytea";
  },
});

// --- Reference data (populated from Scryfall) -------------------------------

export const sets = pgTable("sets", {
  code: text("code").primaryKey(),
  name: text("name").notNull(),
  releasedAt: date("released_at"),
  setType: text("set_type"),
  parentSetCode: text("parent_set_code"),
  cardCount: integer("card_count"),
  iconSvgUri: text("icon_svg_uri"),
  dominantColors: text("dominant_colors").array(),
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

// --- Auth.js v5 + Drizzle adapter tables ----------------------------------

export const users = pgTable("users", {
  id: uuid("id").primaryKey().defaultRandom(),
  name: text("name"),
  email: text("email").notNull().unique(),
  emailVerified: timestamp("email_verified", { mode: "date" }),
  image: text("image"),
  passwordHash: text("password_hash"),
  createdAt: timestamp("created_at", { withTimezone: true })
    .defaultNow()
    .notNull(),
});

export const accounts = pgTable(
  "accounts",
  {
    userId: uuid("user_id")
      .notNull()
      .references(() => users.id, { onDelete: "cascade" }),
    type: text("type").notNull(),
    provider: text("provider").notNull(),
    providerAccountId: text("provider_account_id").notNull(),
    refresh_token: text("refresh_token"),
    access_token: text("access_token"),
    expires_at: integer("expires_at"),
    token_type: text("token_type"),
    scope: text("scope"),
    id_token: text("id_token"),
    session_state: text("session_state"),
  },
  (t) => [primaryKey({ columns: [t.provider, t.providerAccountId] })],
);

export const verificationTokens = pgTable(
  "verification_tokens",
  {
    identifier: text("identifier").notNull(),
    token: text("token").notNull(),
    expires: timestamp("expires", { mode: "date" }).notNull(),
  },
  (t) => [primaryKey({ columns: [t.identifier, t.token] })],
);

// --- User-owned data ------------------------------------------------------

export const inventoryItems = pgTable(
  "inventory_items",
  {
    id: bigserial("id", { mode: "number" }).primaryKey(),
    userId: uuid("user_id")
      .notNull()
      .references(() => users.id, { onDelete: "cascade" }),
    printingId: uuid("printing_id")
      .notNull()
      .references(() => printings.id),
    source: text("source").notNull(),
    finish: text("finish").notNull().default("nonfoil"),
    condition: text("condition").default("NM"),
    addedAt: timestamp("added_at", { withTimezone: true }).defaultNow(),
    notes: text("notes"),
  },
  (t) => [
    index("inventory_printing_idx").on(t.printingId),
    index("inventory_user_idx").on(t.userId),
  ],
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

export const decks = pgTable(
  "decks",
  {
    id: bigserial("id", { mode: "number" }).primaryKey(),
    userId: uuid("user_id")
      .notNull()
      .references(() => users.id, { onDelete: "cascade" }),
    name: text("name").notNull(),
    format: text("format").notNull(),
    criteria: jsonb("criteria").notNull(),
    decklist: jsonb("decklist").notNull(),
    rationale: text("rationale"),
    createdAt: timestamp("created_at", { withTimezone: true }).defaultNow(),
  },
  (t) => [index("decks_user_idx").on(t.userId)],
);

export type SetRow = typeof sets.$inferSelect;
export type CardRow = typeof cards.$inferSelect;
export type PrintingRow = typeof printings.$inferSelect;
export type InventoryItemRow = typeof inventoryItems.$inferSelect;
export type DeckRow = typeof decks.$inferSelect;
export type UserRow = typeof users.$inferSelect;
