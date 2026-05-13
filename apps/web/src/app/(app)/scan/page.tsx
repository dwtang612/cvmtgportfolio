import { ScanLine } from "lucide-react";

export const metadata = { title: "Scan — MTG Portfolio" };

export default function ScanPage() {
  return (
    <div className="mx-auto max-w-3xl px-6 py-16">
      <header className="mb-8">
        <h1 className="text-2xl font-semibold tracking-tight">Scan a card</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          Take a photo or upload an image. The CV service will identify the
          card, and you can confirm before it lands in your inventory.
        </p>
      </header>

      <div className="flex flex-col items-center gap-4 rounded-xl border border-dashed border-border/60 bg-card/30 p-12 text-center">
        <ScanLine className="h-10 w-10 text-muted-foreground" />
        <div>
          <p className="text-sm font-medium">CV service not wired yet</p>
          <p className="mt-1 text-xs text-muted-foreground">
            The FastAPI recognizer in <code>apps/cv</code> will be connected
            here in the next iteration.
          </p>
        </div>
      </div>
    </div>
  );
}
