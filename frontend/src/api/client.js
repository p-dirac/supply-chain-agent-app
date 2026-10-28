const BASE = import.meta.env.VITE_API_BASE_URL || "";

async function request(path, options = {}) {
  const res = await fetch(`${BASE}/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch {
      /* ignore */
    }
    throw new Error(`${res.status} ${detail}`);
  }
  if (res.status === 204) return null;
  return res.json();
}

export const api = {
  // Dashboard
  getKpis: () => request("/dashboard/kpis"),

  // Inventory
  listInventory: (lowStockOnly = false) =>
    request(`/inventory/items${lowStockOnly ? "?low_stock_only=true" : ""}`),
  adjustInventory: (itemId, delta, reason) =>
    request(`/inventory/items/${itemId}/adjust`, {
      method: "POST",
      body: JSON.stringify({ delta, reason }),
    }),
  listProducts: () => request("/inventory/products"),
  listVendors: () => request("/inventory/vendors"),
  createVendor: (vendor) =>
    request("/inventory/vendors", { method: "POST", body: JSON.stringify(vendor) }),

  // Vendor sourcing options (supplier comparison)
  listVendorProducts: (productId) =>
    request(`/inventory/vendor-products${productId ? `?product_id=${productId}` : ""}`),
  createVendorProduct: (vendorProduct) =>
    request("/inventory/vendor-products", { method: "POST", body: JSON.stringify(vendorProduct) }),
  scoredVendorOptions: (productId) =>
    request(`/inventory/products/${productId}/vendor-options`),

  // Forecasting
  listForecasts: (productId) =>
    request(`/forecasting/forecasts${productId ? `?product_id=${productId}` : ""}`),
  demandHistory: (productId, days = 90) =>
    request(`/forecasting/demand-history?product_id=${productId}&days=${days}`),

  // Procurement
  listPurchaseOrders: (status) =>
    request(`/procurement/purchase-orders${status ? `?status=${status}` : ""}`),
  createPurchaseOrder: (po) =>
    request("/procurement/purchase-orders", { method: "POST", body: JSON.stringify(po) }),
  updatePOStatus: (poId, status) =>
    request(`/procurement/purchase-orders/${poId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),

  // Shipments
  listShipments: (status) => request(`/shipments${status ? `?status=${status}` : ""}`),
  createShipment: (shipment) =>
    request("/shipments", { method: "POST", body: JSON.stringify(shipment) }),
  updateShipmentStatus: (id, status, deliveredDate) =>
    request(`/shipments/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status, delivered_date: deliveredDate }),
    }),

  // Shipping routes (candidate lanes + logistics scoring)
  listRoutes: (destination) =>
    request(`/shipments/routes${destination ? `?destination=${encodeURIComponent(destination)}` : ""}`),
  createRoute: (route) =>
    request("/shipments/routes", { method: "POST", body: JSON.stringify(route) }),
  scoredRoutes: (destination) =>
    request(`/shipments/routes/scored?destination=${encodeURIComponent(destination)}`),

  // Agents
  listRuns: () => request("/agents/runs"),
  getRun: (runId) => request(`/agents/runs/${runId}`),
  triggerRun: (goal, trigger = "manual") =>
    request("/agents/runs", { method: "POST", body: JSON.stringify({ goal, trigger }) }),
  listPendingApprovals: () => request("/agents/approvals/pending"),
  decideApproval: (approvalId, approve, decidedBy = "user", decisions = null, comment = null) =>
    request(`/agents/approvals/${approvalId}/decision`, {
      method: "POST",
      body: JSON.stringify({ approve, decided_by: decidedBy, decisions, comment }),
    }),
};
