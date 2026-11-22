import { useEffect, useState } from "react";
import { api } from "../api/client.ts";
import { StatusBadge } from "./DashboardPage.tsx";
import type { PurchaseOrderOut } from "../types/api";

export default function ProcurementPage() {
  const [pos, setPos] = useState<PurchaseOrderOut[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    load();
  }, []);

  function load() {
    setError(null);
    api.listPurchaseOrders().then(setPos).catch((e: Error) => setError(e.message));
  }

  return (
    <div>
      <h1>Procurement</h1>
      <p className="page-subtitle">Purchase orders drafted by the procurement agent and placed manually.</p>
      {error && <div className="error-banner">{error}</div>}

      <div className="panel">
        <div className="flex-row">
          <h2>Purchase orders</h2>
          <button className="secondary" onClick={load}>Refresh</button>
        </div>
        {pos.length === 0 ? (
          <div className="empty-state">No purchase orders yet.</div>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>PO</th><th>Vendor</th><th>Lines</th><th>Total</th>
                  <th>Expected</th><th>Status</th><th>Created by</th>
                </tr>
              </thead>
              <tbody>
                {pos.map((po) => (
                  <tr key={po.id}>
                    <td>{po.id}</td>
                    <td>{po.vendor?.name}</td>
                    <td>{po.lines.map((l) => l.product?.sku).join(", ")}</td>
                    <td>${po.total_amount.toFixed(2)}</td>
                    <td>{po.expected_date || "—"}</td>
                    <td><StatusBadge status={po.status} /></td>
                    <td>{po.created_by}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
