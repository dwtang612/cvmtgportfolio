import { Fragment } from "react";

import { cn } from "@/lib/utils";

const SYMBOL_TO_CLASS: Record<string, string> = {
  W: "ms-w",
  U: "ms-u",
  B: "ms-b",
  R: "ms-r",
  G: "ms-g",
  C: "ms-c",
  S: "ms-s",
  X: "ms-x",
  Y: "ms-y",
  Z: "ms-z",
  T: "ms-tap",
  Q: "ms-untap",
  E: "ms-e",
  P: "ms-p",
};

function symbolToClass(raw: string): string | null {
  const sym = raw.toUpperCase();
  if (/^[0-9]+$/.test(sym)) return `ms-${sym}`;
  if (sym.includes("/")) {
    return `ms-${sym.toLowerCase().replaceAll("/", "")}`;
  }
  return SYMBOL_TO_CLASS[sym] ?? null;
}

/**
 * Renders a mana cost string like "{2}{U}{R}" or "{X}{B/G}" as Keyrune icons.
 * Unknown symbols fall back to plain text in braces.
 */
export function ManaCost({
  cost,
  className,
  shadow = true,
}: {
  cost: string | null | undefined;
  className?: string;
  shadow?: boolean;
}) {
  if (!cost) return null;
  const parts = cost.match(/\{[^}]+\}/g) ?? [];
  return (
    <span className={cn("inline-flex items-center gap-0.5", className)}>
      {parts.map((token, i) => {
        const inner = token.slice(1, -1);
        const klass = symbolToClass(inner);
        if (!klass) {
          return (
            <span key={i} className="font-mono text-xs">
              {token}
            </span>
          );
        }
        return (
          <Fragment key={i}>
            <i
              className={cn(
                "ms ms-cost",
                klass,
                shadow && "ms-shadow",
              )}
              aria-label={inner}
            />
          </Fragment>
        );
      })}
    </span>
  );
}
