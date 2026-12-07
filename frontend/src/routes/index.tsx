import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { ArrowDown, ArrowRight, ArrowUpRight, Network, Pause, Play } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ChatBubble } from "@/components/support/ChatBubble";
import { useCompany } from "@/lib/company-context";
import { isDemoPreview } from "@/lib/demo-mode";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "Relay — Hosted AI Support & Company Intelligence" },
      {
        name: "description",
        content:
          "Instant KB-grounded support for customers. Live prompt control, escalation auditing, and GraphRAG intelligence for your company.",
      },
      { property: "og:title", content: "Relay — Hosted AI Support & Company Intelligence" },
      {
        property: "og:description",
        content:
          "Instant KB-grounded support for customers. Live prompt control, escalation auditing, and GraphRAG intelligence for your company.",
      },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary_large_image" },
    ],
  }),
  component: Index,
});

const showcaseTabs = [
  {
    id: "graph",
    label: "Intelligence Graph",
    src: "/showcase/intelligence-explorer.jpg",
    alt: "Relay Support Intelligence Explorer showing connected issue graph and AI analyst answer",
    caption: "Explore connected issues, product friction, and ask natural-language questions backed by real tickets.",
  },
  {
    id: "overview",
    label: "Blind Spots & Gaps",
    src: "/showcase/intelligence-overview.jpg",
    alt: "Relay Support Intelligence overview separating Knowledge Gaps from User Reply Gaps",
    caption: "Separate missing documentation from customer reply habits—and draft knowledge base patches in one click.",
  },
  {
    id: "customer",
    label: "Customer View",
    src: "/showcase/customer-view.jpg",
    alt: "Relay Customer Support View with hosted company switcher and screenshot troubleshooting",
    caption: "Customers switch between hosted companies, attach screenshots, and get grounded help or clean escalations.",
  },
  {
    id: "knowledge",
    label: "Knowledge & Auto-RAG",
    src: "/showcase/knowledge-base.png",
    alt: "Relay Knowledge Base console showing automatic PDF indexing, searchable sections, and instant active/inactive toggles",
    caption: "Upload any company PDF and Relay automatically builds an isolated semantic search index ready to cite in chat.",
  },
  {
    id: "prompts",
    label: "Prompt Studio",
    src: "/showcase/agent-prompts.jpg",
    alt: "Relay Agent Prompts Studio showing customizable specialist stages and live preview",
    caption: "Customize every specialist stage per company with instant brand preview and zero code deploys.",
  },
] as const;

const ragAutoSteps = [
  "Upload PDF",
  "Parse Sections & Pages",
  "Auto-Build Search Index",
  "Cite Live Answers",
];

const flatTicketsBefore = [
  { id: "#CRK-891", subject: "Login failed banner on Safari", status: "Escalated", note: "No doc link" },
  { id: "#CRK-892", subject: "UPI deducted, order still Pending", status: "Escalated", note: "Root cause buried" },
  { id: "#CRK-893", subject: "Just said 'hi' then left chat", status: "Closed", note: "Logged as unresolved" },
  { id: "#CRK-894", subject: "Mobile checkout layout overlapping", status: "Escalated", note: "Isolated transcript" },
];

const graphSignalsAfter = [
  {
    tag: "Normalized Issue · Payments",
    tagClass: "bg-rose-500/10 text-rose-700 border-rose-500/20",
    title: "payment-charged-order-pending",
    summary: "Linked across Billing & OMS order reconciliation → 1 escalation routed to Billing Support.",
  },
  {
    tag: "Knowledge Gap · Fix Your Docs",
    tagClass: "bg-amber-500/15 text-amber-800 border-amber-500/25",
    title: "signin-login-failure blind spot",
    summary: "Detected repeated auth escalations with no internal server playbook → 1-click KB patch drafted.",
  },
  {
    tag: "Customer Reply Gap · Follow-up Flow",
    tagClass: "bg-teal-500/15 text-teal-800 border-teal-500/25",
    title: "unanswered_followup pattern",
    summary: "Reveals customers skip device/browser checks—helping ops simplify clarifying prompts.",
  },
];

