import { useEffect, useRef, useState } from "react";
import { api } from "../api/client.ts";
import { StatusBadge } from "./DashboardPage.tsx";
import { exportRunToPdf } from "../lib/exportRunPdf.ts";
import RouteMap, { type DestCoord } from "../components/RouteMap.tsx";
import type {
  AgentMessageOut,
  AgentRunOut,
  ApprovalRequestOut,
  InventoryItemOut,
  NextMonthResult,
  POApprovalDraft,
  RouteLegOut,
  SimulationStateOut,
} from "../types/api";

// Shape of AgentMessageOut.extra_data for the messages this page cares
// about grouping/rendering specially (procurement's PO draft/approval
// messages, logistics' shipping decision) — not every message carries all
// of these, and most carry none.
interface AgentMessageExtraData {
  purchase_order_id?: number;
  vendor_name?: string;
  total_amount?: number;
  total_qty?: number;
  rerouted?: boolean;
  route_id?: number;
  mode?: string;
  origin_region?: string | null;
  origin_country?: string | null;
  destination?: string;
}

function extra(m: AgentMessageOut): AgentMessageExtraData {
  return (m.extra_data as AgentMessageExtraData) || {};
}

interface SingleBlock {
  type: "single";
  message: AgentMessageOut;
}

interface PoBlock {
  type: "po";
  poId: number;
  vendorName: string | null;
  totalAmount: number | null;
  totalQty: number | null;
  rerouted: boolean;
  routeId: number | null;
  mode: string | null;
  originRegion: string | null;
  originCountry: string | null;
  destination: string | null;
  messages: AgentMessageOut[];
}

type MessageBlock = SingleBlock | PoBlock;

// Groups a run's chronological messages into render blocks: a message
// carrying extra_data.purchase_order_id joins a bordered box with every
// other message for that same PO (procurement's draft/approval messages
// plus logistics' shipping decision), wherever in the run they occurred;
// everything else (forecasting, supplier-scoring, the supervisor summary,
// the delay-check line) stays in the plain timeline. Blocks appear in the
// order each PO/message first showed up, so the run still reads top-to-
// bottom the way it happened.
function groupMessagesByPO(messages: AgentMessageOut[]): MessageBlock[] {
  const sorted = [...messages].sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
  const blocks: MessageBlock[] = [];
  const poBlocks = new Map<number, PoBlock>();
  for (const m of sorted) {
    const data = extra(m);
    const poId = data.purchase_order_id;
    if (!poId) {
      blocks.push({ type: "single", message: m });
      continue;
    }
    let block = poBlocks.get(poId);
    if (!block) {
      block = {
        type: "po", poId, vendorName: null, totalAmount: null, totalQty: null, rerouted: false,
        routeId: null, mode: null, originRegion: null, originCountry: null, destination: null,
        messages: [],
      };
      poBlocks.set(poId, block);
      blocks.push(block);
    }
    block.messages.push(m);
    if (data.vendor_name) block.vendorName = data.vendor_name;
    if (data.total_amount != null) block.totalAmount = data.total_amount;
    if (data.total_qty != null) block.totalQty = data.total_qty;
    if (data.rerouted) block.rerouted = true;
    // Logistics' shipping-decision message carries the booked route's mode/
    // region — an international (non-"truck") lane is what earns the map.
    if (data.route_id != null && data.mode) {
      block.routeId = data.route_id;
      block.mode = data.mode;
      block.originRegion = data.origin_region ?? null;
      block.originCountry = data.origin_country ?? null;
      block.destination = data.destination ?? null;
    }
  }
  return blocks;
}

function isGlobalRoute(block: PoBlock): boolean {
  return !!block.mode && block.mode !== "truck";
}

function MessageRow({ m }: { m: AgentMessageOut }) {
  return (
    <div className="timeline-item">
      <div className="timeline-agent">{m.agent_name}</div>
      <div className="timeline-content">{m.content}</div>
      <div className="timeline-time">{new Date(m.created_at).toLocaleTimeString()}</div>
    </div>
  );
}

type LegsState = RouteLegOut[] | "loading" | "error";

interface RunTimelineProps {
  messages: AgentMessageOut[] | undefined;
  warehousesByName: Record<string, DestCoord>;
}

