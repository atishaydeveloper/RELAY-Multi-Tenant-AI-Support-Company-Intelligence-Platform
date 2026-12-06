import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowRight, BookOpen, Building2, GitBranch, MessagesSquare, Headphones } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ChatBubble } from "@/components/support/ChatBubble";
import { useCompany } from "@/lib/company-context";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "Relay — Hosted AI Support & Company Intelligence" },
      { name: "description", content: "Instant KB-grounded support for customers. Live prompt control, escalation auditing, and GraphRAG intelligence for your company." },
      { property: "og:title", content: "Relay — Hosted AI Support & Company Intelligence" },
      { property: "og:description", content: "Instant KB-grounded support for customers. Live prompt control, escalation auditing, and GraphRAG intelligence for your company." },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary_large_image" },
    ],
  }),
  component: Index,
});

const flow = [
  { icon: MessagesSquare, t: "Understand", d: "Classifies the request and reads screenshots." },
  { icon: GitBranch, t: "Reason", d: "Tracks what's known, what's missing and how serious it is." },
  { icon: BookOpen, t: "Answer from your docs", d: "Searches your knowledge base and cites sources." },
  { icon: Building2, t: "Hand over", d: "Emails your team with the full case when needed." },
];

function Index() {
  const { companies, active } = useCompany();

  return (
    <div className="min-h-screen paper-grain">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-6">
        <span className="font-display text-2xl font-semibold">Relay<span className="text-accent">.</span></span>
        <nav className="flex gap-2">
          <Button variant="ghost" asChild><Link to="/support" search={{ company: active.id }}>Customer view</Link></Button>
          <Button asChild><Link to="/admin">Admin console</Link></Button>
        </nav>
      </header>
      <main className="mx-auto max-w-6xl px-6 pb-24 pt-12">
        <p className="eyebrow mb-5">Hosted AI support · company intelligence</p>
        <h1 className="max-w-3xl text-5xl leading-[1.05] md:text-7xl">
          Your knowledge base, <em className="text-primary">turned into</em> a support desk.
        </h1>
        <p className="mt-6 max-w-xl text-lg text-muted-foreground">
          Instant KB-grounded support for customers. Live prompt control, escalation auditing, and GraphRAG intelligence for your company.
        </p>
        <div className="mt-8 flex flex-wrap gap-3">
          <Button size="lg" asChild><Link to="/support" search={{ company: active.id }}>Try customer chat <ArrowRight className="h-4 w-4" /></Link></Button>
          <Button size="lg" variant="outline" asChild><Link to="/admin">Open admin console</Link></Button>
        </div>

        {/* Company Selection Dashboard */}
        <section className="mt-20">
          <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
            <div>
              <p className="eyebrow mb-1">Company Support Portals</p>
              <h2 className="text-3xl font-semibold">Select a company to reach out</h2>
            </div>
            <p className="max-w-md text-sm text-muted-foreground">
              Choose the company you want to contact. Each company has its own isolated knowledge base, brand guidelines, and escalation workflows.
            </p>
          </div>
          <div className="grid gap-6 md:grid-cols-2">
            {companies.map((c) => (
              <div
                key={c.id}
                className="group relative flex flex-col justify-between rounded-2xl border bg-card p-6 shadow-soft transition-all duration-200 hover:-translate-y-1 hover:border-primary hover:shadow-md"
              >
                <div>
                  <div className="flex items-center justify-between">
                    <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-accent font-display text-2xl font-bold text-accent-foreground shadow-sm">
                      {c.name[0]}
                    </div>
                    <span className="font-mono text-xs rounded-full border bg-muted/80 px-2.5 py-1 text-muted-foreground">
                      {c.domain}
                    </span>
                  </div>
                  <h3 className="mt-4 text-2xl font-semibold tracking-tight group-hover:text-primary transition-colors">
                    {c.name}
                  </h3>
                  <p className="mt-1 text-sm text-muted-foreground">
                    {c.tagline}
                  </p>
                  <div className="mt-4 rounded-xl border bg-muted/40 p-3.5 text-xs text-muted-foreground">
                    <p className="line-clamp-2 italic">“{c.greeting}”</p>
                  </div>
                </div>
                <div className="mt-6 flex items-center justify-between border-t pt-4">
                  <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Headphones className="h-3.5 w-3.5" />
                    <span>{c.supportEmail}</span>
                  </div>
                  <Button size="sm" asChild>
                    <Link to="/support" search={{ company: c.id }}>
                      Reach Out <ArrowRight className="ml-1.5 h-3.5 w-3.5" />
                    </Link>
                  </Button>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* How Relay Works */}
        <div className="mt-20">
          <p className="eyebrow mb-4">Architecture & Capabilities</p>
          <div className="grid gap-px overflow-hidden rounded-2xl border bg-border md:grid-cols-4">
            {flow.map((f, i) => (
              <div key={f.t} className="bg-card p-6">
                <div className="mb-6 flex items-center justify-between">
                  <f.icon className="h-5 w-5 text-primary" />
                  <span className="font-mono text-xs text-muted-foreground">0{i + 1}</span>
                </div>
                <h3 className="text-xl">{f.t}</h3>
                <p className="mt-2 text-sm text-muted-foreground">{f.d}</p>
              </div>
            ))}
          </div>
        </div>
      </main>
      <ChatBubble />
    </div>
  );
}
