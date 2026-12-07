import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { customerAuth } from "@/lib/customer-auth";
import { DemoPreviewBanner } from "@/components/DemoPreviewBanner";

export function SignInCard() {
  const [mode, setMode] = useState<"in" | "up">("in");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setNote(null);
    const auth = customerAuth().auth;
    const { data, error } = mode === "in"
      ? await auth.signInWithPassword({ email, password })
      : await auth.signUp({ email, password });
    setBusy(false);
    if (error) setNote(error.message);
    else if (mode === "up" && !data.session) setNote("Check your email to confirm your account, then sign in.");
  }

  return (
    <div className="flex h-full items-center justify-center bg-paper p-6">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-2xl border bg-card p-6 shadow-soft">
        <div>
          <h2 className="text-2xl">{mode === "in" ? "Sign in to chat" : "Create an account"}</h2>
          <p className="mt-1 text-sm text-muted-foreground">So we can keep your conversations safe and pick up where you left off.</p>
        </div>
        <DemoPreviewBanner surface="customer" />
        <Input type="email" required placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} aria-label="Email" />
        <Input type="password" required minLength={6} placeholder="Password" value={password} onChange={(e) => setPassword(e.target.value)} aria-label="Password" />
        {note && <p className="text-sm text-muted-foreground">{note}</p>}
        <Button type="submit" className="w-full" disabled={busy}>{busy ? "Please wait…" : mode === "in" ? "Sign in" : "Sign up"}</Button>
        <button type="button" onClick={() => { setMode(mode === "in" ? "up" : "in"); setNote(null); }} className="w-full text-sm text-primary">
          {mode === "in" ? "New here? Create an account" : "Already have an account? Sign in"}
        </button>
      </form>
    </div>
  );
}
