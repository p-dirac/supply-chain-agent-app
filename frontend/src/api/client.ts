import type {
  AgentRunOut,
  ApprovalRequestOut,
  CarrierCostOut,
  CatalogStats,
  DashboardKPIs,
  DemandForecastOut,
  DemandRecordOut,
  DisruptionEventCreate,
  DisruptionEventOut,
  InventoryItemOut,
  NextMonthResult,
  ProductOut,
  PurchaseOrderCreate,
  PurchaseOrderOut,
  RouteCandidateOut,
  SalesForecastOut,
  ShipmentCreate,
  ShipmentOut,
  ShippingRouteCreate,
  ShippingRouteOut,
  SimulationStateOut,
  TopSkuOut,
  VendorCandidateOut,
  VendorCreate,
  VendorOut,
  VendorProductCreate,
  VendorProductOut,
  WarehouseOrderVolumeOut,
  WarehouseOut,
} from "../types/api";

const BASE: string = import.meta.env.VITE_API_BASE_URL || "";

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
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
  if (res.status === 204) return null as T;
  return res.json() as Promise<T>;
}

export const api = {
  // Dashboard
  getKpis: () => request<DashboardKPIs>("/dashboard/kpis"),
  getCatalogStats: () => request<CatalogStats>("/dashboard/catalog-stats"),

  // Trends
  getOrderVolume: (months: number) =>
    request<WarehouseOrderVolumeOut[]>(`/trends/order-volume?months=${months}`),
  getSalesForecast: (months: number) =>
    request<SalesForecastOut>(`/trends/sales-forecast?months=${months}`),
  getTopSkus: (months: number) => request<TopSkuOut[]>(`/trends/top-skus?months=${months}`),
  getTransportationCost: (months: number) =>
    request<CarrierCostOut[]>(`/trends/transportation-cost?months=${months}`),

  // Inventory
  listInventory: (lowStockOnly = false) =>
    request<InventoryItemOut[]>(`/inventory/items${lowStockOnly ? "?low_stock_only=true" : ""}`),
  listWarehouses: () => request<WarehouseOut[]>("/inventory/warehouses"),
  listProducts: () => request<ProductOut[]>("/inventory/products"),
  listVendors: () => request<VendorOut[]>("/inventory/vendors"),
  createVendor: (vendor: VendorCreate) =>
    request<VendorOut>("/inventory/vendors", { method: "POST", body: JSON.stringify(vendor) }),

  // Vendor sourcing options (supplier comparison)
  listVendorProducts: (productId?: number | null) =>
    request<VendorProductOut[]>(
      `/inventory/vendor-products${productId ? `?product_id=${productId}` : ""}`
    ),
  createVendorProduct: (vendorProduct: VendorProductCreate) =>
    request<VendorProductOut>("/inventory/vendor-products", {
      method: "POST",
      body: JSON.stringify(vendorProduct),
    }),
  scoredVendorOptions: (productId: number) =>
    request<VendorCandidateOut[]>(`/inventory/products/${productId}/vendor-options`),

  // Forecasting
  listForecasts: (productId?: number | null) =>
    request<DemandForecastOut[]>(
      `/forecasting/forecasts${productId ? `?product_id=${productId}` : ""}`
    ),
  demandHistory: (productId: number, days = 90) =>
    request<DemandRecordOut[]>(`/forecasting/demand-history?product_id=${productId}&days=${days}`),

  // Procurement
  listPurchaseOrders: (status?: string | null) =>
    request<PurchaseOrderOut[]>(`/procurement/purchase-orders${status ? `?status=${status}` : ""}`),
  createPurchaseOrder: (po: PurchaseOrderCreate) =>
    request<PurchaseOrderOut>("/procurement/purchase-orders", {
      method: "POST",
      body: JSON.stringify(po),
    }),
  updatePOStatus: (poId: number, status: string) =>
    request<PurchaseOrderOut>(`/procurement/purchase-orders/${poId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),

  // Shipments
  listShipments: (status?: string | null) =>
    request<ShipmentOut[]>(`/shipments${status ? `?status=${status}` : ""}`),
  createShipment: (shipment: ShipmentCreate) =>
    request<ShipmentOut>("/shipments", { method: "POST", body: JSON.stringify(shipment) }),
  updateShipmentStatus: (id: number, status: string, deliveredDate?: string | null) =>
    request<ShipmentOut>(`/shipments/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status, delivered_date: deliveredDate }),
    }),

  // Shipping routes (end-to-end candidate lanes + logistics scoring)
  listRoutes: (destination?: string | null, originRegion?: string | null) => {
    const params = new URLSearchParams();
    if (destination) params.set("destination", destination);
    if (originRegion) params.set("origin_region", originRegion);
    const qs = params.toString();
    return request<ShippingRouteOut[]>(`/shipments/routes${qs ? `?${qs}` : ""}`);
  },
  getRoute: (routeId: number) => request<ShippingRouteOut>(`/shipments/routes/${routeId}`),
  createRoute: (route: ShippingRouteCreate) =>
    request<ShippingRouteOut>("/shipments/routes", { method: "POST", body: JSON.stringify(route) }),
  scoredRoutes: (destination: string) =>
    request<RouteCandidateOut[]>(`/shipments/routes/scored?destination=${encodeURIComponent(destination)}`),

  // Disruptions (tariffs, strikes, canal issues, weather, trade wars, ...)
  listDisruptions: (activeOnly = false, category: string | null = null) => {
    const params = new URLSearchParams();
    if (activeOnly) params.set("active_only", "true");
    if (category) params.set("category", category);
    const qs = params.toString();
    return request<DisruptionEventOut[]>(`/disruptions${qs ? `?${qs}` : ""}`);
  },
  getDisruption: (id: number) => request<DisruptionEventOut>(`/disruptions/${id}`),
  createDisruption: (disruption: DisruptionEventCreate) =>
    request<DisruptionEventOut>("/disruptions", { method: "POST", body: JSON.stringify(disruption) }),
  setDisruptionStatus: (id: number, status: string) =>
    request<DisruptionEventOut>(`/disruptions/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),

  // Simulation / time evolver
  getSimState: () => request<SimulationStateOut>("/simulation/state"),
  startSimulation: (timeSpanYears: number) =>
    request<SimulationStateOut>("/simulation/start", {
      method: "POST",
      body: JSON.stringify({ time_span_years: timeSpanYears }),
    }),
  nextMonth: () => request<NextMonthResult>("/simulation/next-month", { method: "POST" }),

  // Agents
  listRuns: () => request<AgentRunOut[]>("/agents/runs"),
  getRun: (runId: number) => request<AgentRunOut>(`/agents/runs/${runId}`),
  triggerRun: (goal?: string | null, trigger = "manual", productId: number | null = null) =>
    request<AgentRunOut>("/agents/runs", {
      method: "POST",
      body: JSON.stringify({ goal, trigger, product_id: productId }),
    }),
  listPendingApprovals: () => request<ApprovalRequestOut[]>("/agents/approvals/pending"),
  decideApproval: (
    approvalId: number,
    approve: boolean,
    decidedBy = "user",
    decisions: Record<number, boolean> | null = null,
    comment: string | null = null
  ) =>
    request<ApprovalRequestOut>(`/agents/approvals/${approvalId}/decision`, {
      method: "POST",
      body: JSON.stringify({ approve, decided_by: decidedBy, decisions, comment }),
    }),
};
