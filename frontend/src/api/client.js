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
  getCatalogStats: () => request("/dashboard/catalog-stats"),

  // Trends
  getOrderVolume: (months) => request(`/trends/order-volume?months=${months}`),
  getSalesForecast: (months) => request(`/trends/sales-forecast?months=${months}`),
  getTopSkus: (months) => request(`/trends/top-skus?months=${months}`),
  getTransportationCost: (months) => request(`/trends/transportation-cost?months=${months}`),

  // Inventory
  listInventory: (lowStockOnly = false) =>
    request(`/inventory/items${lowStockOnly ? "?low_stock_only=true" : ""}`),
  listWarehouses: () => request("/inventory/warehouses"),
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

  // Shipping routes (end-to-end candidate lanes + logistics scoring)
  listRoutes: (destination, originRegion) => {
    const params = new URLSearchParams();
    if (destination) params.set("destination", destination);
    if (originRegion) params.set("origin_region", originRegion);
    const qs = params.toString();
    return request(`/shipments/routes${qs ? `?${qs}` : ""}`);
  },
  getRoute: (routeId) => request(`/shipments/routes/${routeId}`),
  createRoute: (route) =>
    request("/shipments/routes", { method: "POST", body: JSON.stringify(route) }),
  scoredRoutes: (destination) =>
    request(`/shipments/routes/scored?destination=${encodeURIComponent(destination)}`),

  // Disruptions (tariffs, strikes, canal issues, weather, trade wars, ...)
  listDisruptions: (activeOnly = false, category = null) => {
    const params = new URLSearchParams();
    if (activeOnly) params.set("active_only", "true");
    if (category) params.set("category", category);
    const qs = params.toString();
    return request(`/disruptions${qs ? `?${qs}` : ""}`);
  },
  getDisruption: (id) => request(`/disruptions/${id}`),
  createDisruption: (disruption) =>
    request("/disruptions", { method: "POST", body: JSON.stringify(disruption) }),
  setDisruptionStatus: (id, status) =>
    request(`/disruptions/${id}/status`, { method: "PATCH", body: JSON.stringify({ status }) }),

  // Simulation / time evolver
  getSimState: () => request("/simulation/state"),
  startSimulation: (timeSpanYears) =>
    request("/simulation/start", {
      method: "POST",
      body: JSON.stringify({ time_span_years: timeSpanYears }),
    }),
  nextMonth: () => request("/simulation/next-month", { method: "POST" }),

  // Agents
  listRuns: () => request("/agents/runs"),
  getRun: (runId) => request(`/agents/runs/${runId}`),
  triggerRun: (goal, trigger = "manual", productId = null) =>
    request("/agents/runs", {
      method: "POST",
      body: JSON.stringify({ goal, trigger, product_id: productId }),
    }),
  listPendingApprovals: () => request("/agents/approvals/pending"),
  decideApproval: (approvalId, approve, decidedBy = "user", decisions = null, comment = null) =>
    request(`/agents/approvals/${approvalId}/decision`, {
      method: "POST",
      body: JSON.stringify({ approve, decided_by: decidedBy, decisions, comment }),
    }),
};
