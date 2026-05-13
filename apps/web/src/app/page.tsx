import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { Logo } from "@/components/logo";
import { buttonVariants } from "@/components/ui/button";
import { auth } from "@/lib/auth";

export default async function HomePage() {
  const session = await auth();
  const signedIn = !!session?.user;

  return (
    <div className="mx-auto max-w-7xl px-6 py-24 sm:py-32">
      <section className="flex flex-col items-center gap-6 text-center">
        <Logo className="h-24 w-24" />
        <p className="font-heading text-lg italic tracking-wide text-muted-foreground sm:text-xl">
          MTG Inventory, powered by Computer Vision
        </p>
        <h1 className="text-balance text-4xl font-semibold tracking-tight sm:text-5xl">
          Track every printing.
          <br />
          <span className="text-muted-foreground">Scan, count, deckbuild.</span>
        </h1>
        <p className="mx-auto max-w-2xl text-balance text-muted-foreground">
          A personal inventory for Magic: The Gathering with photo-based card
          recognition and AI-assisted deck building.
        </p>
        <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
          {signedIn ? (
            <>
              <Link href="/titles" className={buttonVariants({ size: "lg" })}>
                Browse titles <ArrowRight className="ml-1 h-4 w-4" />
              </Link>
              <Link
                href="/scan"
                className={buttonVariants({ variant: "outline", size: "lg" })}
              >
                Scan a card
              </Link>
            </>
          ) : (
            <>
              <Link href="/signup" className={buttonVariants({ size: "lg" })}>
                Get started <ArrowRight className="ml-1 h-4 w-4" />
              </Link>
              <Link
                href="/login"
                className={buttonVariants({ variant: "outline", size: "lg" })}
              >
                Sign in
              </Link>
            </>
          )}
        </div>
      </section>
    </div>
  );
}
