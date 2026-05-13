import Link from "next/link";
import { LogOut } from "lucide-react";

import { signOutAction } from "@/app/(auth)/actions";
import { Logo } from "@/components/logo";
import { Button, buttonVariants } from "@/components/ui/button";
import { auth } from "@/lib/auth";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/titles", label: "Titles" },
  { href: "/inventory", label: "Inventory" },
  { href: "/scan", label: "Scan" },
  { href: "/decks", label: "Decks" },
];

export async function SiteHeader() {
  const session = await auth();
  const signedIn = !!session?.user;

  return (
    <header className="sticky top-0 z-40 border-b border-border/60 bg-background/80 backdrop-blur supports-[backdrop-filter]:bg-background/60">
      <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-6 px-6">
        <Link
          href="/"
          className="group flex items-center gap-2 font-semibold tracking-tight"
        >
          <Logo className="h-5 w-5 transition-transform group-hover:rotate-12" />
          <span className="text-foreground">MTG Portfolio</span>
        </Link>

        {signedIn ? (
          <nav className="flex items-center gap-1 text-sm">
            {NAV.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                className={cn(
                  "rounded-md px-3 py-1.5 text-muted-foreground transition-colors",
                  "hover:bg-accent hover:text-foreground",
                )}
              >
                {item.label}
              </Link>
            ))}
            <div className="ml-2 flex items-center gap-2 border-l border-border/60 pl-3 text-muted-foreground">
              <span className="hidden text-xs sm:inline">
                {session.user?.name ?? session.user?.email}
              </span>
              <form action={signOutAction}>
                <Button
                  type="submit"
                  variant="ghost"
                  size="icon"
                  aria-label="Sign out"
                  className="h-8 w-8"
                >
                  <LogOut className="h-4 w-4" />
                </Button>
              </form>
            </div>
          </nav>
        ) : (
          <div className="flex items-center gap-2 text-sm">
            <Link href="/login" className={buttonVariants({ variant: "ghost" })}>
              Sign in
            </Link>
            <Link href="/signup" className={buttonVariants()}>
              Sign up
            </Link>
          </div>
        )}
      </div>
    </header>
  );
}
