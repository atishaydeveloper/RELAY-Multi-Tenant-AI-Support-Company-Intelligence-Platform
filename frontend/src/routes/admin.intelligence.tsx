import { createFileRoute, Link } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  BrainCircuit,
  ChevronDown,
  ChevronRight,
  Copy,
  Database,
  FilePlus2,
  Loader2,
  RefreshCw,
  Send,
  Sparkles,
  Wrench,
  X,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { toast } from "sonner";
import {
  KnowledgeGraphCanvas,
  NodeDetailsPanel,
} from "@/components/admin/KnowledgeGraphCanvas";
import { PageHeader } from "@/components/admin/PageHeader";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  draftKbPatch,
  fetchIntelligenceOverview,
  fetchIntelligenceSubgraph,
  sendIntelligenceChat,
  syncIntelligenceGraph,
  type CitedRequestItem,
  type GraphEdge,
  type GraphNode,
  type IntelligenceOverview,
  type KbDraftResponse,
  type ToolTraceItem,
} from "@/lib/admin-api";
import { useCompany } from "@/lib/company-context";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/admin/intelligence")({
  head: () => ({
    meta: [
      { title: "Support Intelligence — Relay" },
      {
        name: "description",
        content:
          "Explore recurring support issues, knowledge gaps, and cross-conversation knowledge graphs.",
      },
    ],
  }),
  component: SupportIntelligencePage,
});

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  toolTrace?: ToolTraceItem[];
  citedRequests?: CitedRequestItem[];
}

const QUICK_PROMPTS = [
  "Which issues caused the most escalations and why?",
  "Which product features have the highest customer friction?",
  "Where are our Knowledge Base gaps causing avoidable escalations?",
  "How do customers generally reply to the assistant's follow-up questions?",
  "Which returning customers hit multiple recurring issues?",
];

const MARKDOWN_CLASSES = cn(
  "text-[13.5px] leading-relaxed text-foreground",
  "[&_h1]:mt-3 [&_h1]:mb-2 [&_h1]:text-base [&_h1]:font-semibold [&_h1]:text-foreground",
  "[&_h2]:mt-3 [&_h2]:mb-1.5 [&_h2]:text-sm [&_h2]:font-semibold [&_h2]:text-foreground",
  "[&_h3]:mt-3 [&_h3]:mb-1.5 [&_h3]:text-[13px] [&_h3]:font-semibold [&_h3]:text-foreground [&_h3:first-child]:mt-0",
  "[&_p]:mb-2.5 [&_p:last-child]:mb-0",
  "[&_ul]:my-2 [&_ul]:list-disc [&_ul]:space-y-1 [&_ul]:pl-5",
  "[&_ol]:my-2 [&_ol]:list-decimal [&_ol]:space-y-1 [&_ol]:pl-5",
  "[&_li]:leading-relaxed",
  "[&_strong]:font-semibold [&_strong]:text-foreground",
  "[&_code]:rounded [&_code]:border [&_code]:border-border/60 [&_code]:bg-muted [&_code]:px-1.5 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-[12px]",
  "[&_pre]:my-2.5 [&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:border [&_pre]:bg-muted/70 [&_pre]:p-3 [&_pre]:text-xs",
  "[&_blockquote]:my-2 [&_blockquote]:border-l-2 [&_blockquote]:border-primary/40 [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground",
  "[&_table]:my-2.5 [&_table]:w-full [&_table]:border-collapse [&_table]:text-xs",
  "[&_th]:border [&_th]:bg-muted/60 [&_th]:px-2.5 [&_th]:py-1.5 [&_th]:text-left [&_th]:font-semibold",
  "[&_td]:border [&_td]:px-2.5 [&_td]:py-1.5 [&_td]:align-top",
  "[&_hr]:my-3 [&_hr]:border-border"
);

