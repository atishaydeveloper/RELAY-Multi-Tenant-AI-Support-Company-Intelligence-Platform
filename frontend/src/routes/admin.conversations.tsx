import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { Image as ImageIcon, ExternalLink } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { PageHeader } from "@/components/admin/PageHeader";
import { ActionBadge, SeverityBadge } from "@/components/admin/badges";
import { Badge } from "@/components/ui/badge";
import type { Conversation } from "@/lib/mock-data";
import { cn } from "@/lib/utils";
import { useCompany } from "@/lib/company-context";
import { fetchCompanyConversations } from "@/lib/admin-api";

export const Route = createFileRoute("/admin/conversations")({
  head: () => ({ meta: [
    { title: "Conversations — Relay" },
    { name: "description", content: "Review Relay customer conversations and support case details." },
    { property: "og:title", content: "Conversations — Relay" },
    { property: "og:description", content: "Review Relay customer conversations and support case details." },
    { property: "og:type", content: "website" },
    { name: "twitter:card", content: "summary" },
  ] }),
  validateSearch: (s: Record<string, unknown>): { id?: string } => (typeof s["id"] === "string" ? { id: s["id"] } : {}),
  component: Conversations,
});

const filters = ["All", "Escalated", "Open", "Resolved"] as const;

function Conversations() {
  const { active } = useCompany();
  const { id } = Route.useSearch();
  const [filter, setFilter] = useState<(typeof filters)[number]>("All");
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let ignore = false;
    setLoading(true);
    void fetchCompanyConversations(active.id)
      .then((res) => {
        if (!ignore) setConversations(res ?? []);
      })
      .catch((err) => {
        console.error("fetchCompanyConversations failed:", err);
      })
      .finally(() => {
        if (!ignore) setLoading(false);
      });
    return () => { ignore = true; };
  }, [active.id]);

  const list = conversations.filter((c) =>
    filter === "All" ? true : filter === "Escalated" ? c.escalated : filter === "Open" ? c.resolution === "unresolved" : c.resolution === "resolved");
  const sel = conversations.find((c) => c.id === id) ?? list[0] ?? conversations[0] ?? null;

  return (
    <>
      <PageHeader eyebrow="Inbox" title="Conversations">
        <div className="flex rounded-lg border bg-card p-1">
          {filters.map((f) => (
            <button key={f} onClick={() => setFilter(f)} className={cn("rounded-md px-3 py-1.5 text-sm", filter === f ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground")}>{f}</button>
          ))}
        </div>
      </PageHeader>

      {loading ? (
        <div className="rounded-xl border bg-card p-12 text-center text-muted-foreground shadow-soft">
          Loading conversations from database…
        </div>
      ) : conversations.length === 0 ? (
        <div className="rounded-xl border bg-card p-12 text-center text-muted-foreground shadow-soft">
          <p className="font-medium text-foreground">No conversations found</p>
          <p className="mt-1 text-sm">No customer conversations have been created for {active.name} yet.</p>
        </div>
      ) : !sel ? (
        <div className="rounded-xl border bg-card p-12 text-center text-muted-foreground shadow-soft">
          No conversations match the selected filter.
        </div>
      ) : (
        <div className="grid items-start gap-6 lg:grid-cols-[260px_1fr] 2xl:grid-cols-[300px_1fr_320px]">
          <ul className="no-scrollbar space-y-2 lg:max-h-[calc(100vh-11rem)] lg:overflow-y-auto lg:overscroll-contain">
            {list.map((c) => (
              <li key={c.id}>
                <Link to="/admin/conversations" search={{ id: c.id }}
                  className={cn("block rounded-xl border bg-card p-4 transition hover:border-primary", sel.id === c.id && "border-primary shadow-soft")}>
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-foreground">{c.customer}</span>
                    <span className="text-xs text-muted-foreground">{c.updated}</span>
                  </div>
                  <p className="mt-1 line-clamp-2 text-sm text-foreground/90 font-medium" title={c.subject}>
                    {c.subject}
                  </p>
                  <div className="mt-3 flex gap-1.5"><Badge variant="outline" className="font-normal">{c.intent}</Badge><SeverityBadge s={c.severity} /></div>
                </Link>
              </li>
            ))}
          </ul>

          <section className="flex min-h-[520px] lg:max-h-[calc(100vh-11rem)] flex-col rounded-xl border bg-paper">
            <div className="shrink-0 border-b p-5">
              <div className="flex items-center gap-2">
                <span className="font-mono text-xs text-muted-foreground">{sel.id}</span>
                {sel.escalated && <Badge variant="danger">Escalated</Badge>}
              </div>
              <h2 className="mt-1 text-2xl font-semibold leading-snug">{sel.subject}</h2>
              <p className="text-sm text-muted-foreground">{sel.customer} · {sel.email}</p>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain p-5">
              {sel.messages.map((m, i) => (
                <div key={i} className={cn("flex", m.role === "customer" ? "justify-start" : "justify-end")}>
                  <div
                    className={cn(
                      "max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed",
                      m.role === "customer"
                        ? "rounded-bl-md bg-card border shadow-sm text-foreground"
                        : "rounded-br-md bg-ink text-ink-foreground shadow-sm"
                    )}
                  >
                    {/* Render attached image if present */}
                    {(m.image || m.imageUrl) && (
                      <div className="mb-2.5 overflow-hidden rounded-xl border border-border/50 bg-black/10">
                        <a
                          href={m.image || m.imageUrl || "#"}
                          target="_blank"
                          rel="noreferrer"
                          className="group relative block"
                          title="Click to view full image"
                        >
                          <img
                            src={m.image || m.imageUrl || ""}
                            alt="Attached screenshot"
                            className="max-h-72 w-auto max-w-full rounded-lg object-contain transition group-hover:opacity-90"
                          />
                          <span className="absolute bottom-1.5 right-1.5 flex items-center gap-1 rounded bg-black/70 px-2 py-0.5 text-[11px] text-white">
                            <ImageIcon className="h-3 w-3" /> View image <ExternalLink className="h-2.5 w-2.5" />
                          </span>
                        </a>
                      </div>
                    )}

                    {/* Assistant formatted markdown */}
                    {m.role === "assistant" ? (
                      <div
                        className={cn(
                          "prose prose-sm max-w-none text-ink-foreground",
                          "[&_p]:mb-2 [&_p:last-child]:mb-0",
                          "[&_ul]:my-2 [&_ul]:list-disc [&_ul]:pl-5",
                          "[&_ol]:my-2 [&_ol]:list-decimal [&_ol]:pl-5",
                          "[&_li]:my-0.5",
                          "[&_h1]:text-base [&_h1]:font-semibold [&_h1]:my-2 [&_h1]:text-ink-foreground",
                          "[&_h2]:text-sm [&_h2]:font-semibold [&_h2]:my-2 [&_h2]:text-ink-foreground",
                          "[&_h3]:text-sm [&_h3]:font-semibold [&_h3]:my-1.5 [&_h3]:text-ink-foreground",
                          "[&_a]:text-accent [&_a]:underline",
                          "[&_blockquote]:my-2 [&_blockquote]:border-l-2 [&_blockquote]:border-ink-foreground/30 [&_blockquote]:pl-3 [&_blockquote]:text-ink-foreground/80",
                          "[&_code]:rounded [&_code]:bg-white/10 [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-xs",
                          "[&_pre]:my-2 [&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:bg-black/20 [&_pre]:p-3",
                          "[&_strong]:text-ink-foreground [&_strong]:font-semibold",
                        )}
                      >
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {m.text}
                        </ReactMarkdown>
                      </div>
                    ) : (
                      <div className="whitespace-pre-wrap break-words">{m.text}</div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>

          <aside className="space-y-4 lg:col-span-2 lg:grid lg:grid-cols-2 lg:gap-4 lg:space-y-0 2xl:col-span-1 2xl:block 2xl:space-y-4">
            <Panel title="Case state">
              <Row k="Intent" v={sel.intent} />
              <Row k="Severity" v={<SeverityBadge s={sel.severity} />} />
              <Row k="Next action" v={<ActionBadge a={sel.action} />} />
              <Row k="Resolution" v={<span className="capitalize">{sel.resolution}</span>} />
              <Row k="Satisfaction" v={<span className="capitalize">{sel.satisfaction}</span>} />
            </Panel>
            <Panel title="Reasoning"><p className="text-sm leading-relaxed text-muted-foreground">{sel.reasoning}</p></Panel>
            <Panel title="Collected">
              <ul className="space-y-1 text-sm">{(sel.collected || []).map((x) => <li key={x}>• {x}</li>)}</ul>
              {(sel.gaps?.length ?? 0) > 0 && (<><p className="eyebrow mt-3 mb-1">Still needed</p><ul className="space-y-1 text-sm text-destructive">{(sel.gaps || []).map((x) => <li key={x}>• {x}</li>)}</ul></>)}
            </Panel>
            {sel.searchQuery && (
              <Panel title="Evidence">
                <p className="mb-3 rounded-md bg-muted px-2 py-1.5 font-mono text-xs">“{sel.searchQuery}”</p>
                <ul className="space-y-2">{sel.evidence?.map((e) => (
                  <li key={e.section} className="rounded-lg border bg-card p-2.5 text-sm">
                    <div className="flex items-center justify-between gap-2"><span className="font-medium">{e.doc}</span><Badge variant={e.relevance === "high" ? "success" : "warning"} className="font-normal">{e.relevance}</Badge></div>
                    <p className="mt-0.5 font-mono text-xs text-muted-foreground">{e.section} · p.{e.pages}</p>
                  </li>))}
                </ul>
              </Panel>
            )}
          </aside>
        </div>
      )}
    </>
  );
}

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return <div className="rounded-xl border bg-card p-4 shadow-soft"><p className="eyebrow mb-3">{title}</p>{children}</div>;
}
function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return <div className="flex items-center justify-between py-1 text-sm"><span className="text-muted-foreground">{k}</span><span>{v}</span></div>;
}
