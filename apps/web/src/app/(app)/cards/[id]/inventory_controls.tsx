"use client";

import { useState, useTransition } from "react";
import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

import { addCopyAction, removeCopyAction } from "./actions";

type Source =
  | "unknown"
  | "play_booster"
  | "collector_booster"
  | "draft_booster"
  | "set_booster"
  | "singles";

const SOURCE_OPTIONS: { value: Source; label: string }[] = [
  { value: "unknown", label: "Unknown" },
  { value: "play_booster", label: "Play booster" },
  { value: "collector_booster", label: "Collector booster" },
  { value: "draft_booster", label: "Draft booster" },
  { value: "set_booster", label: "Set booster" },
  { value: "singles", label: "Singles" },
];

type Copy = {
  id: number;
  source: string;
  finish: string;
  condition: string | null;
  addedAt: Date | null;
};

export function InventoryControls({
  printingId,
  initialCopies,
}: {
  printingId: string;
  initialCopies: Copy[];
}) {
  const [source, setSource] = useState<Source>("unknown");
  const [foil, setFoil] = useState(false);
  const [pending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);

  function add() {
    setError(null);
    startTransition(async () => {
      const result = await addCopyAction({
        printingId,
        source,
        finish: foil ? "foil" : "nonfoil",
        condition: "NM",
      });
      if (!result.ok) setError(result.error);
    });
  }

  function remove(itemId: number) {
    setError(null);
    startTransition(async () => {
      const result = await removeCopyAction({ itemId });
      if (!result.ok) setError(result.error);
    });
  }

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-border/60 bg-card/40 p-4">
        <h3 className="text-sm font-medium">Add a copy</h3>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Select
            value={source}
            onValueChange={(v) => setSource((v ?? "unknown") as Source)}
            disabled={pending}
          >
            <SelectTrigger className="h-9 w-44" aria-label="Source">
              <SelectValue placeholder="Source" />
            </SelectTrigger>
            <SelectContent className="max-h-72">
              {SOURCE_OPTIONS.map((opt) => (
                <SelectItem key={opt.value} value={opt.value}>
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <label className="flex items-center gap-1.5 text-sm text-muted-foreground">
            <input
              type="checkbox"
              checked={foil}
              onChange={(e) => setFoil(e.target.checked)}
              disabled={pending}
              className="h-4 w-4 rounded border-input"
            />
            Foil
          </label>
          <Button
            type="button"
            onClick={add}
            disabled={pending}
            size="sm"
            className="ml-auto"
          >
            <Plus className="mr-1 h-4 w-4" />
            Add copy
          </Button>
        </div>
        {error && <p className="mt-2 text-xs text-destructive">{error}</p>}
      </div>

      <div className="rounded-xl border border-border/60 bg-card/40">
        <div className="border-b border-border/60 p-4">
          <h3 className="text-sm font-medium">
            Owned copies{" "}
            <span className="text-muted-foreground">
              ({initialCopies.length})
            </span>
          </h3>
        </div>
        {initialCopies.length === 0 ? (
          <p className="px-4 py-6 text-center text-sm text-muted-foreground">
            No copies tracked yet.
          </p>
        ) : (
          <ul className="divide-y divide-border/60">
            {initialCopies.map((copy) => (
              <li
                key={copy.id}
                className="flex items-center justify-between gap-3 px-4 py-3 text-sm"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="capitalize">
                      {copy.source.replaceAll("_", " ")}
                    </span>
                    {copy.finish !== "nonfoil" && (
                      <span className="rounded border border-accent/40 bg-accent/15 px-1.5 text-[10px] uppercase tracking-wider text-accent">
                        {copy.finish}
                      </span>
                    )}
                    <span className="rounded bg-muted px-1.5 text-[10px] text-muted-foreground">
                      {copy.condition ?? "?"}
                    </span>
                  </div>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    Added{" "}
                    {copy.addedAt
                      ? new Date(copy.addedAt).toLocaleDateString()
                      : "—"}
                  </p>
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => remove(copy.id)}
                  disabled={pending}
                  aria-label="Remove copy"
                  className="h-8 w-8 text-muted-foreground hover:text-destructive"
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