function SupportIntelligencePage() {
  const { active } = useCompany();
  const [overview, setOverview] = useState<IntelligenceOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);

  const [selectedIssueSlug, setSelectedIssueSlug] = useState<string>("");
  const [subgraphNodes, setSubgraphNodes] = useState<GraphNode[]>([]);
  const [subgraphEdges, setSubgraphEdges] = useState<GraphEdge[]>([]);
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null);
  const [graphLoading, setGraphLoading] = useState(false);

  const [chatInput, setChatInput] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [chatBusy, setChatBusy] = useState(false);
  const [expandedTrace, setExpandedTrace] = useState<Record<number, boolean>>({});

  const [kbDraft, setKbDraft] = useState<KbDraftResponse | null>(null);
  const [drafting, setDrafting] = useState(false);

  const loadOverviewAndGraph = useCallback(
    async (issueFilter?: string) => {
      setLoading(true);
      try {
        const [ov, sub] = await Promise.all([
          fetchIntelligenceOverview(active.id),
          fetchIntelligenceSubgraph(active.id, {
            issueSlug: issueFilter || undefined,
            limit: 80,
          }),
        ]);
        setOverview(ov);
        setSubgraphNodes(sub.nodes ?? []);
        setSubgraphEdges(sub.edges ?? []);
        setSelectedNode(null);
      } catch (err: any) {
        toast.error(err?.message || "Failed to load Support Intelligence");
      } finally {
        setLoading(false);
      }
    },
    [active.id]
  );

  useEffect(() => {
    setSelectedIssueSlug("");
    setMessages([]);
    setKbDraft(null);
    void loadOverviewAndGraph();
  }, [active.id, loadOverviewAndGraph]);

  const reloadSubgraph = async (issueSlug: string) => {
    setSelectedIssueSlug(issueSlug);
    setGraphLoading(true);
    try {
      const sub = await fetchIntelligenceSubgraph(active.id, {
        issueSlug: issueSlug || undefined,
        limit: 80,
      });
      setSubgraphNodes(sub.nodes ?? []);
      setSubgraphEdges(sub.edges ?? []);
      setSelectedNode(null);
    } catch (err: any) {
      toast.error(err?.message || "Failed to load graph neighborhood");
    } finally {
      setGraphLoading(false);
    }
  };

  const handleSync = async (rebuild = false, reextract = false) => {
    setSyncing(true);
    let totalSucceeded = 0;
    let totalFailed = 0;
    const batchSize = 3;
    try {
      for (let round = 0; round < 30; round++) {
        const res = await syncIntelligenceGraph(active.id, {
          limit: batchSize,
          rebuild: rebuild && round === 0,
          reextract: reextract && round === 0,
        });
        totalSucceeded += res.succeeded;
        totalFailed += res.failed;
        await loadOverviewAndGraph(selectedIssueSlug);
        if (res.processed < batchSize || res.succeeded === 0) {
          break;
        }
      }
      toast.success(
        `${reextract ? "Re-extracted" : "Synced"} ${totalSucceeded} request(s)${totalFailed ? ` (${totalFailed} failed)` : ""}.`
      );
    } catch (err: any) {
      toast.error(err?.message || "Sync failed");
      await loadOverviewAndGraph(selectedIssueSlug);
    } finally {
      setSyncing(false);
    }
  };

  const handleSendChat = async (overrideQuery?: string) => {
    const q = (overrideQuery ?? chatInput).trim();
    if (!q || chatBusy) return;
    if (!overrideQuery) setChatInput("");

    const priorHistory = messages.map((m) => ({ role: m.role, content: m.content }));
    setMessages((prev) => [...prev, { role: "user", content: q }]);
    setChatBusy(true);
    try {
      const res = await sendIntelligenceChat(active.id, q, priorHistory);
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: res.answer,
          toolTrace: res.tool_trace,
          citedRequests: res.cited_requests,
        },
      ]);
    } catch (err: any) {
      toast.error(err?.message || "Intelligence query failed");
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: `Error: ${err?.message || "Unable to complete query."}`,
        },
      ]);
    } finally {
      setChatBusy(false);
    }
  };

  const handleDraftKb = async (issueSlug: string, gapSlug?: string | null) => {
    setDrafting(true);
    try {
      const res = await draftKbPatch(active.id, {
        issue_slug: issueSlug,
        gap_slug: gapSlug ?? null,
      });
      setKbDraft(res);
    } catch (err: any) {
      toast.error(err?.message || "Failed to draft KB patch");
    } finally {
      setDrafting(false);
    }
  };

  const jobs = overview?.job_counts;
  const gStats = overview?.graph_stats;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={`Intelligence Graph · ${active.name}`}
        title="Support Intelligence"
      >
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={syncing}
            onClick={() => void handleSync(false)}
          >
            {syncing ? (
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            ) : (
              <RefreshCw className="mr-2 h-4 w-4" />
            )}
            Sync / Backfill
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={syncing}
            onClick={() => void handleSync(true, false)}
          >
            <Database className="mr-2 h-4 w-4" />
            Rebuild Graph
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={syncing}
            onClick={() => void handleSync(true, true)}
          >
            <Sparkles className="mr-2 h-4 w-4" />
            Re-extract All
          </Button>
        </div>
      </PageHeader>

      {/* Sync / Health Banner */}
      <div className="grid gap-4 sm:grid-cols-4">
        <div className="rounded-xl border bg-card p-4 shadow-soft">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Projected Requests
          </p>
          <p className="mt-1 text-2xl font-semibold">
            {jobs?.completed ?? 0}{" "}
            <span className="text-sm font-normal text-muted-foreground">
              / {jobs?.total_terminal_requests ?? 0}
            </span>
          </p>
          {(jobs?.pending ?? 0) > 0 ||
          (jobs?.failed ?? 0) > 0 ||
          Math.max(0, (jobs?.total_terminal_requests ?? 0) - (jobs?.completed ?? 0)) >
            0 ? (
            <p className="mt-1 text-xs text-amber-600">
              {Math.max(
                0,
                (jobs?.total_terminal_requests ?? 0) - (jobs?.completed ?? 0)
              )}{" "}
              to sync · {jobs?.failed ?? 0} failed
            </p>
          ) : (
            <p className="mt-1 text-xs text-emerald-600">Graph up to date</p>
          )}
        </div>

        <div className="rounded-xl border bg-card p-4 shadow-soft">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Graph Size
          </p>
          <p className="mt-1 text-2xl font-semibold">
            {gStats?.total_nodes ?? 0}{" "}
            <span className="text-sm font-normal text-muted-foreground">nodes</span>
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            {gStats?.total_edges ?? 0} relationships tracked
          </p>
        </div>

        <div className="rounded-xl border bg-card p-4 shadow-soft">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Distinct Issues
          </p>
          <p className="mt-1 text-2xl font-semibold">
            {gStats?.nodes_by_label?.Issue ?? overview?.top_issues?.length ?? 0}
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            Across {gStats?.nodes_by_label?.Feature ?? 0} features
          </p>
        </div>

        <div className="rounded-xl border bg-card p-4 shadow-soft">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Knowledge Gaps
          </p>
          <p className="mt-1 text-2xl font-semibold">
            {gStats?.nodes_by_label?.KnowledgeGap ??
              overview?.knowledge_gaps?.length ??
              0}
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            Isolated `.rl` store for `{active.id}`
          </p>
        </div>
      </div>

      {/* Executive Summary Cards */}
      <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-4">
        {/* Top Issues */}
        <div className="flex h-[360px] flex-col rounded-xl border bg-card p-5 shadow-soft">
          <div className="mb-3 flex shrink-0 items-center justify-between">
            <h2 className="font-semibold">Top Issues & Escalations</h2>
            <Badge variant="muted">{overview?.top_issues?.length ?? 0}</Badge>
          </div>
          {loading ? (
            <p className="text-sm text-muted-foreground">Loading graph rankings…</p>
          ) : (overview?.top_issues?.length ?? 0) === 0 ? (
            <p className="text-sm text-muted-foreground">
              No issues extracted yet. Click <strong>Sync / Backfill</strong> to
              project completed conversations.
            </p>
          ) : (
            <div className="no-scrollbar min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain">
              {overview!.top_issues.map((iss) => (
                <div
                  key={String(iss.issue_slug)}
                  className={cn(
                    "rounded-lg border p-3 transition hover:border-primary/40",
                    selectedIssueSlug === iss.issue_slug && "border-primary bg-primary/5"
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => void reloadSubgraph(String(iss.issue_slug))}
                      className="text-left font-medium hover:underline"
                    >
                      {String(iss.title || iss.issue_slug)}
                    </button>
                    {Number(iss.escalated_count || 0) > 0 && (
                      <Badge variant="danger">{iss.escalated_count} esc</Badge>
                    )}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span>{iss.total_requests} req</span>
                    <span>·</span>
                    <span>{iss.unique_customers} customers</span>
                    <span>·</span>
                    <span>{iss.owner_team || "support"}</span>
                  </div>
                  <div className="mt-2 flex gap-2">
                    <button
                      type="button"
                      onClick={() => void reloadSubgraph(String(iss.issue_slug))}
                      className="text-xs text-primary hover:underline"
                    >
                      Inspect subgraph
                    </button>
                    <button
                      type="button"
                      disabled={drafting}
                      onClick={() => void handleDraftKb(String(iss.issue_slug))}
                      className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                    >
                      <FilePlus2 className="h-3 w-3" />
                      Draft KB Patch
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Feature Friction */}
        <div className="flex h-[360px] flex-col rounded-xl border bg-card p-5 shadow-soft">
          <div className="mb-3 flex shrink-0 items-center justify-between">
            <h2 className="font-semibold">Feature Friction Ranking</h2>
            <Badge variant="muted">{overview?.feature_friction?.length ?? 0}</Badge>
          </div>
          {(overview?.feature_friction?.length ?? 0) === 0 ? (
            <p className="text-sm text-muted-foreground">
              No product feature friction hotspots identified yet.
            </p>
          ) : (
            <div className="no-scrollbar min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain">
              {overview!.feature_friction.map((feat) => (
                <div key={String(feat.feature_slug)} className="rounded-lg border p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">
                      {String(feat.feature_name || feat.feature_slug)}
                    </span>
                    <Badge variant="warning">{feat.total_requests} hits</Badge>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {feat.area || "core"} · {feat.flow_stage || "usage"} ·{" "}
                    {feat.escalated_count || 0} escalated
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Knowledge Gaps */}
        <div className="flex h-[360px] flex-col rounded-xl border bg-card p-5 shadow-soft">
          <div className="mb-3 flex shrink-0 items-center justify-between">
            <h2 className="font-semibold">KB Blind Spots</h2>
            <Badge variant="muted">{overview?.knowledge_gaps?.length ?? 0}</Badge>
          </div>
          {(overview?.knowledge_gaps?.length ?? 0) === 0 ? (
            <p className="text-sm text-muted-foreground">
              No unresolved knowledge gaps recorded yet.
            </p>
          ) : (
            <div className="no-scrollbar min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain">
              {overview!.knowledge_gaps.map((gap) => (
                <div key={String(gap.gap_slug)} className="rounded-lg border p-3">
                  <div className="flex items-start justify-between gap-2">
                    <span className="text-sm font-medium">
                      {String(gap.description || gap.gap_slug)}
                    </span>
                    <AlertTriangle className="h-4 w-4 shrink-0 text-amber-500" />
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {gap.gap_type} · {gap.total_requests ?? 0} requests ({gap.escalated_count || 0}{" "}
                    escalated)
                  </p>
                  {Array.isArray(gap.issue_slugs) && gap.issue_slugs[0] && (
                    <button
                      type="button"
                      disabled={drafting}
                      onClick={() =>
                        void handleDraftKb(
                          String(gap.issue_slugs[0]),
                          String(gap.gap_slug)
                        )
                      }
                      className="mt-2 inline-flex items-center gap-1 text-xs text-primary hover:underline"
                    >
                      <FilePlus2 className="h-3 w-3" />
                      Draft KB fix for `{String(gap.issue_slugs[0])}`
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* User Reply & Info Gaps */}
        <div className="flex h-[360px] flex-col rounded-xl border bg-card p-5 shadow-soft">
          <div className="mb-3 flex shrink-0 items-center justify-between">
            <h2 className="font-semibold">User Reply & Info Gaps</h2>
            <Badge variant="muted">{overview?.user_info_gaps?.length ?? 0}</Badge>
          </div>
          {(overview?.user_info_gaps?.length ?? 0) === 0 ? (
            <p className="text-sm text-muted-foreground">
              No customer follow-up reply gaps recorded yet. Click{" "}
              <strong>Re-extract All</strong> to analyze how users reply to agent questions.
            </p>
          ) : (
            <div className="no-scrollbar min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain">
              {overview!.user_info_gaps!.map((ug) => (
                <div key={String(ug.gap_slug)} className="rounded-lg border p-3">
                  <div className="flex items-start justify-between gap-2">
                    <span className="text-sm font-medium">
                      {String(ug.description || ug.gap_slug)}
                    </span>
                    <Badge variant="outline" className="shrink-0 text-[10px]">
                      {String(ug.reply_pattern || "partial")}
                    </Badge>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {ug.gap_category} · {ug.total_requests ?? 0} requests (
                    {ug.escalated_count || 0} escalated)
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Main Split: Interactive Subgraph Explorer + Support Intelligence Chat */}
      <div className="grid gap-6 xl:grid-cols-12">
        {/* Subgraph Explorer */}
        <div className="flex h-[700px] flex-col rounded-xl border bg-card p-5 shadow-soft xl:col-span-6">
          <div className="mb-3 flex shrink-0 flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="font-semibold">Subgraph Neighborhood Explorer</h2>
              <p className="text-xs text-muted-foreground">
                Click any node to inspect entity attributes and linked support tickets.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <select
                value={selectedIssueSlug}
                onChange={(e) => void reloadSubgraph(e.target.value)}
                className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
              >
                <option value="">All top issues (overview)</option>
                {(overview?.top_issues ?? []).map((iss) => (
                  <option key={String(iss.issue_slug)} value={String(iss.issue_slug)}>
                    {String(iss.title || iss.issue_slug)}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <KnowledgeGraphCanvas
            nodes={subgraphNodes}
            edges={subgraphEdges}
            selectedNode={selectedNode}
            onSelectNode={setSelectedNode}
            loading={graphLoading}
            className="min-h-0 w-full flex-1"
          />

          {selectedNode && (
            <div className="no-scrollbar mt-3 max-h-[190px] shrink-0 overflow-y-auto overscroll-contain rounded-lg border bg-background p-3">
              <NodeDetailsPanel node={selectedNode} edges={subgraphEdges} />
            </div>
          )}
        </div>

        {/* Support Intelligence Chat */}
        <div className="flex h-[700px] flex-col rounded-xl border bg-card p-5 shadow-soft xl:col-span-6">
          <div className="mb-3 flex shrink-0 items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <BrainCircuit className="h-5 w-5 text-primary" />
              <div>
                <h2 className="font-semibold">Admin Intelligence Analyst</h2>
                <p className="text-xs text-muted-foreground">
                  GraphRAG + Deterministic Cypher Primitives + Exact SQL Metrics
                </p>
              </div>
            </div>
            {messages.length > 0 && (
              <button
                type="button"
                disabled={chatBusy}
                onClick={() => setMessages([])}
                className="rounded-md border px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                Clear
              </button>
            )}
          </div>

          {/* Preset Prompt Pills (compact single-row scroller once chatting starts) */}
          <div
            className={cn(
              "mb-3 shrink-0 gap-1.5",
              messages.length > 0
                ? "no-scrollbar flex flex-nowrap overflow-x-auto pb-0.5"
                : "flex flex-wrap"
            )}
          >
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q}
                type="button"
                disabled={chatBusy}
                onClick={() => void handleSendChat(q)}
                className={cn(
                  "rounded-full border bg-muted/40 px-2.5 py-1 text-xs text-muted-foreground transition hover:bg-muted hover:text-foreground",
                  messages.length > 0 && "shrink-0 whitespace-nowrap"
                )}
              >
                {q}
              </button>
            ))}
          </div>

          {/* Message Feed */}
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain rounded-lg border bg-background p-4">
            {messages.length === 0 && (
              <div className="flex h-full flex-col items-center justify-center text-center text-sm text-muted-foreground">
                <Sparkles className="mb-2 h-6 w-6 text-primary/70" />
                Ask natural-language questions about recurring issues, escalations, KB
                failures, or cross-conversation trends for <strong>{active.name}</strong>.
              </div>
            )}

            {messages.map((msg, idx) => (
              <div
                key={idx}
                className={cn(
                  "rounded-xl p-3.5 text-sm",
                  msg.role === "user"
                    ? "ml-8 bg-primary text-primary-foreground"
                    : "mr-2 border bg-card shadow-xs"
                )}
              >
                {msg.role === "user" ? (
                  <p>{msg.content}</p>
                ) : (
                  <div className="space-y-3">
                    <div className={MARKDOWN_CLASSES}>
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {msg.content}
                      </ReactMarkdown>
                    </div>

                    {msg.citedRequests && msg.citedRequests.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 border-t pt-2">
                        <span className="text-xs font-medium text-muted-foreground">
                          Cited requests:
                        </span>
                        {msg.citedRequests.slice(0, 6).map((c) =>
                          c.conversation_id ? (
                            <Link
                              key={c.request_id}
                              to="/admin/conversations"
                              search={{ id: c.conversation_id }}
                              className="rounded bg-primary/10 px-2 py-0.5 font-mono text-xs text-primary hover:underline"
                            >
                              {c.request_id.slice(0, 10)}
                            </Link>
                          ) : (
                            <span
                              key={c.request_id}
                              className="rounded bg-muted px-2 py-0.5 font-mono text-xs"
                            >
                              {c.request_id.slice(0, 10)}
                            </span>
                          )
                        )}
                      </div>
                    )}

                    {msg.toolTrace && msg.toolTrace.length > 0 && (
                      <div className="border-t pt-2">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedTrace((prev) => ({
                              ...prev,
                              [idx]: !prev[idx],
                            }))
                          }
                          className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                        >
                          {expandedTrace[idx] ? (
                            <ChevronDown className="h-3.5 w-3.5" />
                          ) : (
                            <ChevronRight className="h-3.5 w-3.5" />
                          )}
                          <Wrench className="h-3 w-3" />
                          {msg.toolTrace.length} graph tool call(s)
                        </button>
                        {expandedTrace[idx] && (
                          <div className="mt-2 space-y-1.5 font-mono text-[11px]">
                            {msg.toolTrace.map((t, ti) => (
                              <div
                                key={ti}
                                className="rounded border bg-background p-2 text-muted-foreground"
                              >
                                <div className="font-semibold text-foreground">
                                  {t.tool} ({t.summary})
                                </div>
                                <div className="truncate">
                                  args: {JSON.stringify(t.args)}
                                </div>
                                {t.error && (
                                  <div className="text-red-600">err: {t.error}</div>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}

            {chatBusy && (
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                Traversing knowledge graph…
              </div>
            )}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleSendChat();
            }}
            className="mt-3 flex gap-2"
          >
            <input
              type="text"
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              placeholder="Ask why escalations spiked, which feature breaks, or where docs fail…"
              className="flex-1 rounded-lg border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40"
            />
            <Button type="submit" disabled={chatBusy || !chatInput.trim()}>
              <Send className="h-4 w-4" />
            </Button>
          </form>
        </div>
      </div>

      {/* KB Patch Draft Modal */}
      {kbDraft && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border bg-card p-6 shadow-xl">
            <div className="mb-3 flex items-start justify-between gap-4">
              <div>
                <p className="text-xs uppercase tracking-wide text-muted-foreground">
                  KB Patch Draft · {kbDraft.evidence_count} evidence case(s)
                </p>
                <h3 className="text-lg font-semibold">{kbDraft.title}</h3>
              </div>
              <button
                type="button"
                onClick={() => setKbDraft(null)}
                className="rounded p-1 text-muted-foreground hover:bg-muted"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div
              className={cn(
                "flex-1 overflow-y-auto rounded-lg border bg-background p-4",
                MARKDOWN_CLASSES
              )}
            >
              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                {kbDraft.markdown}
              </ReactMarkdown>
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <Button
                variant="outline"
                onClick={() => {
                  void navigator.clipboard.writeText(kbDraft.markdown);
                  toast.success("Copied KB Markdown to clipboard");
                }}
              >
                <Copy className="mr-2 h-4 w-4" />
                Copy Markdown
              </Button>
              <Button onClick={() => setKbDraft(null)}>Done</Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
