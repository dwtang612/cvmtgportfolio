"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Search, X } from "lucide-react";

import { Input } from "@/components/ui/input";
import { setAccentColor } from "@/lib/set_themes";
import { cn } from "@/lib/utils";

const INITIAL_LIMIT = 60;

type SetCard = {
  code: string;
  name: string;
  releasedAt: string | null;
  setType: string | null;
  parentSetCode: string | null;
  cardCount: number | null;
  iconSvgUri: string | null;
  owned: number;
  ownedRolledUp: number;
  cardCountRolledUp: number;
  dominantColors: string[];
};

type YearPreset = "all" | "this_year" | "last_3";

const PRESETS: { value: YearPreset; label: string }[] = [
  { value: "all", label: "All time" },
  { value: "this_year", label: "This year" },
  { value: "last_3", label: "Last 3 years" },
];

type TypeFilter =
  | "all"
  | "expansion"
  | "core"
  | "commander"
  | "masters"
  | "draft_innovation"
  | "starter";

const TYPE_FILTERS: { value: TypeFilter; label: string }[] = [
  { value: "all", label: "All sets" },
  { value: "expansion", label: "Expansion" },
  { value: "core", label: "Core" },
  { value: "commander", label: "Commander" },
  { value: "masters", label: "Masters" },
  { value: "draft_innovation", label: "Draft sets" },
  { value: "starter", label: "Starter" },
];

function formatYear(releasedAt: string | null) {
  if (!releasedAt) return "—";
  return new Date(releasedAt).getUTCFullYear();
}

function presetRange(
  preset: YearPreset,
  currentYear: number,
): [number, number] | null {
  switch (preset) {
    case "this_year":
      return [currentYear, currentYear];
    case "last_3":
      return [currentYear - 2, currentYear];
    case "all":
    default:
      return null;
  }
}

