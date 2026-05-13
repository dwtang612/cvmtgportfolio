"use client";

import Link from "next/link";
import { useActionState } from "react";

import { signUpAction, type AuthFormState } from "@/app/(auth)/actions";
import { Logo } from "@/components/logo";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

export default function SignUpPage() {
  const [state, formAction, pending] = useActionState<
    AuthFormState | undefined,
    FormData
  >(signUpAction, undefined);

  return (
    <div className="w-full space-y-10">
      <header className="space-y-4 text-center">
        <Logo className="mx-auto h-12 w-12" />
        <div className="space-y-1.5">
          <h1 className="text-2xl tracking-tight">Create your account</h1>
          <p className="text-sm text-muted-foreground">
            Track every printing. Scan, count, deckbuild.
          </p>
        </div>
      </header>

      <form action={formAction} className="space-y-5">
        <div className="space-y-1.5">
          <Label htmlFor="name" className="text-xs uppercase tracking-wider">
            Name
          </Label>
          <Input
            id="name"
            name="name"
            type="text"
            autoComplete="name"
            required
            className="h-11"
          />
          {state?.fieldErrors?.name && (
            <p className="text-xs text-destructive">
              {state.fieldErrors.name}
            </p>
          )}
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="email" className="text-xs uppercase tracking-wider">
            Email
          </Label>
          <Input
            id="email"
            name="email"
            type="email"
            autoComplete="email"
            required
            className="h-11"
          />
          {state?.fieldErrors?.email && (
            <p className="text-xs text-destructive">
              {state.fieldErrors.email}
            </p>
          )}
        </div>

        <div className="space-y-1.5">
          <Label
            htmlFor="password"
            className="text-xs uppercase tracking-wider"
          >
            Password
          </Label>
          <Input
            id="password"
            name="password"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            className="h-11"
          />
          <p className="text-xs text-muted-foreground">
            At least 8 characters.
          </p>
          {state?.fieldErrors?.password && (
            <p className="text-xs text-destructive">
              {state.fieldErrors.password}
            </p>
          )}
        </div>

        {state?.error && (
          <p className="text-sm text-destructive">{state.error}</p>
        )}

        <Button
          type="submit"
          size="lg"
          className="w-full"
          disabled={pending}
        >
          {pending ? "Creating account..." : "Create account"}
        </Button>
      </form>

      <p className="text-center text-sm text-muted-foreground">
        Already have an account?{" "}
        <Link
          href="/login"
          className="font-medium text-foreground underline-offset-4 hover:underline"
        >
          Sign in
        </Link>
      </p>
    </div>
  );
}
