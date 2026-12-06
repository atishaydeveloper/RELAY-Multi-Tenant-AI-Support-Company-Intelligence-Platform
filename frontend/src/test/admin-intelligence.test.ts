import { afterEach, describe, expect, it, vi } from "vitest";
import {
  draftKbPatch,
  fetchIntelligenceOverview,
  fetchIntelligenceSubgraph,
  sendIntelligenceChat,
  syncIntelligenceGraph,
} from "@/lib/admin-api";

describe("Admin Intelligence API Helpers", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("fetches overview and subgraph with encoded query params", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            company_id: "acme",
            graph_stats: { total_nodes: 12, total_edges: 18 },
            job_counts: {
              pending: 0,
              processing: 0,
              completed: 4,
              failed: 0,
              total_terminal_requests: 4,
              last_projected_at: null,
            },
            top_issues: [],
            feature_friction: [],
            knowledge_gaps: [],
            kb_audit: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ company_id: "acme", nodes: [], edges: [] }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

    const ov = await fetchIntelligenceOverview("acme");
    expect(ov.company_id).toBe("acme");
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      "/api/admin/companies/acme/intelligence/overview"
    );

    const sub = await fetchIntelligenceSubgraph("acme", {
      issueSlug: "gst-invoice-pdf-500",
      limit: 20,
    });
    expect(sub.nodes).toEqual([]);
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain(
      "/api/admin/companies/acme/intelligence/subgraph?issue_slug=gst-invoice-pdf-500&limit=20"
    );
  });

  it("posts intelligence chat, kb draft, and sync payloads", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            answer: "Root cause identified.",
            tool_trace: [],
            cited_requests: [],
            graph_stats: {},
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            issue_slug: "gst-invoice-pdf-500",
            gap_slug: null,
            title: "KB Update",
            markdown: "# Patch",
            evidence_count: 2,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            company_id: "acme",
            processed: 2,
            succeeded: 2,
            failed: 0,
            rebuilt: false,
            job_counts: {},
            graph_stats: {},
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

    const chat = await sendIntelligenceChat("acme", "Why escalations?", []);
    expect(chat.answer).toBe("Root cause identified.");
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      "/api/admin/companies/acme/intelligence/chat"
    );

    const draft = await draftKbPatch("acme", { issue_slug: "gst-invoice-pdf-500" });
    expect(draft.markdown).toBe("# Patch");
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain(
      "/api/admin/companies/acme/intelligence/kb-draft"
    );

    const sync = await syncIntelligenceGraph("acme", { limit: 25, rebuild: true });
    expect(sync.succeeded).toBe(2);
    expect(String(fetchMock.mock.calls[2]?.[0])).toContain(
      "/api/admin/companies/acme/intelligence/sync"
    );
  });
});
