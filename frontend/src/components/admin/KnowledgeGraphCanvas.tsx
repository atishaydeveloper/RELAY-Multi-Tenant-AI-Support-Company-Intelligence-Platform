import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import {
  Expand,
  LocateFixed,
  Minus,
  Plus,
  RotateCcw,
  Tag,
  X,
} from "lucide-react";
import type { GraphEdge, GraphNode } from "@/lib/admin-api";
import { cn } from "@/lib/utils";

export const GRAPH_LABEL_THEME: Record<
  string,
  { fill: string; stroke: string; text: string; badge: string }
> = {
  Issue: {
    fill: "#ef4444",
    stroke: "#b91c1c",
    text: "#ffffff",
    badge: "bg-red-100 text-red-800 border-red-200",
  },
  Feature: {
    fill: "#3b82f6",
    stroke: "#1d4ed8",
    text: "#ffffff",
    badge: "bg-blue-100 text-blue-800 border-blue-200",
  },
  KnowledgeGap: {
    fill: "#f59e0b",
    stroke: "#b45309",
    text: "#ffffff",
    badge: "bg-amber-100 text-amber-900 border-amber-200",
  },
  UserInfoGap: {
    fill: "#14b8a6",
    stroke: "#0f766e",
    text: "#ffffff",
    badge: "bg-teal-100 text-teal-900 border-teal-200",
  },
  Request: {
    fill: "#8b5cf6",
    stroke: "#6d28d9",
    text: "#ffffff",
    badge: "bg-violet-100 text-violet-800 border-violet-200",
  },
  Customer: {
    fill: "#10b981",
    stroke: "#047857",
    text: "#ffffff",
    badge: "bg-emerald-100 text-emerald-800 border-emerald-200",
  },
  Resolution: {
    fill: "#06b6d4",
    stroke: "#0e7490",
    text: "#ffffff",
    badge: "bg-cyan-100 text-cyan-800 border-cyan-200",
  },
  Feedback: {
    fill: "#ec4899",
    stroke: "#be185d",
    text: "#ffffff",
    badge: "bg-pink-100 text-pink-800 border-pink-200",
  },
  KnowledgeChunk: {
    fill: "#64748b",
    stroke: "#334155",
    text: "#ffffff",
    badge: "bg-slate-100 text-slate-800 border-slate-200",
  },
  Company: {
    fill: "#4f46e5",
    stroke: "#3730a3",
    text: "#ffffff",
    badge: "bg-indigo-100 text-indigo-800 border-indigo-200",
  },
};

const DEFAULT_THEME = GRAPH_LABEL_THEME.KnowledgeChunk;
const NODE_RADIUS = 24;
const RAG_REL_TYPES = new Set([
  "RELATED_TO",
  "SIMILAR_REQUEST",
  "FOLLOWS_CUSTOMER_HISTORY",
]);

interface NormalizedEdge {
  id: string;
  source: string;
  target: string;
  type: string;
  props: Record<string, any>;
  pairIndex: number;
  pairTotal: number;
}

interface Vec2 {
  x: number;
  y: number;
}

function getEdgeSource(edge: GraphEdge): string {
  return String(edge.source || edge.from || "");
}

function getEdgeTarget(edge: GraphEdge): string {
  return String(edge.target || edge.to || "");
}

export function getNodeProps(node: GraphNode): Record<string, any> {
  return node.meta ?? node.properties ?? {};
}

export function getNodeDisplayName(node: GraphNode): string {
  const p = getNodeProps(node);
  const raw =
    node.title ||
    p.title ||
    p.name ||
    p.slug ||
    p.summary ||
    p.doc ||
    p.request_id ||
    node.id;
  const s = String(raw || node.id);
  return s.length > 26 ? `${s.slice(0, 24)}…` : s;
}

function getInsideCaption(node: GraphNode): string {
  if (node.label === "KnowledgeGap") return "KB Gap";
  if (node.label === "UserInfoGap") return "UserGap";
  if (node.label === "KnowledgeChunk") return "KB";
  if (node.label === "Resolution") return "Res";
  if (node.label === "Customer") return "Cust";
  if (node.label === "Request") return "Req";
  if (node.label === "Feedback") return "Fdbk";
  return node.label.slice(0, 7);
}

