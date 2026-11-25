import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api/client.ts";
import type { AgentRunOut, CatalogStats, DashboardKPIs } from "../types/api";

export default function DashboardPage() {
  const [kpis, setKpis] = useState<DashboardKPIs | null>(null);
  const [catalogStats, setCatalogStats] = useState<CatalogStats | null>(null);
  const [runs, setRuns] = useState<AgentRunOut[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    load();
  }, []);

  function load() {
    setError(null);
    Promise.all([api.getKpis(), api.getCatalogStats(), api.listRuns()])
      .then(([k, c, r]) => {
        setKpis(k);
        setCatalogStats(c);
        setRuns(r.slice(0, 5));
      })
      .catch((e: Error) => setError(e.message));
  }

  return (
    <div>
      <h1>Dashboard</h1>
      <p className="page-subtitle">Live snapshot of inventory, procurement, and shipping health.</p>
      {error && <div className="error-banner">{error}</div>}

      {catalogStats && (
        <div className="panel" style={{ marginBottom: 16 }}>
          <div className="flex-row">
            <h2>Catalog</h2>
          </div>
          <p style={{ fontSize: 12.5, color: "var(--text-dim)", margin: "-4px 0 10px" }}>
            Reference data set up in the database — vendors, products, warehouses, and the sourcing/shipping options
            between them. Counted live from the database, so this updates automatically if the data changes.
          </p>
          <div className="kpi-grid">
            <Kpi label="Vendors" value={catalogStats.vendor_count} />
            <Kpi label="Products" value={catalogStats.product_count} />
            <Kpi label="Warehouses" value={catalogStats.warehouse_count} />
            <Kpi label="Vendor sourcing options" value={catalogStats.vendor_sourcing_option_count} />
            <Kpi label="Candidate shipping routes" value={catalogStats.shipping_route_count} />
          </div>
        </div>
      )}

      {kpis && (
        <div className="kpi-grid">
          <Kpi label="Total SKUs" value={kpis.total_skus} />
          <Kpi label="Low stock items" value={kpis.low_stock_count} tone={kpis.low_stock_count > 0 ? "warn" : "ok"} />
          <Kpi label="Open purchase orders" value={kpis.open_purchase_orders} />
          <Kpi label="Pending approvals" value={kpis.pending_approvals} tone={kpis.pending_approvals > 0 ? "warn" : "ok"} />
          <Kpi label="Shipments in transit" value={kpis.shipments_in_transit} />
          <Kpi label="Shipments delayed" value={kpis.shipments_delayed} tone={kpis.shipments_delayed > 0 ? "bad" : "ok"} />
          <Kpi label="Inventory value" value={`$${kpis.inventory_value.toLocaleString()}`} />
        </div>
      )}

      <div className="panel">
        <div className="flex-row">
          <h2>Recent agent runs</h2>
          <button className="secondary" onClick={load}>Refresh</button>
        </div>
        {runs.length === 0 ? (
          <div className="empty-state">No agent runs yet — trigger one from the Workflow page.</div>
        ) : (
          <table>
            <thead>
              <tr><th>Run</th><th>Trigger</th><th>Status</th><th>Started</th></tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td>{r.id}</td>
                  <td>{r.trigger}</td>
                  <td><StatusBadge status={r.status} /></td>
                  <td>
                    {new Date(r.started_at).toLocaleString()}
                    {r.sim_date && (
                      <span style={{ color: "var(--text-dim)", opacity: 0.75 }}>
                        {" "}(sim-date: {new Date(r.sim_date + "T00:00:00").toLocaleDateString()})
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

interface KpiProps {
  label: string;
  value: ReactNode;
  tone?: "bad" | "warn" | "ok";
}

function Kpi({ label, value, tone }: KpiProps) {
  return (
    <div className="kpi-card">
      <div className="kpi-value" style={{ color: tone === "bad" ? "var(--bad)" : tone === "warn" ? "var(--warn)" : undefined }}>
        {value}
      </div>
      <div className="kpi-label">{label}</div>
    </div>
  );
}

const STATUS_BADGE_MAP: Record<string, string> = {
  running: "badge-neutral",
  waiting_approval: "badge-warn",
  running_approval: "badge-neutral",
  completed: "badge-ok",
  failed: "badge-bad",
  draft: "badge-neutral",
  pending_approval: "badge-warn",
  approved: "badge-ok",
  rejected: "badge-bad",
  sent: "badge-neutral",
  received: "badge-ok",
  cancelled: "badge-bad",
  pending: "badge-neutral",
  in_transit: "badge-neutral",
  delayed: "badge-bad",
  delivered: "badge-ok",
  exception: "badge-bad",
};

export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge ${STATUS_BADGE_MAP[status] || "badge-neutral"}`}>{status.replace(/_/g, " ")}</span>;
}