function RunTimeline({ messages, warehousesByName }: RunTimelineProps) {
  const blocks = groupMessagesByPO(messages || []);
  const [expandedMapPoId, setExpandedMapPoId] = useState<number | null>(null);
  const [legsByRoute, setLegsByRoute] = useState<Record<number, LegsState>>({});

  function toggleMap(block: PoBlock) {
    if (expandedMapPoId === block.poId) {
      setExpandedMapPoId(null);
      return;
    }
    setExpandedMapPoId(block.poId);
    const routeId = block.routeId;
    if (routeId != null && !legsByRoute[routeId]) {
      setLegsByRoute((prev) => ({ ...prev, [routeId]: "loading" }));
      api
        .getRoute(routeId)
        .then((r) => setLegsByRoute((prev) => ({ ...prev, [routeId]: r.legs || [] })))
        .catch(() => setLegsByRoute((prev) => ({ ...prev, [routeId]: "error" })));
    }
  }

  return (
    <div className="timeline">
      {blocks.map((b) =>
        b.type === "single" ? (
          // Prefixed so this never collides with a PoBlock's "po-<id>" key
          // below — message ids and purchase-order ids are independent
          // auto-increment sequences from different tables, so a plain
          // message.id and a plain poId can (and in practice do) share the
          // same integer, e.g. message id 2 and PO id 2 in the same run.
          // React keys everything in this one list together, so an
          // unprefixed collision made it treat a "single" block and a "po"
          // block as the same element across renders — which is what
          // produced the duplicated-looking sections when switching
          // between runs (React's reconciler carried over stale content
          // from whichever block had used that key in the previous run).
          <MessageRow key={`m-${b.message.id}`} m={b.message} />
        ) : (
          <div
            key={`po-${b.poId}`}
            style={{
              border: `1px solid ${b.rerouted ? "var(--warn)" : "var(--panel-border)"}`,
              borderRadius: 10,
              padding: "10px 12px",
              margin: "10px 0",
              background: "rgba(37,99,235,0.03)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
              <div style={{ fontSize: 12.5, fontWeight: 600 }}>
                Purchase Order {b.poId}
                {b.vendorName ? ` — ${b.vendorName}` : ""}
                {b.totalAmount != null ? ` — $${b.totalAmount.toFixed(2)}` : ""}
                {b.totalQty != null && (
                  <span style={{ fontWeight: 400, color: "var(--text-dim)" }}> · qty ordered {b.totalQty}</span>
                )}
              </div>
              <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                {b.rerouted && <span className="badge badge-warn">rerouted</span>}
                {isGlobalRoute(b) && (
                  <button className="secondary" style={{ padding: "3px 10px", fontSize: 12 }} onClick={() => toggleMap(b)}>
                    {expandedMapPoId === b.poId ? "Hide map" : "Map"}
                  </button>
                )}
              </div>
            </div>
            {b.messages.map((m) => (
              <MessageRow key={m.id} m={m} />
            ))}
            {expandedMapPoId === b.poId && isGlobalRoute(b) && (
              <div style={{ marginTop: 10 }}>
                {b.routeId == null ? null : legsByRoute[b.routeId] === "loading" ? (
                  <div style={{ fontSize: 13, color: "var(--text-dim)" }}>Loading route…</div>
                ) : legsByRoute[b.routeId] === "error" ? (
                  <div style={{ fontSize: 13, color: "var(--bad)" }}>Couldn't load route detail.</div>
                ) : (
                  <RouteMap
                    primaryLegs={(legsByRoute[b.routeId] as RouteLegOut[]) || []}
                    destCoord={b.destination ? warehousesByName[b.destination] : undefined}
                    originCountry={b.originCountry}
                  />
                )}
              </div>
            )}
          </div>
        )
      )}
    </div>
  );
}

interface RunListEntryProps {
  run: AgentRunOut;
  selected: boolean;
  onClick: () => void;
}

function RunListEntry({ run, selected, onClick }: RunListEntryProps) {
  const label = run.target_product_name
    ? run.target_product_name + (run.vendor_name ? ` → ${run.vendor_name}` : "")
    : "Full inventory sweep";
  return (
    <button
      className="secondary"
      onClick={onClick}
      style={{
        textAlign: "left", display: "flex", flexDirection: "column", gap: 2,
        background: selected ? "rgba(37,99,235,0.1)" : "transparent",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
        <span style={{ fontSize: 12.5, fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {label}
        </span>
        <StatusBadge status={run.status} />
      </div>
      <div style={{ fontSize: 11, color: "var(--text-dim)" }}>
        {run.id} · {new Date(run.started_at).toLocaleString()}
      </div>
      {run.sim_date && (
        <div style={{ fontSize: 10.5, color: "var(--text-dim)", opacity: 0.75 }}>
          sim-date: {new Date(run.sim_date + "T00:00:00").toLocaleDateString()}
        </div>
      )}
    </button>
  );
}

const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

function humanize(s: string | null | undefined): string {
  return (s || "").replace(/_/g, " ");
}

// Local keyed-by-"sweep"-or-product-id tracker for which "Run agent"
// buttons have already fired this simulated month.
type RanThisMonthKey = number | "sweep";

interface ApprovalChecksState {
  approvalId: number | null;
  checked: Record<number, boolean>;
}

export default function AgentsPage() {
  const [runs, setRuns] = useState<AgentRunOut[]>([]);
  const [lowStock, setLowStock] = useState<InventoryItemOut[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [selectedRun, setSelectedRun] = useState<AgentRunOut | null>(null);
  const [goal, setGoal] = useState(
    "Scan inventory, forecast demand, reorder low-stock items, and check shipment delays."
  );
  const [triggeringId, setTriggeringId] = useState<RanThisMonthKey | null>(null);
  // product_id's (plus "sweep") whose "Run agent" button has already been
  // pressed this simulated month — stays disabled until the next "Next
  // month" advance succeeds, not just while the request is in-flight.
  const [ranThisMonth, setRanThisMonth] = useState<Set<RanThisMonthKey>>(() => new Set());
  const [error, setError] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | undefined>(undefined);

  // Per-vendor checkbox state for the pending approval panel — keyed by
  // approval id so a brand-new pending approval always starts every vendor
  // checked (the default, "approve everything" stance), even if the
  // previous approval left some unchecked.
  const [approvalChecks, setApprovalChecks] = useState<ApprovalChecksState>({ approvalId: null, checked: {} });

  const [warehousesByName, setWarehousesByName] = useState<Record<string, DestCoord>>({});
  const [warehousesById, setWarehousesById] = useState<Record<number, string>>({});
  const [simState, setSimState] = useState<SimulationStateOut | null>(null);
  const [timeSpanYears, setTimeSpanYears] = useState(1);
  const [starting, setStarting] = useState(false);
  const [advancing, setAdvancing] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);
  const [lastMonthResult, setLastMonthResult] = useState<NextMonthResult | null>(null);

  useEffect(() => {
    loadRuns();
    loadLowStock();
    api.getSimState().then(setSimState).catch((e: Error) => setSimError(e.message));
    api.listWarehouses().then((warehouses) => {
      setWarehousesByName(
        Object.fromEntries(
          warehouses
            .filter((w) => w.latitude != null && w.longitude != null)
            .map((w) => [w.name, { lat: w.latitude as number, lng: w.longitude as number, name: w.name }])
        )
      );
      setWarehousesById(Object.fromEntries(warehouses.map((w) => [w.id, w.name])));
    }).catch(() => {});
    return () => clearInterval(pollRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function startSimulation() {
    setStarting(true);
    setSimError(null);
    try {
      const state = await api.startSimulation(timeSpanYears);
      setSimState(state);
      setLastMonthResult(null);
    } catch (e) {
      setSimError((e as Error).message);
    } finally {
      setStarting(false);
    }
  }

  async function advanceMonth() {
    setAdvancing(true);
    setSimError(null);
    try {
      const result = await api.nextMonth();
      setSimState({
        year: result.year, month: result.month,
        elapsed_months: result.elapsed_months, time_span_months: result.time_span_months,
        finished: result.finished,
      });
      setLastMonthResult(result);
      // A new month resets which "Run agent" buttons are available again.
      setRanThisMonth(new Set());
      // New/resolved disruptions and restocked/sold-down inventory affect
      // what's low-stock and what the logistics agent will see next run.
      loadLowStock();
    } catch (e) {
      setSimError((e as Error).message);
    } finally {
      setAdvancing(false);
    }
  }

  useEffect(() => {
    if (!selectedId) return;
    loadRun(selectedId);
    clearInterval(pollRef.current);
    // Poll while a run is active so the timeline and any pending approval
    // appear without the user having to refresh manually.
    pollRef.current = setInterval(() => loadRun(selectedId, true), 2500);
    return () => clearInterval(pollRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  function loadRuns() {
    api.listRuns().then((r) => {
      setRuns(r);
      if (!selectedId && r.length > 0) setSelectedId(r[0].id);
    }).catch((e: Error) => setError(e.message));
  }

  function loadLowStock() {
    api.listInventory(true).then(setLowStock).catch((e: Error) => setError(e.message));
  }

  function loadRun(id: number, silent = false) {
    api.getRun(id).then((r) => {
      setSelectedRun(r);
      if (r.status === "completed" || r.status === "failed") {
        clearInterval(pollRef.current);
      }
    }).catch((e: Error) => {
      if (!silent) setError(e.message);
    });
  }

  async function triggerItemRun(item: InventoryItemOut) {
    setTriggeringId(item.product_id);
    setError(null);
    try {
      const run = await api.triggerRun(
        `Forecast demand, reorder ${item.product?.name}, and book its shipment.`,
        "manual",
        item.product_id
      );
      setTriggeringId(null);
      setRanThisMonth((prev) => new Set(prev).add(item.product_id));
      setSelectedId(run.id);
      loadRuns();
    } catch (e) {
      setTriggeringId(null);
      setError((e as Error).message);
    }
  }

  async function triggerSweep() {
    setTriggeringId("sweep");
    setError(null);
    try {
      const run = await api.triggerRun(goal, "manual");
      setTriggeringId(null);
      // A full sweep covers every low-stock item in one pass, so grey out
      // each item's individual "Run agent" button too, not just the sweep
      // button itself.
      setRanThisMonth((prev) => {
        const next = new Set(prev).add("sweep");
        for (const item of lowStock) next.add(item.product_id);
        return next;
      });
      setSelectedId(run.id);
      loadRuns();
    } catch (e) {
      setTriggeringId(null);
      setError((e as Error).message);
    }
  }

  async function decide(approvalId: number, approve: boolean) {
    setError(null);
    try {
      await api.decideApproval(approvalId, approve);
      if (selectedId) loadRun(selectedId);
      loadRuns();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  // Submits the current per-vendor checkbox state as a decisions dict
  // ({vendor_id: true/false}) rather than one blanket approve/reject.
  async function submitVendorDecisions(approvalId: number, checked: Record<number, boolean>) {
    setError(null);
    try {
      await api.decideApproval(approvalId, true, "user", checked);
      if (selectedId) loadRun(selectedId);
      loadRuns();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const pendingApproval: ApprovalRequestOut | undefined = selectedRun?.approvals?.find((a) => a.status === "pending");
  const pendingDrafts: POApprovalDraft[] =
    (pendingApproval?.payload as { drafts?: POApprovalDraft[] } | undefined)?.drafts || [];

  // Every new pending approval starts fully checked (approve everything by
  // default) — reset whenever the approval id changes, not on every render.
  useEffect(() => {
    if (!pendingApproval) return;
    const checked: Record<number, boolean> = {};
    for (const d of pendingDrafts) checked[d.vendor_id] = true;
    setApprovalChecks({ approvalId: pendingApproval.id, checked });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingApproval?.id]);

  return (
    <div>
      <h1>Workflow</h1>
      <p className="page-subtitle">
        LangGraph pipeline — forecasting → supplier scoring → procurement → logistics →
        supervisor — reasoning narrated by a local qwen2.5:7b model via Ollama. Each low-stock
        item below gets its own run, so a run's result (and the Shipments/Routes it books)
        stays about one procurement instead of a mixed batch; large purchase orders still pause
        for your approval.
      </p>
      {error && <div className="error-banner">{error}</div>}

      <div className="panel">
        <h2>Time evolver</h2>
        <p style={{ fontSize: 13, color: "var(--text-dim)", marginTop: -6, marginBottom: 12 }}>
          Advance the world a month at a time: inventory sells down, shipments that have reached
          their ETA arrive and restock, any disruption due to clear is resolved, and one new
          simulated news disruption is generated and linked onto a real shipping lane — same
          disruption model the Routes page and the logistics agent already use.
        </p>
        {simError && <div className="error-banner">{simError}</div>}

        <div style={{ display: "flex", alignItems: "center", gap: 20, flexWrap: "wrap" }}>
          <div>
            <div style={{ fontSize: 22, fontWeight: 600 }}>
              {simState ? `${MONTH_NAMES[simState.month - 1]} ${simState.year}` : "—"}
            </div>
            {simState && (
              <div style={{ fontSize: 12, color: "var(--text-dim)" }}>
                Month {simState.elapsed_months} of {simState.time_span_months}
                {simState.finished ? " — time span complete" : ""}
              </div>
            )}
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <label style={{ fontSize: 13 }}>Time span</label>
            <select
              value={timeSpanYears}
              onChange={(e) => setTimeSpanYears(Number(e.target.value))}
              style={{ background: "#f5f7fa", border: "1px solid var(--panel-border)", borderRadius: 8, padding: "7px 10px", fontSize: 13 }}
            >
              {[1, 2, 3, 4, 5].map((y) => (
                <option key={y} value={y}>{y} year{y > 1 ? "s" : ""}</option>
              ))}
            </select>
            <button className="secondary" onClick={startSimulation} disabled={starting}>
              {starting ? "Starting..." : simState ? "Restart" : "Start"}
            </button>
          </div>

          <button onClick={advanceMonth} disabled={advancing || !simState || simState.finished}>
            {advancing ? "Advancing..." : "Next month"}
          </button>
        </div>

        {lastMonthResult && (
          <div style={{ marginTop: 16, display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", gap: 10, fontSize: 13, flexWrap: "wrap" }}>
              <span className="badge badge-neutral">{lastMonthResult.sales_reductions.length} item(s) sold down</span>
              <span className="badge badge-neutral">{lastMonthResult.shipments_arrived.length} shipment(s) arrived</span>
              {lastMonthResult.resolved_disruptions.length > 0 && (
                <span className="badge badge-ok">{lastMonthResult.resolved_disruptions.length} disruption(s) resolved</span>
              )}
            </div>

            <div style={{ background: "#f5f7fa", borderRadius: 8, padding: 12 }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4 }}>
                <span className="badge badge-warn">{humanize(lastMonthResult.new_disruption.category)}</span>
                <strong style={{ fontSize: 13.5 }}>{lastMonthResult.new_disruption.title}</strong>
              </div>
              <div style={{ fontSize: 13, color: "var(--text-dim)" }}>{lastMonthResult.new_disruption.description}</div>
              <div style={{ fontSize: 11.5, marginTop: 6, color: "var(--text-dim)" }}>
                {lastMonthResult.new_disruption.affected_route_ids.length} route(s) affected · resolves{" "}
                {lastMonthResult.new_disruption.resolved_at
                  ? new Date(lastMonthResult.new_disruption.resolved_at).toLocaleDateString()
                  : "—"}{" "}
                · full detail on the Routes page
              </div>
            </div>

            {lastMonthResult.shipments_arrived.length > 0 && (
              <div style={{ fontSize: 13 }}>
                {lastMonthResult.shipments_arrived.map((s) => (
                  <div key={s.shipment_id} style={{ marginBottom: 4 }}>
                    • Shipment {s.shipment_id} delivered to {s.destination || "—"}:{" "}
                    {s.restocked_items.map((ri) => `${ri.sku} +${ri.restocked_qty} (now ${ri.qty_after})`).join(", ") || "nothing to restock"}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="panel">
        <h2>Low-stock items — run agent per item</h2>
        {lowStock.length === 0 ? (
          <div className="empty-state">Nothing is currently low on stock.</div>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Product</th>
                  <th>Warehouse</th>
                  <th>Available</th>
                  <th>Reorder pt.</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {lowStock.map((item) => (
                  <tr key={item.id}>
                    <td>{item.product?.name}</td>
                    <td>{warehousesById[item.warehouse_id] || "—"}</td>
                    {/* Floor at zero — once on-hand is zero there's nothing left to sell/ship,
                        whatever "reserved" looks like on paper from seed data. */}
                    <td>{Math.max(0, item.qty_on_hand - item.qty_reserved)}</td>
                    <td>{item.reorder_point}</td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        className="secondary"
                        disabled={triggeringId === item.product_id || ranThisMonth.has(item.product_id)}
                        onClick={() => triggerItemRun(item)}
                        title={ranThisMonth.has(item.product_id) ? "Already ran this month — advance to next month to run again" : undefined}
                      >
                        {triggeringId === item.product_id
                          ? "Starting..."
                          : ranThisMonth.has(item.product_id)
                          ? "Ran this month"
                          : "Run agent"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div style={{ marginTop: 16, paddingTop: 14, borderTop: "1px solid var(--panel-border)" }}>
          <div style={{ fontSize: 12.5, color: "var(--text-dim)", marginBottom: 8 }}>
            Or run everything at once (one combined run across every low-stock item, plus the
            shipment-delay check):
          </div>
          <textarea
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            rows={2}
            style={{
              width: "100%", background: "#f5f7fa", color: "inherit", border: "1px solid var(--panel-border)",
              borderRadius: 8, padding: 10, fontSize: 13, marginBottom: 10, resize: "vertical",
            }}
          />
          <button
            onClick={triggerSweep}
            disabled={triggeringId === "sweep" || ranThisMonth.has("sweep")}
            title={ranThisMonth.has("sweep") ? "Already ran this month — advance to next month to run again" : undefined}
          >
            {triggeringId === "sweep" ? "Starting..." : ranThisMonth.has("sweep") ? "Ran this month" : "Run full sweep"}
          </button>
        </div>
      </div>

      <div style={{ display: "flex", gap: 20 }}>
        <div className="panel" style={{ width: 280, flexShrink: 0 }}>
          <h2>Runs</h2>
          {runs.length === 0 ? (
            <div className="empty-state">No runs yet.</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              {runs.map((r) => (
                <RunListEntry key={r.id} run={r} selected={r.id === selectedId} onClick={() => setSelectedId(r.id)} />
              ))}
            </div>
          )}
        </div>

        <div style={{ flex: 1 }}>
          {!selectedRun ? (
            <div className="panel"><div className="empty-state">Select a run to see its timeline.</div></div>
          ) : (
            <>
              {pendingApproval && (
                <div className="panel" style={{ borderColor: "var(--warn)" }}>
                  <div className="flex-row">
                    <h2 style={{ color: "var(--warn)" }}>Approval needed</h2>
                    <span className="badge badge-warn">waiting on you</span>
                  </div>
                  <p style={{ fontSize: 13 }}>{pendingApproval.description}</p>
                  {pendingDrafts.map((d) => {
                    const hasSurcharge = d.baseline_total_amount != null && d.total_amount > d.baseline_total_amount + 0.005;
                    const checked = approvalChecks.approvalId === pendingApproval.id
                      ? !!approvalChecks.checked[d.vendor_id]
                      : true;
                    return (
                      <label
                        key={d.vendor_id}
                        style={{
                          display: "flex", alignItems: "baseline", gap: 8, fontSize: 13, marginBottom: 6,
                          color: "var(--text-dim)", cursor: "pointer",
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) =>
                            setApprovalChecks((prev) => ({
                              approvalId: pendingApproval.id,
                              checked: { ...prev.checked, [d.vendor_id]: e.target.checked },
                            }))
                          }
                        />
                        <span>
                          {d.vendor_name}: ${d.total_amount.toFixed(2)}
                          {hasSurcharge && (
                            <span style={{ color: "var(--warn)" }}> (baseline ${d.baseline_total_amount.toFixed(2)})</span>
                          )}
                          {" "}({d.lines.length} line item(s))
                          {hasSurcharge && d.cost_disruptions?.length > 0 && (
                            <span title={d.cost_disruptions.join(", ")} style={{ marginLeft: 4, cursor: "help" }}>
                              ⚠︎
                            </span>
                          )}
                        </span>
                      </label>
                    );
                  })}
                  <div style={{ display: "flex", gap: 10, marginTop: 12 }}>
                    <button onClick={() => submitVendorDecisions(pendingApproval.id, approvalChecks.checked)}>
                      Submit decisions
                    </button>
                    <button className="secondary" onClick={() => decide(pendingApproval.id, true)}>Approve all</button>
                    <button className="danger" onClick={() => decide(pendingApproval.id, false)}>Reject all</button>
                  </div>
                </div>
              )}

              <div className="panel">
                <div className="flex-row">
                  <h2>
                    Run {selectedRun.id}
                    {selectedRun.target_product_name ? ` — ${selectedRun.target_product_name}` : ""}
                  </h2>
                  <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                    <StatusBadge status={selectedRun.status} />
                    {(selectedRun.status === "completed" || selectedRun.status === "failed") && (
                      <button className="secondary" onClick={() => exportRunToPdf(selectedRun)}>
                        Export to PDF
                      </button>
                    )}
                  </div>
                </div>
                {selectedRun.summary && (
                  <div style={{ fontSize: 13.5, background: "#f5f7fa", borderRadius: 8, padding: 12, marginBottom: 14 }}>
                    {selectedRun.summary}
                  </div>
                )}
                <RunTimeline messages={selectedRun.messages} warehousesByName={warehousesByName} />
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
