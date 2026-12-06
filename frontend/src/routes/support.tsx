import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useEffect } from "react";
import { Building2, Check, Headphones, ShieldCheck } from "lucide-react";
import { ChatPanel } from "@/components/support/ChatPanel";
import { useCompany } from "@/lib/company-context";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/support")({
  head: () => ({
    meta: [
      { title: "Customer support view — Relay" },
      { name: "description", content: "Select a hosted company and chat with its KB-grounded AI support assistant." },
      { property: "og:title", content: "Customer support view — Relay" },
      { property: "og:description", content: "Select a hosted company and get help with orders, delivery, billing, or technical issues." },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary" },
    ],
  }),
  validateSearch: (s: Record<string, unknown>): { company?: string } =>
    typeof s["company"] === "string" ? { company: s["company"] } : {},
  component: SupportPage,
});

function SupportPage() {
  const { company } = Route.useSearch();
  const navigate = useNavigate({ from: "/support" });
  const { active, setActiveId, companies } = useCompany();

  useEffect(() => {
    if (company && companies.some((c) => c.id === company)) {
      setActiveId(company);
    }
  }, [company, companies, setActiveId]);

  const selectCompany = (companyId: string) => {
    setActiveId(companyId);
    void navigate({ search: { company: companyId }, replace: true });
  };

  return (
    <div className="grid h-screen grid-rows-[auto_1fr] bg-background md:grid-cols-[340px_1fr] md:grid-rows-1">
      <aside className="no-scrollbar flex flex-col justify-between gap-6 overflow-y-auto bg-ink p-5 text-ink-foreground md:p-7">
        <div className="space-y-6">
          <div className="flex items-center justify-between gap-2">
            <Link to="/" className="eyebrow !text-ink-foreground/70 hover:!text-ink-foreground">
              ← Relay home
            </Link>
            <Link to="/admin" className="text-xs text-ink-foreground/60 underline-offset-4 hover:text-ink-foreground hover:underline">
              Company console
            </Link>
          </div>

          {/* Active Company Header */}
          <div className="flex items-start gap-3.5">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-accent font-display text-2xl font-semibold text-accent-foreground">
              {active.name[0]}
            </div>
            <div className="min-w-0">
              <h1 className="truncate text-2xl md:text-3xl">{active.name} Help</h1>
              <p className="mt-1 line-clamp-2 text-xs leading-relaxed opacity-75">{active.tagline}</p>
            </div>
          </div>

          {/* Hosted Company Picker */}
          <div>
            <div className="mb-2.5 flex items-center justify-between text-[11px] uppercase tracking-wider text-ink-foreground/60">
              <span className="flex items-center gap-1.5 font-medium">
                <Building2 className="h-3.5 w-3.5" /> Select a company ({companies.length})
              </span>
            </div>

            {/* Mobile horizontal selector */}
            <div className="flex gap-2 overflow-x-auto pb-1 md:hidden">
              {companies.map((c) => {
                const isSelected = c.id === active.id;
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => selectCompany(c.id)}
                    className={cn(
                      "flex shrink-0 items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium transition",
                      isSelected
                        ? "border-accent bg-accent text-accent-foreground"
                        : "border-white/15 bg-white/5 text-ink-foreground/80 hover:bg-white/10",
                    )}
                  >
                    <span className="font-display font-semibold">{c.name[0]}</span>
                    <span>{c.name}</span>
                  </button>
                );
              })}
            </div>

            {/* Desktop rich company list */}
            <div className="hidden space-y-2 md:block">
              {companies.map((c) => {
                const isSelected = c.id === active.id;
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => selectCompany(c.id)}
                    className={cn(
                      "w-full rounded-xl border p-3 text-left transition",
                      isSelected
                        ? "border-accent/80 bg-white/10 shadow-sm"
                        : "border-white/10 bg-white/[0.03] hover:border-white/25 hover:bg-white/[0.07]",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2.5">
                        <span
                          className={cn(
                            "flex h-7 w-7 shrink-0 items-center justify-center rounded-lg font-display text-sm font-semibold",
                            isSelected ? "bg-accent text-accent-foreground" : "bg-white/10 text-ink-foreground",
                          )}
                        >
                          {c.name[0]}
                        </span>
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-ink-foreground">{c.name}</p>
                          <p className="truncate font-mono text-[11px] text-ink-foreground/55">{c.domain}</p>
                        </div>
                      </div>
                      {isSelected && <Check className="h-4 w-4 shrink-0 text-accent" />}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        <div className="hidden space-y-3 border-t border-white/10 pt-5 text-xs opacity-80 md:block">
          <p className="flex gap-2">
            <ShieldCheck className="h-4 w-4 shrink-0 text-accent" />
            <span>Answers come strictly from {active.name}&apos;s active knowledge base.</span>
          </p>
          <p className="flex gap-2">
            <Headphones className="h-4 w-4 shrink-0 text-accent" />
            <span>Need a human? Unresolved issues escalate to {active.supportEmail || "the support team"}.</span>
          </p>
        </div>
      </aside>
      <main className="mx-auto flex h-full min-h-0 w-full max-w-3xl flex-col">
        <ChatPanel />
      </main>
    </div>
  );
}