function computeForceDirectedLayout(
  nodes: GraphNode[],
  edges: NormalizedEdge[],
  width = 900,
  height = 540
): Record<string, Vec2> {
  const count = nodes.length;
  if (count === 0) return {};

  const cx = width / 2;
  const cy = height / 2;
  const pos: Record<string, Vec2> = {};
  const vel: Record<string, Vec2> = {};

  // Seed nodes in gentle label-grouped concentric positions so layout stays deterministic
  const radius = Math.max(150, Math.min(340, count * 16));
  nodes.forEach((n, idx) => {
    const angle = (2 * Math.PI * idx) / Math.max(1, count) - Math.PI / 2;
    const jitter = (idx % 3) * 28;
    pos[n.id] = {
      x: cx + Math.cos(angle) * (radius + jitter),
      y: cy + Math.sin(angle) * (radius * 0.78 + jitter),
    };
    vel[n.id] = { x: 0, y: 0 };
  });

  if (count === 1) {
    pos[nodes[0].id] = { x: cx, y: cy };
    return pos;
  }

  const repulsion = 26000;
  const idealLen = count > 24 ? 175 : 145;
  const springK = 0.045;
  const gravity = 0.022;
  const damping = 0.82;
  const iterations = Math.min(260, Math.max(140, count * 8));

  for (let step = 0; step < iterations; step++) {
    const forces: Record<string, Vec2> = {};
    for (const n of nodes) {
      forces[n.id] = {
        x: (cx - pos[n.id].x) * gravity,
        y: (cy - pos[n.id].y) * gravity,
      };
    }

    // All-pairs Coulomb repulsion + hard collision push
    for (let i = 0; i < count; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < count; j++) {
        const b = nodes[j];
        let dx = pos[a.id].x - pos[b.id].x;
        let dy = pos[a.id].y - pos[b.id].y;
        let distSq = dx * dx + dy * dy;
        if (distSq < 1) {
          dx = 1;
          dy = 0.5;
          distSq = 1.25;
        }
        const dist = Math.sqrt(distSq);
        const minGap = NODE_RADIUS * 4.2;
        const mag =
          dist < minGap
            ? (repulsion / distSq) * 1.9
            : repulsion / Math.max(distSq, 100);
        const fx = (dx / dist) * mag;
        const fy = (dy / dist) * mag;
        forces[a.id].x += fx;
        forces[a.id].y += fy;
        forces[b.id].x -= fx;
        forces[b.id].y -= fy;
      }
    }

    // Edge spring attraction
    for (const e of edges) {
      const pa = pos[e.source];
      const pb = pos[e.target];
      if (!pa || !pb || e.source === e.target) continue;
      const dx = pb.x - pa.x;
      const dy = pb.y - pa.y;
      const dist = Math.max(1, Math.sqrt(dx * dx + dy * dy));
      const targetLen = RAG_REL_TYPES.has(e.type) ? idealLen * 1.25 : idealLen;
      const disp = (dist - targetLen) * springK;
      const fx = (dx / dist) * disp;
      const fy = (dy / dist) * disp;
      forces[e.source].x += fx;
      forces[e.source].y += fy;
      forces[e.target].x -= fx;
      forces[e.target].y -= fy;
    }

    const tempScale = Math.max(0.2, 1 - step / (iterations * 1.1));
    for (const n of nodes) {
      const vx = (vel[n.id].x + forces[n.id].x) * damping;
      const vy = (vel[n.id].y + forces[n.id].y) * damping;
      const speed = Math.sqrt(vx * vx + vy * vy);
      const maxStep = 28 * tempScale;
      const factor = speed > maxStep ? maxStep / speed : 1;
      vel[n.id].x = vx * factor;
      vel[n.id].y = vy * factor;
      pos[n.id].x += vel[n.id].x;
      pos[n.id].y += vel[n.id].y;
    }
  }

  return pos;
}