export function TitlesBrowser({ sets }: { sets: SetCard[] }) {
  const [query, setQuery] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [yearPreset, setYearPreset] = useState<YearPreset>("all");
  const [typeFilter, setTypeFilter] = useState<TypeFilter>("all");
  const [grouped, setGrouped] = useState(true);

  const currentYear = useMemo(() => new Date().getUTCFullYear(), []);
  const range = useMemo(
    () => presetRange(yearPreset, currentYear),
    [yearPreset, currentYear],
  );

  const trimmed = query.trim().toLowerCase();
  const hasFilter = !!trimmed || range !== null || typeFilter !== "all";

  const filtered = useMemo(() => {
    return sets.filter((s) => {
      if (grouped && s.parentSetCode !== null) return false;
      if (typeFilter !== "all" && s.setType !== typeFilter) return false;
      if (range) {
        const y = s.releasedAt
          ? new Date(s.releasedAt).getUTCFullYear()
          : null;
        if (y == null || y < range[0] || y > range[1]) return false;
      }
      if (trimmed) {
        if (
          !s.name.toLowerCase().includes(trimmed) &&
          !s.code.toLowerCase().includes(trimmed)
        ) {
          return false;
        }
      }
      return true;
    });
  }, [sets, trimmed, range, typeFilter, grouped]);

  const visible =
    hasFilter || showAll ? filtered : filtered.slice(0, INITIAL_LIMIT);
  const hiddenCount = filtered.length - visible.length;

  function summary() {
    if (hasFilter) {
      const parts: string[] = [];
      if (trimmed) parts.push(`"${query.trim()}"`);
      const presetLabel = PRESETS.find((p) => p.value === yearPreset)?.label;
      if (yearPreset !== "all" && presetLabel) parts.push(presetLabel);
      const typeLabel = TYPE_FILTERS.find((t) => t.value === typeFilter)?.label;
      if (typeFilter !== "all" && typeLabel) parts.push(typeLabel);
      return `${filtered.length.toLocaleString()} match${
        filtered.length === 1 ? "" : "es"
      } for ${parts.join(" · ")}`;
    }
    return `${sets.length.toLocaleString()} titles · showing ${visible.length.toLocaleString()}`;
  }

  return (
    <>
      <header className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="font-sans text-3xl font-semibold uppercase tracking-[0.12em]">
            Titles
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">{summary()}</p>
        </div>

        <div className="flex w-full flex-col gap-2 sm:w-72">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              type="search"
              placeholder="Search titles..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="pl-8 pr-8"
              aria-label="Search titles"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery("")}
                className="absolute right-2 top-2 rounded p-0.5 text-muted-foreground hover:text-foreground"
                aria-label="Clear search"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          <label className="flex cursor-pointer items-center justify-between gap-2 rounded-md border border-input bg-card px-3 py-2 text-xs">
            <span className="uppercase tracking-wider text-muted-foreground">
              Group by release
            </span>
            <input
              type="checkbox"
              checked={grouped}
              onChange={(e) => setGrouped(e.target.checked)}
              className="h-4 w-4 rounded border-input accent-[color:var(--accent)]"
            />
          </label>
        </div>
      </header>

      <div className="mb-6 flex flex-col gap-3 sm:mb-8 lg:flex-row lg:items-start lg:justify-between">
        <div className="flex flex-wrap gap-1.5">
          {PRESETS.map((p) => {
            const active = yearPreset === p.value;
            return (
              <button
                key={p.value}
                type="button"
                onClick={() => setYearPreset(p.value)}
                className={cn(
                  "rounded-full border px-3 py-1 text-xs uppercase tracking-wider transition-colors",
                  active
                    ? "border-accent bg-accent/15 text-accent"
                    : "border-border/60 text-muted-foreground hover:border-border hover:text-foreground",
                )}
              >
                {p.label}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap gap-1.5 lg:justify-end">
          {TYPE_FILTERS.map((t) => {
            const active = typeFilter === t.value;
            return (
              <button
                key={t.value}
                type="button"
                onClick={() => setTypeFilter(t.value)}
                className={cn(
                  "rounded-full border px-3 py-1 text-xs uppercase tracking-wider transition-colors",
                  active
                    ? "border-accent bg-accent/15 text-accent"
                    : "border-border/60 text-muted-foreground hover:border-border hover:text-foreground",
                )}
              >
                {t.label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {visible.map((set) => (
          <Link
            key={set.code}
            href={`/titles/${set.code}`}
            style={{ ["--tile-accent" as string]: setAccentColor(set.code) }}
            className="set-tile group flex items-start gap-4 rounded-xl border border-border/60 bg-card p-4"
          >
            {set.iconSvgUri ? (
              /* eslint-disable-next-line @next/next/no-img-element */
              <img
                src={set.iconSvgUri}
                alt=""
                className="h-8 w-8 shrink-0 invert opacity-80"
                loading="lazy"
                aria-hidden
              />
            ) : (
              <div className="h-8 w-8 shrink-0 rounded bg-muted" aria-hidden />
            )}
            <div className="min-w-0 flex-1">
              <div className="flex items-baseline justify-between gap-2">
                <h3 className="font-plaque truncate text-sm uppercase tracking-[0.14em] text-foreground">
                  {set.name}
                </h3>
                <span className="shrink-0 text-xs uppercase tracking-wider text-muted-foreground">
                  {set.code}
                </span>
              </div>
              <div className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
                <span>{formatYear(set.releasedAt)}</span>
                {set.dominantColors.length > 0 && (
                  <>
                    <span>·</span>
                    <span className="inline-flex items-center gap-0.5">
                      {set.dominantColors.map((c) => (
                        <i
                          key={c}
                          className={`ms ms-${c.toLowerCase()} ms-cost ms-shadow`}
                          aria-label={c}
                        />
                      ))}
                    </span>
                  </>
                )}
              </div>
              <div className="mt-2 text-xs">
                {(() => {
                  const owned = grouped ? set.ownedRolledUp : set.owned;
                  const total = grouped ? set.cardCountRolledUp : set.cardCount;
                  return (
                    <>
                      {owned > 0 ? (
                        <span className="font-medium text-foreground">
                          <span className="text-accent">●</span>{" "}
                          {owned.toLocaleString()} owned
                        </span>
                      ) : (
                        <span className="text-muted-foreground">none owned</span>
                      )}
                      <span className="text-muted-foreground">
                        {" "}
                        of {total?.toLocaleString() ?? "?"} cards
                      </span>
                    </>
                  );
                })()}
              </div>
            </div>
          </Link>
        ))}
      </div>

      {!hasFilter && hiddenCount > 0 && (
        <div className="mt-8 flex justify-center">
          <button
            type="button"
            onClick={() => setShowAll(true)}
            className="rounded-md border border-border/60 px-4 py-2 text-sm text-muted-foreground hover:border-border hover:text-foreground"
          >
            Show {hiddenCount.toLocaleString()} more
          </button>
        </div>
      )}

      {hasFilter && filtered.length === 0 && (
        <div className="mt-12 rounded-xl border border-border/60 bg-card/40 p-8 text-center text-sm text-muted-foreground">
          No titles match the current filters.
        </div>
      )}
    </>
  );
}