const architectureSpecs = [
  {
    index: "01 / ISOLATION",
    title: "Dedicated boundary for every company",
    body: "Each hosted organization runs with its own isolated knowledge base, branding, and dedicated company graph—zero cross-tenant bleed.",
  },
  {
    index: "02 / CONTROL",
    title: "Live specialist prompt & KB studio",
    body: "Upload company PDFs and customize how every support specialist reasons, asks follow-ups, and escalates—all in real time.",
  },
  {
    index: "03 / INTELLIGENCE",
    title: "Grounded answers backed by real tickets",
    body: "Leadership questions combine exact support metrics with deep graph traversal—every answer cites clickable customer cases.",
  },
];

function Index() {
  const { active, companies } = useCompany();
  const [activeTab, setActiveTab] = useState<(typeof showcaseTabs)[number]["id"]>("graph");
  const [storyMode, setStoryMode] = useState<"before" | "after">("after");
  const [autoCycle, setAutoCycle] = useState(true);
  const [graphViewMode, setGraphViewMode] = useState<"live" | "schema">("live");

  useEffect(() => {
    if (!autoCycle) return;
    const timer = window.setInterval(() => {
      setStoryMode((prev) => (prev === "before" ? "after" : "before"));
    }, 4500);
    return () => window.clearInterval(timer);
  }, [autoCycle]);

  const currentTab = showcaseTabs.find((t) => t.id === activeTab) ?? showcaseTabs[0];

  return (
    <div className="min-h-screen paper-grain">
      {/* Sticky Quiet Navigation */}
      <header className="sticky top-0 z-40 border-b border-border/60 bg-background/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <Link to="/" className="font-display text-2xl font-semibold tracking-tight">
              Relay<span className="text-accent">.</span>
            </Link>
            {isDemoPreview() && (
              <span className="hidden rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-amber-800 sm:inline-flex">
                UI Showcase Preview
              </span>
            )}
          </div>
          <nav className="flex items-center gap-2 sm:gap-3">
            <Button variant="ghost" size="sm" asChild>
              <Link to="/support">Customer view</Link>
            </Button>
            <Button variant="ghost" size="sm" asChild className="hidden sm:inline-flex">
              <Link to="/admin/intelligence">Intelligence graph</Link>
            </Button>
            <Button size="sm" asChild>
              <Link to="/admin">Company console</Link>
            </Button>
          </nav>
        </div>
      </header>

      <main>
        {/* ACT 0: HERO — Spacious Editorial Opening */}
        <section className="mx-auto max-w-6xl px-6 pb-24 pt-20 md:pb-36 md:pt-32">
          <div className="mx-auto max-w-4xl text-center">
            <p className="eyebrow mb-6">Relay · Hosted AI Support &amp; Company Intelligence</p>
            <h1 className="text-5xl font-normal leading-[1.03] tracking-tight md:text-7xl lg:text-[5.25rem]">
              Support conversations end.
              <br />
              <em className="text-primary">Product intelligence</em> shouldn&apos;t.
            </h1>
            <p className="mx-auto mt-8 max-w-2xl text-lg leading-relaxed text-muted-foreground md:text-xl">
              Instant KB-grounded support for customers. Live prompt control, escalation auditing, and knowledge graph
              intelligence for your company.
            </p>
            <div className="mt-10 flex flex-wrap items-center justify-center gap-3.5">
              <Button size="lg" className="rounded-full px-7" asChild>
                <Link to="/admin/intelligence">
                  Explore Support Intelligence <ArrowRight className="h-4 w-4" />
                </Link>
              </Button>
              <Button size="lg" variant="outline" className="rounded-full px-7" asChild>
                <Link to="/support">Enter customer view</Link>
              </Button>
              <Link
                to="/admin"
                className="inline-flex items-center gap-1 px-2 text-sm font-medium text-muted-foreground transition hover:text-foreground"
              >
                Company console <ArrowUpRight className="h-4 w-4" />
              </Link>
            </div>
          </div>

          <div className="mt-24 flex items-center justify-between border-t pt-6 text-xs text-muted-foreground md:mt-32">
            <span className="font-mono uppercase tracking-widest">
              Hosting {companies.length} companies · Dual-Surface Support &amp; Intelligence
            </span>
            <a
              href="#before-after"
              className="inline-flex items-center gap-1.5 font-mono uppercase tracking-widest transition hover:text-foreground"
            >
              See the shift <ArrowDown className="h-3.5 w-3.5" />
            </a>
          </div>
        </section>

        {/* ACT 1: LIVE ANIMATED BEFORE VS. AFTER */}
        <section id="before-after" className="border-t bg-paper py-24 md:py-36">
          <div className="mx-auto max-w-6xl px-6">
            <div className="flex flex-wrap items-end justify-between gap-6">
              <div className="max-w-2xl">
                <p className="eyebrow mb-4">01 · Before &amp; After Relay</p>
                <h2 className="text-4xl leading-[1.08] md:text-5xl">
                  Traditional desks log tickets. Relay reveals why they happen.
                </h2>
              </div>

              {/* Animated Mode Toggle */}
              <div className="flex items-center gap-2">
                <div className="inline-flex rounded-full border bg-background p-1 shadow-soft">
                  <button
                    type="button"
                    onClick={() => {
                      setStoryMode("before");
                      setAutoCycle(false);
                    }}
                    className={cn(
                      "rounded-full px-4 py-1.5 text-xs font-medium transition-all",
                      storyMode === "before"
                        ? "bg-muted-foreground/15 text-foreground"
                        : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    Before Relay
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setStoryMode("after");
                      setAutoCycle(false);
                    }}
                    className={cn(
                      "rounded-full px-4 py-1.5 text-xs font-medium transition-all",
                      storyMode === "after"
                        ? "bg-ink text-ink-foreground shadow-sm"
                        : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    With Relay
                  </button>
                </div>
                <button
                  type="button"
                  onClick={() => setAutoCycle((a) => !a)}
                  aria-label={autoCycle ? "Pause comparison cycle" : "Play comparison cycle"}
                  className="flex h-8 w-8 items-center justify-center rounded-full border bg-background text-muted-foreground transition hover:text-foreground"
                  title={autoCycle ? "Auto-cycling every 4.5s" : "Resume auto-cycle"}
                >
                  {autoCycle ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                </button>
              </div>
            </div>

            {/* Live Stage */}
            <div className="mt-12 rounded-2xl border bg-card p-6 shadow-soft md:p-10">
              {storyMode === "before" ? (
                <div key="before" className="animate-rise space-y-6">
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b pb-4">
                    <div>
                      <p className="font-mono text-xs uppercase tracking-wider text-muted-foreground">
                        Legacy Ticketing Log · 4 Disconnected Rows
                      </p>
                      <p className="mt-1 text-sm text-muted-foreground">
                        Closed or escalated without connecting docs, features, or user follow-up friction.
                      </p>
                    </div>
                    <span className="rounded-full border px-3 py-1 font-mono text-xs text-muted-foreground">
                      Root causes: Unknown
                    </span>
                  </div>

                  <div className="divide-y rounded-xl border bg-background/60">
                    {flatTicketsBefore.map((t) => (
                      <div key={t.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5 text-sm">
                        <div className="flex items-center gap-3">
                          <span className="font-mono text-xs text-muted-foreground">{t.id}</span>
                          <span className="text-foreground/85">{t.subject}</span>
                        </div>
                        <div className="flex items-center gap-3">
                          <span className="text-xs text-muted-foreground">{t.note}</span>
                          <span className="rounded-md bg-muted px-2 py-0.5 font-mono text-[11px] text-muted-foreground">
                            {t.status}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <div key="after" className="animate-rise space-y-6">
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b pb-4">
                    <div>
                      <p className="font-mono text-xs uppercase tracking-wider text-primary">
                        Relay Intelligence Layer · Structured Cause &amp; Action
                      </p>
                      <p className="mt-1 text-sm text-muted-foreground">
                        Same 4 chats automatically clustered into product issues, KB blind spots, and reply behavior.
                      </p>
                    </div>
                    <span className="rounded-full border border-primary/25 bg-primary/10 px-3 py-1 font-mono text-xs text-primary">
                      Actionable signals ready
                    </span>
                  </div>

                  <div className="grid gap-5 md:grid-cols-3">
                    {graphSignalsAfter.map((sig) => (
                      <div key={sig.title} className="rounded-xl border bg-background p-5">
                        <span
                          className={cn(
                            "inline-block rounded-full border px-2.5 py-0.5 font-mono text-[11px]",
                            sig.tagClass,
                          )}
                        >
                          {sig.tag}
                        </span>
                        <h3 className="mt-3 font-mono text-sm font-semibold text-foreground">{sig.title}</h3>
                        <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{sig.summary}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </section>

        {/* ACT 2: CUSTOMER EXPERIENCE WITH REAL PRODUCT SCREENSHOT */}
        <section className="border-t py-24 md:py-36">
          <div className="mx-auto grid max-w-6xl items-center gap-12 px-6 lg:grid-cols-12 lg:gap-16">
            <div className="lg:col-span-5">
              <p className="eyebrow mb-4">02 · Customer Experience</p>
              <h2 className="text-4xl leading-[1.08] md:text-5xl">
                Pick a company. Ask across topics in one thread.
              </h2>
              <p className="mt-5 text-base leading-relaxed text-muted-foreground">
                Inside Customer View, users choose from hosted brands, upload payment or UI screenshots, and get
                answers strictly grounded in that company&apos;s active help articles. Unresolved cases hand off with a
                full structured brief.
              </p>
              <div className="mt-8">
                <Button variant="outline" size="lg" className="rounded-full px-6" asChild>
                  <Link to="/support" search={{ company: active.id }}>
                    Try customer view <ArrowRight className="h-4 w-4" />
                  </Link>
                </Button>
              </div>
            </div>

            <div className="lg:col-span-7">
              <div className="overflow-hidden rounded-2xl border bg-card shadow-lift">
                <img
                  src="/showcase/customer-view.jpg"
                  alt="Relay Customer View showing company selection sidebar, screenshot diagnosis, and escalation brief"
                  className="w-full object-cover object-top transition-transform duration-500 hover:scale-[1.015]"
                />
              </div>
            </div>
          </div>
        </section>

        {/* ACT 3: DARK INK CHAPTER — Company Operations & Intelligence Graph */}
        <section className="bg-ink py-28 text-ink-foreground md:py-40">
          <div className="mx-auto max-w-6xl px-6">
            <div className="flex flex-wrap items-end justify-between gap-6">
              <div className="max-w-3xl">
                <p className="eyebrow mb-4 !text-accent">03 · Company Operations &amp; Intelligence Graph</p>
                <h2 className="text-4xl font-normal leading-[1.06] md:text-6xl">
                  Every resolved chat becomes structural memory for your company.
                </h2>
                <p className="mt-6 text-base leading-relaxed text-ink-foreground/75 md:text-lg">
                  As soon as a request completes or escalates, Relay organizes it into an isolated per-company
                  knowledge graph—linking issues, features, docs, and customer reply patterns across conversations.
                </p>
              </div>

              <div className="inline-flex rounded-full border border-white/15 bg-white/5 p-1">
                <button
                  type="button"
                  onClick={() => setGraphViewMode("live")}
                  className={cn(
                    "rounded-full px-4 py-1.5 text-xs font-medium transition",
                    graphViewMode === "live" ? "bg-accent text-accent-foreground" : "text-ink-foreground/70",
                  )}
                >
                  Live Explorer UI
                </button>
                <button
                  type="button"
                  onClick={() => setGraphViewMode("schema")}
                  className={cn(
                    "rounded-full px-4 py-1.5 text-xs font-medium transition",
                    graphViewMode === "schema" ? "bg-accent text-accent-foreground" : "text-ink-foreground/70",
                  )}
                >
                  Graph Blueprint
                </button>
              </div>
            </div>

            <div className="mt-14 grid items-center gap-12 lg:grid-cols-12 lg:gap-14">
              <div className="lg:col-span-7">
                {graphViewMode === "live" ? (
                  <div
                    key="live-ui"
                    className="animate-rise overflow-hidden rounded-2xl border border-white/15 bg-white/5 shadow-lift"
                  >
                    <img
                      src="/showcase/intelligence-explorer.jpg"
                      alt="Live Subgraph Neighborhood Explorer alongside Admin Intelligence Analyst"
                      className="w-full object-cover object-top"
                    />
                  </div>
                ) : (
                  <div
                    key="schema-art"
                    className="animate-rise overflow-hidden rounded-2xl border border-white/15 bg-white/5 shadow-lift"
                  >
                    <img
                      src="/showcase/graph-blueprint.jpg"
                      alt="Relay Support Intelligence Graph Blueprint connecting Customer, Request, Issue, Feature, KB Gap, Resolution, and User Gap"
                      className="w-full object-cover"
                    />
                  </div>
                )}
              </div>

              <div className="space-y-10 lg:col-span-5">
                <div className="border-t border-white/15 pt-6">
                  <div className="flex items-center gap-2.5">
                    <span className="h-2.5 w-2.5 rounded-full bg-amber-400" />
                    <span className="font-mono text-xs uppercase tracking-widest text-amber-300">
                      Knowledge Gaps · Fix your docs
                    </span>
                  </div>
                  <h3 className="mt-3 text-2xl font-normal">Know the exact blind spot before the next spike</h3>
                  <p className="mt-2.5 text-sm leading-relaxed text-ink-foreground/75">
                    Pinpoints where missing, ambiguous, or outdated documentation forced a human escalation—and drafts a
                    ready-to-publish help article patch in one click.
                  </p>
                </div>

                <div className="border-t border-white/15 pt-6">
                  <div className="flex items-center gap-2.5">
                    <span className="h-2.5 w-2.5 rounded-full bg-teal-400" />
                    <span className="font-mono text-xs uppercase tracking-widest text-teal-300">
                      Customer Reply Gaps · User behavior
                    </span>
                  </div>
                  <h3 className="mt-3 text-2xl font-normal">See how customers answer your assistant</h3>
                  <p className="mt-2.5 text-sm leading-relaxed text-ink-foreground/75">
                    Separately tracks unresponsive greetings, partial replies, skipped troubleshooting questions, and
                    refused logs so teams refine follow-up flows instead of blaming their docs.
                  </p>
                </div>

                <div className="pt-2">
                  <Button
                    size="lg"
                    className="rounded-full bg-accent px-7 text-accent-foreground hover:bg-accent/90"
                    asChild
                  >
                    <Link to="/admin/intelligence">
                      <Network className="h-4 w-4" /> Open Intelligence Studio
                    </Link>
                  </Button>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ACT 4: ZERO-SETUP KNOWLEDGE BASE & AUTO-RAG */}
        <section className="border-t py-24 md:py-36">
          <div className="mx-auto grid max-w-6xl items-center gap-12 px-6 lg:grid-cols-12 lg:gap-16">
            <div className="lg:col-span-5">
              <p className="eyebrow mb-4">04 · Instant Knowledge &amp; Auto-RAG</p>
              <h2 className="text-4xl leading-[1.08] md:text-5xl">
                Drop a PDF. Your search knowledge base builds itself.
              </h2>
              <p className="mt-5 text-base leading-relaxed text-muted-foreground">
                Upload policy manuals, FAQs, or product guides in one click. Relay automatically extracts sections and
                page boundaries, removes boilerplate, builds an isolated semantic search index, and cites exact
                clauses inside customer conversations.
              </p>

              <div className="mt-7 flex flex-wrap items-center gap-2 border-t pt-5 font-mono text-[11px] text-muted-foreground">
                {ragAutoSteps.map((step, i) => (
                  <span key={step} className="inline-flex items-center gap-2">
                    <span className="text-foreground/85">{step}</span>
                    {i < ragAutoSteps.length - 1 && <span aria-hidden="true">→</span>}
                  </span>
                ))}
              </div>

              <div className="mt-7">
                <Link
                  to="/admin/knowledge"
                  className="inline-flex items-center gap-1.5 text-sm font-medium text-primary underline-offset-4 hover:underline"
                >
                  Open knowledge base studio <ArrowRight className="h-4 w-4" />
                </Link>
              </div>
            </div>

            <div className="lg:col-span-7">
              <div className="overflow-hidden rounded-2xl border bg-card shadow-lift">
                <img
                  src="/showcase/knowledge-base.png"
                  alt="Relay Knowledge Base document upload, semantic hybrid index metrics, and live active document toggles"
                  className="w-full object-cover object-top transition-transform duration-500 hover:scale-[1.015]"
                />
              </div>
            </div>
          </div>
        </section>

        {/* ACT 5: PROMPT & COMPANY CONTROL WITH REAL PROMPT STUDIO SCREENSHOT */}
        <section className="border-t bg-paper py-24 md:py-36">
          <div className="mx-auto max-w-6xl px-6">
            <div className="grid items-center gap-12 lg:grid-cols-12 lg:gap-16">
              <div className="order-2 lg:order-1 lg:col-span-7">
                <div className="overflow-hidden rounded-2xl border bg-card shadow-lift">
                  <img
                    src="/showcase/agent-prompts.jpg"
                    alt="Relay Agent Prompts Studio with 8 stages and live combined preview"
                    className="w-full object-cover object-top transition-transform duration-500 hover:scale-[1.015]"
                  />
                </div>
              </div>

              <div className="order-1 lg:order-2 lg:col-span-5">
                <p className="eyebrow mb-4">05 · Hosted Company Console</p>
                <h2 className="text-4xl leading-[1.08] md:text-5xl">
                  Designed for teams that want control, not a black box.
                </h2>
                <p className="mt-5 text-base leading-relaxed text-muted-foreground">
                  Onboard a company in seconds, toggle knowledge documents live, and tailor every stage of how your
                  assistant classifies issues, inspects screenshots, and hands off escalations—with real-time brand
                  preview.
                </p>
                <div className="mt-8">
                  <Link
                    to="/admin/companies"
                    className="inline-flex items-center gap-1.5 text-sm font-medium text-primary underline-offset-4 hover:underline"
                  >
                    Manage &amp; onboard companies <ArrowRight className="h-4 w-4" />
                  </Link>
                </div>
              </div>
            </div>

            <div className="mt-20 grid gap-12 md:grid-cols-3 md:gap-10">
              {architectureSpecs.map((spec) => (
                <div key={spec.index} className="border-t pt-6">
                  <p className="font-mono text-xs text-muted-foreground">{spec.index}</p>
                  <h3 className="mt-3 text-2xl leading-snug">{spec.title}</h3>
                  <p className="mt-3 text-sm leading-relaxed text-muted-foreground">{spec.body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* ACT 6: INTERACTIVE PRODUCT SURFACE EXPLORER */}
        <section id="platform-tour" className="border-t py-24 md:py-36">
          <div className="mx-auto max-w-6xl px-6">
            <div className="mx-auto max-w-2xl text-center">
              <p className="eyebrow mb-4">06 · Platform Tour</p>
              <h2 className="text-4xl leading-[1.08] md:text-5xl">Take a closer look at every surface.</h2>
              <p className="mt-4 text-base text-muted-foreground">
                Inspect each workspace across the customer portal and company intelligence console.
              </p>
            </div>

            <div className="mt-12">
              <div className="mb-6 flex flex-wrap items-center justify-center gap-2">
                {showcaseTabs.map((tab) => {
                  const selected = tab.id === activeTab;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setActiveTab(tab.id)}
                      className={cn(
                        "rounded-full border px-4 py-1.5 text-xs font-medium transition-all",
                        selected
                          ? "border-ink bg-ink text-ink-foreground shadow-sm"
                          : "border-border bg-card/80 text-muted-foreground hover:border-foreground/30 hover:text-foreground",
                      )}
                    >
                      {tab.label}
                    </button>
                  );
                })}
              </div>

              <div className="overflow-hidden rounded-2xl border bg-card shadow-lift">
                <div className="flex items-center justify-between border-b bg-muted/40 px-4 py-2.5">
                  <div className="flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-full bg-border" />
                    <span className="h-2.5 w-2.5 rounded-full bg-border" />
                    <span className="h-2.5 w-2.5 rounded-full bg-border" />
                  </div>
                  <span className="font-mono text-[11px] text-muted-foreground">
                    relay · {currentTab.label.toLowerCase()}
                  </span>
                  <span className="w-10" />
                </div>
                <div key={currentTab.id} className="animate-rise bg-background">
                  <img
                    src={currentTab.src}
                    alt={currentTab.alt}
                    className="aspect-[16/9] w-full object-cover object-top"
                  />
                </div>
              </div>

              <p className="mt-4 text-center text-sm text-muted-foreground">{currentTab.caption}</p>
            </div>
          </div>
        </section>

        {/* ACT 7: FINALE CTA */}
        <section className="border-t bg-paper py-24 md:py-32">
          <div className="mx-auto max-w-4xl px-6 text-center">
            <p className="eyebrow mb-5">Two surfaces · One feedback loop</p>
            <h2 className="text-4xl leading-[1.06] md:text-6xl">
              Step into either view right now.
            </h2>
            <p className="mx-auto mt-5 max-w-xl text-base leading-relaxed text-muted-foreground md:text-lg">
              Test the customer chat for any hosted brand, or open the Company Console to inspect transcripts, prompts,
              and the live intelligence graph.
            </p>
            <div className="mt-10 flex flex-wrap justify-center gap-4">
              <Button size="lg" className="rounded-full px-8" asChild>
                <Link to="/admin">
                  Open company console <ArrowRight className="h-4 w-4" />
                </Link>
              </Button>
              <Button size="lg" variant="outline" className="rounded-full px-8" asChild>
                <Link to="/support">Open customer view</Link>
              </Button>
            </div>
          </div>
        </section>
      </main>
      <ChatBubble />
    </div>
  );
}