function computeFitTransform(
  positions: Record<string, Vec2>,
  nodes: GraphNode[],
  viewportW: number,
  viewportH: number
): { x: number; y: number; scale: number } {
  const pts = nodes.map((n) => positions[n.id]).filter(Boolean);
  if (pts.length === 0 || viewportW <= 0 || viewportH <= 0) {
    return { x: 0, y: 0, scale: 1 };
  }
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const p of pts) {
    if (p.x < minX) minX = p.x;
    if (p.x > maxX) maxX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.y > maxY) maxY = p.y;
  }
  const pad = 76;
  const contentW = Math.max(180, maxX - minX + pad * 2);
  const contentH = Math.max(150, maxY - minY + pad * 2);
  const scale = Math.max(0.28, Math.min(1.35, Math.min(viewportW / contentW, viewportH / contentH)));
  const contentCx = (minX + maxX) / 2;
  const contentCy = (minY + maxY) / 2;
  return {
    x: viewportW / 2 - contentCx * scale,
    y: viewportH / 2 - contentCy * scale,
    scale,
  };
}

interface KnowledgeGraphCanvasProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedNode: GraphNode | null;
  onSelectNode: (node: GraphNode | null) => void;
  loading?: boolean;
  emptyText?: string;
  className?: string;
}

