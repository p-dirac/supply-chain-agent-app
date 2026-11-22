import { Fragment, useEffect, useState } from "react";
import { api } from "../api/client.ts";
import type { InventoryItemOut, VendorCandidateOut } from "../types/api";

type SortKey = "product" | "warehouse" | "available" | null;
type SortDir = "asc" | "desc";
type VendorOptionsState = VendorCandidateOut[] | "loading" | "error";

export default function InventoryPage() {
  const [items, setItems] = useState<InventoryItemOut[]>([]);
  const [lowStockOnly, setLowStockOnly] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedProductId, setExpandedProductId] = useState<number | null>(null);
  const [vendorOptions, setVendorOptions] = useState<Record<number, VendorOptionsState>>({});
  const [warehousesById, setWarehousesById] = useState<Record<number, string>>({});
  const [sortKey, setSortKey] = useState<SortKey>(null);
  const [sortDir, setSortDir] = useState<SortDir>("asc");

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lowStockOnly]);

  useEffect(() => {
    api.listWarehouses()
      .then((warehouses) => setWarehousesById(Object.fromEntries(warehouses.map((w) => [w.id, w.name]))))
      .catch(() => {});
  }, []);

  function load() {
    setError(null);
    api.listInventory(lowStockOnly).then(setItems).catch((e: Error) => setError(e.message));
  }

  function toggleSort(key: Exclude<SortKey, null>) {
    if (sortKey === key) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir("asc");
    }
  }

  function sortIndicator(key: Exclude<SortKey, null>) {
    if (sortKey !== key) return null;
    return <span style={{ marginLeft: 4 }}>{sortDir === "asc" ? "▲" : "▼"}</span>;
  }

  function sortedItems(): InventoryItemOut[] {
    if (!sortKey) return items;
    const withKeys = items.map((it) => ({
      it,
      product: (it.product?.name || "").toLowerCase(),
      warehouse: (warehousesById[it.warehouse_id] || "").toLowerCase(),
      // Floor at zero for sorting/display: once on-hand hits zero there is
      // nothing sellable, however many units are on paper "reserved" from
      // seed data — a negative number here would just read as a bug.
      available: Math.max(0, it.qty_on_hand - it.qty_reserved),
    }));
    withKeys.sort((a, b) => {
      let cmp: number;
      if (sortKey === "product") cmp = a.product.localeCompare(b.product);
      else if (sortKey === "warehouse") cmp = a.warehouse.localeCompare(b.warehouse);
      else cmp = a.available - b.available;
      return sortDir === "asc" ? cmp : -cmp;
    });
    return withKeys.map((w) => w.it);
  }

  function toggleSuppliers(productId: number) {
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
          <>
            <div style={{ fontSize: 12, color: "var(--text-dim)", margin: "4px 0 10px" }}>
              <strong>On hand</strong> = units physically in the warehouse · <strong>Reserved</strong> = already
              committed to open orders and not sellable/shippable · <strong>Available</strong> = On hand − Reserved,
              the figure compared against Reorder pt. to flag an item as low stock. Inventory only changes through
              the real flow: a low-stock item gets a purchase order, the logistics agent books a shipment with an
              ETA, and advancing the time evolver ("Next month") restocks it automatically once that shipment
              arrives.
            </div>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>SKU</th>
                    <th
                      onClick={() => toggleSort("product")}
                      style={{ cursor: "pointer", userSelect: "none" }}
                      title="Click to sort by product name"
                    >
                      Product{sortIndicator("product")}
                    </th>
                    <th
                      onClick={() => toggleSort("warehouse")}
                      style={{ cursor: "pointer", userSelect: "none" }}
                      title="Click to sort by warehouse name"
                    >
                      Warehouse{sortIndicator("warehouse")}
                    </th>
                    <th title="Units physically in the warehouse right now">On hand</th>
                    <th title="Already committed to open orders and not sellable/shippable">Reserved</th>
                    <th
                      onClick={() => toggleSort("available")}
                      style={{ cursor: "pointer", userSelect: "none" }}
                      title="On hand minus Reserved — what's actually free to sell/ship; compared to Reorder pt. to flag low stock. Click to sort."
                    >
                      Available{sortIndicator("available")}
                    </th>
                    <th>Reorder pt.</th><th>Status</th><th></th>
                  </tr>
                </thead>
                <tbody>
                  {sortedItems().map((it) => {
                    // Never show negative availability — once on-hand is zero
                    // there is nothing left to sell/ship, full stop.
                    const available = Math.max(0, it.qty_on_hand - it.qty_reserved);
                    const outOfStock = it.qty_on_hand <= 0;
                    const low = available <= it.reorder_point;
                    const productId = it.product?.id;
                    const expanded = expandedProductId === productId;
                    const options = productId != null ? vendorOptions[productId] : undefined;
                    return (
                      <Fragment key={it.id}>
                        <tr>
                          <td>{it.product?.sku}</td>
                          <td>{it.product?.name}</td>
                          <td>{warehousesById[it.warehouse_id] || "—"}</td>
                          <td>{it.qty_on_hand}</td>
                          <td>{it.qty_reserved}</td>
                          <td>{available}</td>
                          <td>{it.reorder_point}</td>
                          <td>
                            <span className={`badge ${outOfStock ? "badge-bad" : low ? "badge-warn" : "badge-ok"}`}>
                              {outOfStock ? "out of stock" : low ? "low" : "ok"}
                            </span>
                          </td>
                          <td style={{ display: "flex", gap: 6 }}>
                            {productId != null && (
                              <button className="secondary" onClick={() => toggleSuppliers(productId)}>
                                {expanded ? "Hide suppliers" : "Suppliers"}
                              </button>
                            )}
                          </td>
                        </tr>
                        {expanded && (
                          <tr>
                            <td colSpan={9} style={{ background: "#f5f7fa" }}>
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
          </>
        )}
      </div>
    </div>
  );
}

function SupplierComparison({ options }: { options: VendorOptionsState | undefined }) {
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
