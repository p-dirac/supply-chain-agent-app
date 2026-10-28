import { Fragment, useEffect, useState } from "react";
import { api } from "../api/client.js";

export default function InventoryPage() {
  const [items, setItems] = useState([]);
  const [lowStockOnly, setLowStockOnly] = useState(false);
  const [error, setError] = useState(null);
  const [expandedProductId, setExpandedProductId] = useState(null);
  const [vendorOptions, setVendorOptions] = useState({}); // productId -> candidates[] | "loading" | "error"

  useEffect(() => {
    load();
  }, [lowStockOnly]);

  function load() {
    setError(null);
    api.listInventory(lowStockOnly).then(setItems).catch((e) => setError(e.message));
  }

  function adjust(item, delta) {
    api.adjustInventory(item.id, delta).then(load).catch((e) => setError(e.message));
  }

  function toggleSuppliers(productId) {
    if (expandedProductId === productId) {
      setExpandedProductId(null);
      return;
    }
    setExpandedProductId(productId);
    if (!vendorOptions[productId]) {
      setVendorOptions((prev) => ({ ...prev, [productId]: "loading" }));
      api
        .scoredVendorOptions(productId)
        .then((candidates) => setVendorOptions((prev) => ({ ...prev, [productId]: candidates })))
        .catch(() => setVendorOptions((prev) => ({ ...prev, [productId]: "error" })));
    }
  }

  return (
    <div>
      <h1>Inventory</h1>
      <p className="page-subtitle">Stock on hand across warehouses. Items at or below their reorder point are flagged for the procurement agent.</p>
      {error && <div className="error-banner">{error}</div>}

      <div className="panel">
        <div className="flex-row">
          <h2>{lowStockOnly ? "Low-stock items" : "All items"}</h2>
          <label style={{ fontSize: 13, display: "flex", alignItems: "center", gap: 6 }}>
            <input type="checkbox" checked={lowStockOnly} onChange={(e) => setLowStockOnly(e.target.checked)} />
            Low stock only
          </label>
        </div>
        {items.length === 0 ? (
          <div className="empty-state">No inventory items found.</div>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>SKU</th><th>Product</th><th>On hand</th><th>Reserved</th>
                  <th>Available</th><th>Reorder pt.</th><th>Status</th><th></th>
                </tr>
              </thead>
              <tbody>
                {items.map((it) => {
                  const available = it.qty_on_hand - it.qty_reserved;
                  const low = available <= it.reorder_point;
                  const productId = it.product?.id;
                  const expanded = expandedProductId === productId;
                  const options = vendorOptions[productId];
                  return (
                    <Fragment key={it.id}>
                      <tr>
                        <td>{it.product?.sku}</td>
                        <td>{it.product?.name}</td>
                        <td>{it.qty_on_hand}</td>
                        <td>{it.qty_reserved}</td>
                        <td>{available}</td>
                        <td>{it.reorder_point}</td>
                        <td><span className={`badge ${low ? "badge-warn" : "badge-ok"}`}>{low ? "low" : "ok"}</span></td>
                        <td style={{ display: "flex", gap: 6 }}>
                          <button className="secondary" onClick={() => adjust(it, -10)}>-10</button>
                          <button className="secondary" onClick={() => adjust(it, 10)}>+10</button>
                          {productId && (
                            <button className="secondary" onClick={() => toggleSuppliers(productId)}>
                              {expanded ? "Hide suppliers" : "Suppliers"}
                            </button>
                          )}
                        </td>
                      </tr>
                      {expanded && (
                        <tr>
                          <td colSpan={8} style={{ background: "#f5f7fa" }}>
                            <SupplierComparison options={options} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function SupplierComparison({ options }) {
  if (options === "loading") {
    return <div style={{ fontSize: 13, padding: 8 }}>Scoring vendor options…</div>;
  }
  if (options === "error") {
    return <div style={{ fontSize: 13, padding: 8, color: "var(--bad)" }}>Couldn't load vendor options.</div>;
  }
  if (!options || options.length === 0) {
    return (
      <div style={{ fontSize: 13, padding: 8, color: "var(--text-dim)" }}>
        No vendor sourcing options on file for this product.
      </div>
    );
  }
  return (
    <div style={{ padding: 8 }}>
      <div style={{ fontSize: 12, color: "var(--text-dim)", marginBottom: 6 }}>
        Same cost / lead-time / reliability scoring the supplier-scoring agent uses — best
        composite score first.
      </div>
      <table>
        <thead>
          <tr>
            <th>Vendor</th><th>Unit cost</th><th>Lead time</th><th>Reliability</th>
            <th>Min order</th><th>Composite score</th><th></th>
          </tr>
        </thead>
        <tbody>
          {options.map((c, i) => (
            <tr key={c.vendor_product_id}>
              <td>{c.vendor_name}</td>
              <td>${c.unit_cost.toFixed(2)}</td>
              <td>{c.lead_time_days}d</td>
              <td>{Math.round(c.reliability_score * 100)}%</td>
              <td>{c.min_order_qty}</td>
              <td>{c.composite_score.toFixed(3)}</td>
              <td>{i === 0 && <span className="badge badge-ok">top pick</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