export function KnowledgeGraphCanvas({
  nodes,
  edges,
  selectedNode,
  onSelectNode,
  loading = false,
  emptyText = "No graph nodes yet. Project completed conversations to visualize cross-conversation relationships.",
  className = "h-[460px] w-full",
}: KnowledgeGraphCanvasProps) {
  const [poppedOut, setPoppedOut] = useState(false);

  // Lock background page scroll and allow Escape to close when popped out
  useEffect(() => {
    if (!poppedOut) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPoppedOut(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [poppedOut]);

  return (
    <>
      <div className={className}>
        <GraphViewport
          nodes={nodes}
          edges={edges}
          selectedNode={selectedNode}
          onSelectNode={onSelectNode}
          loading={loading}
          emptyText={emptyText}
          isPopout={false}
          onTogglePopout={() => setPoppedOut(true)}
        />
      </div>

      {poppedOut && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center overscroll-contain bg-black/60 p-4 backdrop-blur-xs"
          onClick={(e) => {
            if (e.target === e.currentTarget) setPoppedOut(false);
          }}
        >
          <div className="flex h-[90vh] w-[95vw] max-w-[1600px] flex-col overflow-hidden rounded-2xl border bg-card shadow-2xl">
            <div className="flex items-center justify-between border-b px-5 py-3">
              <div>
                <h3 className="text-base font-semibold">
                  Support Knowledge Graph Studio
                </h3>
                <p className="text-xs text-muted-foreground">
                  {nodes.length} nodes · {edges.length} relationships · Drag nodes to rearrange, scroll to zoom, drag background to pan
                </p>
              </div>
              <button
                type="button"
                onClick={() => setPoppedOut(false)}
                className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <X className="h-4 w-4" /> Close
              </button>
            </div>

            <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-12">
              <div className="min-h-0 lg:col-span-9">
                <GraphViewport
                  nodes={nodes}
                  edges={edges}
                  selectedNode={selectedNode}
                  onSelectNode={onSelectNode}
                  loading={loading}
                  emptyText={emptyText}
                  isPopout={true}
                  onTogglePopout={() => setPoppedOut(false)}
                />
              </div>

              <div className="flex min-h-0 flex-col border-t bg-background/70 p-4 lg:col-span-3 lg:border-l lg:border-t-0">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Node Inspector
                </h4>
                {selectedNode ? (
                  <NodeDetailsPanel node={selectedNode} edges={edges} />
                ) : (
                  <p className="mt-3 text-xs text-muted-foreground">
                    Click any node in the graph to inspect its properties and connected edges.
                  </p>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

export function NodeDetailsPanel({
  node,
  edges,
}: {
  node: GraphNode;
  edges: GraphEdge[];
}) {
  const props = getNodeProps(node);
  const theme = GRAPH_LABEL_THEME[node.label] ?? DEFAULT_THEME;
  const connected = useMemo(
    () =>
      edges.filter(
        (e) => getEdgeSource(e) === node.id || getEdgeTarget(e) === node.id
      ),
    [edges, node.id]
  );

  return (
    <div className="mt-3 space-y-3 overflow-y-auto text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span
          className={cn(
            "rounded-full border px-2.5 py-0.5 font-semibold",
            theme.badge
          )}
        >
          :{node.label}
        </span>
        {node.label === "Request" && props.conversation_id && (
          <Link
            to="/admin/conversations"
            search={{ id: String(props.conversation_id) }}
            className="font-medium text-primary hover:underline"
          >
            Open conversation →
          </Link>
        )}
      </div>

      <div>
        <p className="font-semibold text-foreground">
          {node.title || getNodeDisplayName(node)}
        </p>
        <p className="mt-0.5 break-all font-mono text-[11px] text-muted-foreground">
          {node.id}
        </p>
      </div>

      <div className="space-y-1.5 rounded-lg border bg-card p-2.5">
        {Object.entries(props)
          .filter(([k]) => k !== "embedding")
          .map(([k, v]) => (
            <div key={k} className="flex flex-col border-b pb-1 last:border-b-0 last:pb-0">
              <span className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                {k}
              </span>
              <span className="break-words text-foreground">
                {typeof v === "object" ? JSON.stringify(v) : String(v)}
              </span>
            </div>
          ))}
      </div>

      {connected.length > 0 && (
        <div>
          <p className="mb-1.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
            Connected Edges ({connected.length})
          </p>
          <div className="space-y-1">
            {connected.slice(0, 12).map((e, i) => {
              const s = getEdgeSource(e);
              const t = getEdgeTarget(e);
              const outbound = s === node.id;
              return (
                <div
                  key={`${s}-${e.type}-${t}-${i}`}
                  className="truncate rounded border bg-card px-2 py-1 font-mono text-[11px]"
                >
                  <span className="text-primary">{outbound ? "→" : "←"} {e.type}</span>{" "}
                  <span className="text-muted-foreground">
                    {outbound ? t : s}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

function GraphViewport({
  nodes,
  edges,
  selectedNode,
  onSelectNode,
  loading,
  emptyText,
  isPopout,
  onTogglePopout,
}: KnowledgeGraphCanvasProps & {
  isPopout: boolean;
  onTogglePopout: () => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const [viewport, setViewport] = useState({ w: 820, h: 460 });
  const [showEdgeLabels, setShowEdgeLabels] = useState(true);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [filterLabel, setFilterLabel] = useState<string | null>(null);
  const [positions, setPositions] = useState<Record<string, Vec2>>({});
  const [transform, setTransform] = useState({ x: 0, y: 0, scale: 1 });
  const [layoutSeed, setLayoutSeed] = useState(0);

  const dragRef = useRef<{
    kind: "pan" | "node";
    nodeId?: string;
    startClientX: number;
    startClientY: number;
    startX: number;
    startY: number;
    moved: boolean;
  } | null>(null);

  // Measure container dynamically
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const updateSize = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 50 && rect.height > 50) {
        setViewport({ w: rect.width, h: rect.height });
      }
    };
    updateSize();
    const ro = new ResizeObserver(updateSize);
    ro.observe(el);
    return () => ro.disconnect();
  }, [isPopout]);

  const normalizedEdges = useMemo<NormalizedEdge[]>(() => {
    const nodeIds = new Set(nodes.map((n) => n.id));
    const valid = edges.filter(
      (e) => nodeIds.has(getEdgeSource(e)) && nodeIds.has(getEdgeTarget(e))
    );
    const pairCounts: Record<string, number> = {};
    const pairSeen: Record<string, number> = {};
    for (const e of valid) {
      const s = getEdgeSource(e);
      const t = getEdgeTarget(e);
      const key = s < t ? `${s}|${t}` : `${t}|${s}`;
      pairCounts[key] = (pairCounts[key] ?? 0) + 1;
    }
    return valid.map((e, idx) => {
      const s = getEdgeSource(e);
      const t = getEdgeTarget(e);
      const key = s < t ? `${s}|${t}` : `${t}|${s}`;
      const pairIndex = pairSeen[key] ?? 0;
      pairSeen[key] = pairIndex + 1;
      return {
        id: `${s}-${e.type}-${t}-${idx}`,
        source: s,
        target: t,
        type: e.type,
        props: e.meta ?? e.properties ?? {},
        pairIndex,
        pairTotal: pairCounts[key] ?? 1,
      };
    });
  }, [nodes, edges]);

  // Run physics layout & auto-fit when data changes or layout resets
  useEffect(() => {
    const nextPos = computeForceDirectedLayout(nodes, normalizedEdges, 900, 540);
    setPositions(nextPos);
    setTransform(computeFitTransform(nextPos, nodes, viewport.w, viewport.h));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, normalizedEdges, layoutSeed]);

  const handleFitToScreen = useCallback(() => {
    setTransform(computeFitTransform(positions, nodes, viewport.w, viewport.h));
  }, [positions, nodes, viewport.w, viewport.h]);

  const zoomBy = useCallback(
    (factor: number, anchorX?: number, anchorY?: number) => {
      setTransform((prev) => {
        const nextScale = Math.max(0.25, Math.min(3.5, prev.scale * factor));
        const ax = anchorX ?? viewport.w / 2;
        const ay = anchorY ?? viewport.h / 2;
        const worldX = (ax - prev.x) / prev.scale;
        const worldY = (ay - prev.y) / prev.scale;
        return {
          scale: nextScale,
          x: ax - worldX * nextScale,
          y: ay - worldY * nextScale,
        };
      });
    },
    [viewport.w, viewport.h]
  );

  // Attach non-passive wheel listener so preventDefault reliably stops background scroll
  const zoomByRef = useRef(zoomBy);
  zoomByRef.current = zoomBy;

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const handleWheel = (e: WheelEvent) => {
      e.preventDefault();
      e.stopPropagation();
      const rect = svg.getBoundingClientRect();
      const ax = e.clientX - rect.left;
      const ay = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      zoomByRef.current(factor, ax, ay);
    };
    svg.addEventListener("wheel", handleWheel, { passive: false });
    return () => svg.removeEventListener("wheel", handleWheel);
  }, [nodes.length, loading]);

  const labelCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const n of nodes) {
      counts[n.label] = (counts[n.label] ?? 0) + 1;
    }
    return Object.entries(counts).sort((a, b) => b[1] - a[1]);
  }, [nodes]);

  const nodeLabelById = useMemo(() => {
    const map: Record<string, string> = {};
    for (const n of nodes) {
      map[n.id] = n.label;
    }
    return map;
  }, [nodes]);

  const activeFocusId =
    filterLabel !== null
      ? hoveredNodeId
      : hoveredNodeId ?? selectedNode?.id ?? null;

  const focusedNeighbors = useMemo(() => {
    const set = new Set<string>();
    if (!activeFocusId) return set;
    set.add(activeFocusId);
    for (const e of normalizedEdges) {
      if (e.source === activeFocusId) set.add(e.target);
      if (e.target === activeFocusId) set.add(e.source);
    }
    return set;
  }, [activeFocusId, normalizedEdges]);

  const filterNeighborIds = useMemo(() => {
    const set = new Set<string>();
    if (!filterLabel) return set;
    for (const e of normalizedEdges) {
      if (nodeLabelById[e.source] === filterLabel) set.add(e.target);
      if (nodeLabelById[e.target] === filterLabel) set.add(e.source);
    }
    return set;
  }, [filterLabel, normalizedEdges, nodeLabelById]);

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    const dx = e.clientX - drag.startClientX;
    const dy = e.clientY - drag.startClientY;
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
      drag.moved = true;
    }
    if (drag.kind === "pan") {
      setTransform((prev) => ({
        ...prev,
        x: drag.startX + dx,
        y: drag.startY + dy,
      }));
    } else if (drag.kind === "node" && drag.nodeId) {
      const nid = drag.nodeId;
      setPositions((prev) => ({
        ...prev,
        [nid]: {
          x: drag.startX + dx / transform.scale,
          y: drag.startY + dy / transform.scale,
        },
      }));
    }
  };

  const handlePointerUp = () => {
    dragRef.current = null;
  };

  return (
    <div
      ref={containerRef}
      className="relative flex h-full w-full flex-col overflow-hidden rounded-lg border bg-slate-950/[0.02]"
      style={{
        backgroundImage:
          "radial-gradient(circle, rgba(100,116,139,0.22) 1px, transparent 1px)",
        backgroundSize: "20px 20px",
      }}
    >
      {/* Top Neo4j-style Label Legend */}
      {nodes.length > 0 && (
        <div className="z-10 flex flex-wrap items-center gap-1.5 border-b bg-card/90 px-3 py-2 backdrop-blur-xs">
          {labelCounts.map(([lbl, cnt]) => {
            const theme = GRAPH_LABEL_THEME[lbl] ?? DEFAULT_THEME;
            const active = filterLabel === lbl;
            return (
              <button
                key={lbl}
                type="button"
                onClick={() => {
                  const next = filterLabel === lbl ? null : lbl;
                  setFilterLabel(next);
                  if (next !== null && selectedNode && selectedNode.label !== next) {
                    onSelectNode(null);
                  }
                }}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition",
                  active
                    ? "ring-2 ring-slate-900/30"
                    : "opacity-90 hover:opacity-100",
                  theme.badge
                )}
              >
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: theme.fill }}
                />
                {lbl} ({cnt})
              </button>
            );
          })}
          {filterLabel && (
            <button
              type="button"
              onClick={() => setFilterLabel(null)}
              className="ml-1 text-[11px] text-muted-foreground hover:text-foreground"
            >
              Clear
            </button>
          )}
        </div>
      )}

      {/* Main Canvas Area */}
      <div className="relative min-h-0 flex-1">
        {loading ? (
          <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
            Loading subgraph…
          </div>
        ) : nodes.length === 0 ? (
          <div className="flex h-full items-center justify-center p-6 text-center text-sm text-muted-foreground">
            {emptyText}
          </div>
        ) : (
          <svg
            ref={svgRef}
            className="h-full w-full cursor-grab touch-none overscroll-none active:cursor-grabbing select-none"
            onPointerDown={(e) => {
              if (e.target !== e.currentTarget) return;
              dragRef.current = {
                kind: "pan",
                startClientX: e.clientX,
                startClientY: e.clientY,
                startX: transform.x,
                startY: transform.y,
                moved: false,
              };
            }}
            onPointerMove={handlePointerMove}
            onPointerUp={(e) => {
              if (
                e.target === e.currentTarget &&
                dragRef.current?.kind === "pan" &&
                !dragRef.current.moved
              ) {
                onSelectNode(null);
              }
              handlePointerUp();
            }}
            onPointerLeave={handlePointerUp}
          >
            <defs>
              <marker
                id={`kg-arrow-${isPopout ? "pop" : "in"}`}
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="6"
                markerHeight="6"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#64748b" />
              </marker>
              <marker
                id={`kg-arrow-hi-${isPopout ? "pop" : "in"}`}
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="7"
                markerHeight="7"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#2563eb" />
              </marker>
              <marker
                id={`kg-arrow-rag-${isPopout ? "pop" : "in"}`}
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="7"
                markerHeight="7"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#d97706" />
              </marker>
            </defs>

            <g
              transform={`translate(${transform.x}, ${transform.y}) scale(${transform.scale})`}
            >
              {/* Edges */}
              {normalizedEdges.map((edge) => {
                const p1 = positions[edge.source];
                const p2 = positions[edge.target];
                if (!p1 || !p2) return null;

                const isRag = RAG_REL_TYPES.has(edge.type);
                const matchesFocus =
                  activeFocusId !== null &&
                  (edge.source === activeFocusId || edge.target === activeFocusId);
                const matchesFilter =
                  filterLabel !== null &&
                  (nodeLabelById[edge.source] === filterLabel ||
                    nodeLabelById[edge.target] === filterLabel);
                const isHighlighted = matchesFocus || (activeFocusId === null && matchesFilter);
                const edgeOpacity =
                  activeFocusId !== null
                    ? matchesFocus
                      ? 1
                      : 0.14
                    : filterLabel !== null
                    ? matchesFilter
                      ? 0.9
                      : 0.12
                    : 1;

                const dx = p2.x - p1.x;
                const dy = p2.y - p1.y;
                const dist = Math.max(1, Math.sqrt(dx * dx + dy * dy));

                // Trim line to stop cleanly at target circle edge
                const trimEnd = NODE_RADIUS + 4;
                const trimStart = NODE_RADIUS + 1;
                const sx = p1.x + (dx / dist) * trimStart;
                const sy = p1.y + (dy / dist) * trimStart;
                const ex = p2.x - (dx / dist) * trimEnd;
                const ey = p2.y - (dy / dist) * trimEnd;

                // Curve offset for parallel/bidirectional edges or subtle separation
                const offsetScale =
                  edge.pairTotal > 1
                    ? (edge.pairIndex - (edge.pairTotal - 1) / 2) * 34
                    : 0;
                const nx = -dy / dist;
                const ny = dx / dist;
                const cx = (sx + ex) / 2 + nx * offsetScale;
                const cy = (sy + ey) / 2 + ny * offsetScale;

                // Quadratic midpoint at t=0.5
                const labelX = 0.25 * sx + 0.5 * cx + 0.25 * ex;
                const labelY = 0.25 * sy + 0.5 * cy + 0.25 * ey;

                const suffix = isPopout ? "pop" : "in";
                const markerId = isRag
                  ? `url(#kg-arrow-rag-${suffix})`
                  : isHighlighted
                  ? `url(#kg-arrow-hi-${suffix})`
                  : `url(#kg-arrow-${suffix})`;

                return (
                  <g
                    key={edge.id}
                    style={{ opacity: edgeOpacity }}
                    className="transition-opacity duration-150"
                  >
                    <path
                      d={
                        offsetScale === 0
                          ? `M ${sx} ${sy} L ${ex} ${ey}`
                          : `M ${sx} ${sy} Q ${cx} ${cy} ${ex} ${ey}`
                      }
                      fill="none"
                      stroke={
                        isRag
                          ? "#d97706"
                          : isHighlighted
                          ? "#2563eb"
                          : "#94a3b8"
                      }
                      strokeWidth={isHighlighted ? 2.2 : isRag ? 2 : 1.5}
                      strokeDasharray={isRag ? "5 3" : undefined}
                      markerEnd={markerId}
                    />
                    {showEdgeLabels && (
                      <g transform={`translate(${labelX}, ${labelY})`}>
                        <rect
                          x={-(edge.type.length * 3.1 + 6)}
                          y={-7.5}
                          width={edge.type.length * 6.2 + 12}
                          height={15}
                          rx={4}
                          fill={isRag ? "#fffbeb" : "#ffffff"}
                          stroke={isHighlighted ? "#93c5fd" : "#e2e8f0"}
                          strokeWidth={0.9}
                        />
                        <text
                          textAnchor="middle"
                          y={3}
                          className="fill-slate-600 text-[8.5px] font-semibold tracking-tight"
                        >
                          {edge.type}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}

              {/* Nodes */}
              {nodes.map((node) => {
                const pos = positions[node.id];
                if (!pos) return null;
                const theme = GRAPH_LABEL_THEME[node.label] ?? DEFAULT_THEME;
                const isSelected = selectedNode?.id === node.id;
                let nodeOpacity = 1;
                if (activeFocusId !== null) {
                  nodeOpacity = focusedNeighbors.has(node.id) ? 1 : 0.2;
                } else if (filterLabel !== null) {
                  if (node.label === filterLabel) {
                    nodeOpacity = 1;
                  } else if (filterNeighborIds.has(node.id)) {
                    nodeOpacity = 0.55;
                  } else {
                    nodeOpacity = 0.14;
                  }
                }

                return (
                  <g
                    key={node.id}
                    transform={`translate(${pos.x}, ${pos.y})`}
                    style={{ opacity: nodeOpacity }}
                    className="cursor-pointer transition-opacity duration-150"
                    onMouseEnter={() => setHoveredNodeId(node.id)}
                    onMouseLeave={() => setHoveredNodeId(null)}
                    onPointerDown={(e) => {
                      e.stopPropagation();
                      dragRef.current = {
                        kind: "node",
                        nodeId: node.id,
                        startClientX: e.clientX,
                        startClientY: e.clientY,
                        startX: pos.x,
                        startY: pos.y,
                        moved: false,
                      };
                    }}
                    onClick={(e) => {
                      e.stopPropagation();
                      onSelectNode(node);
                    }}
                  >
                    {isSelected && (
                      <circle
                        r={NODE_RADIUS + 6}
                        fill="none"
                        stroke="#0f172a"
                        strokeWidth={2}
                        strokeDasharray="3 2"
                      />
                    )}
                    <circle
                      r={NODE_RADIUS}
                      fill={theme.fill}
                      stroke={theme.stroke}
                      strokeWidth={2.5}
                    />
                    <text
                      textAnchor="middle"
                      y={3.5}
                      fill={theme.text}
                      className="pointer-events-none text-[10px] font-bold"
                    >
                      {getInsideCaption(node)}
                    </text>
                    {(hoveredNodeId === node.id || isSelected) && (
                      <g
                        transform={`translate(0, ${-(NODE_RADIUS + 18)})`}
                        className="pointer-events-none"
                      >
                        <rect
                          x={-68}
                          y={-10}
                          width={136}
                          height={20}
                          rx={5}
                          fill="#0f172a"
                          fillOpacity={0.92}
                        />
                        <text
                          textAnchor="middle"
                          y={3}
                          className="fill-white text-[9.5px] font-medium"
                        >
                          {getNodeDisplayName(node)}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}
            </g>
          </svg>
        )}

        {/* Bottom-Right Neo4j-style Canvas Controls */}
        {nodes.length > 0 && (
          <div className="absolute bottom-3 right-3 z-10 flex items-center gap-1 rounded-lg border bg-card/95 p-1 shadow-md backdrop-blur-xs">
            <button
              type="button"
              title="Zoom out"
              onClick={() => zoomBy(0.82)}
              className="rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <Minus className="h-3.5 w-3.5" />
            </button>
            <span className="min-w-[40px] text-center font-mono text-[11px] text-muted-foreground">
              {Math.round(transform.scale * 100)}%
            </span>
            <button
              type="button"
              title="Zoom in"
              onClick={() => zoomBy(1.22)}
              className="rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            <div className="mx-0.5 h-4 w-px bg-border" />
            <button
              type="button"
              title="Fit to screen"
              onClick={handleFitToScreen}
              className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <LocateFixed className="h-3.5 w-3.5" /> Fit
            </button>
            <button
              type="button"
              title="Re-run force layout"
              onClick={() => setLayoutSeed((s) => s + 1)}
              className="rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              title={showEdgeLabels ? "Hide edge labels" : "Show edge labels"}
              onClick={() => setShowEdgeLabels((v) => !v)}
              className={cn(
                "rounded p-1.5",
                showEdgeLabels
                  ? "bg-primary/10 text-primary"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground"
              )}
            >
              <Tag className="h-3.5 w-3.5" />
            </button>
            {!isPopout && (
              <button
                type="button"
                title="Pop out fullscreen graph"
                onClick={onTogglePopout}
                className="inline-flex items-center gap-1 rounded bg-primary/10 px-2 py-1 text-[11px] font-medium text-primary hover:bg-primary/20"
              >
                <Expand className="h-3.5 w-3.5" /> Pop out
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
