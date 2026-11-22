// Mirrors backend/app/schemas/schemas.py. Field names, optionality, and
// nesting match the Pydantic models exactly so the two stay honest about
// what the API actually returns. Keep this file in sync by hand when the
// backend schemas change — there's no shared codegen step (yet).

// ---------- Vendors ----------

export interface VendorOut {
  id: number;
  name: string;
  contact_email?: string | null;
  lead_time_days: number;
  reliability_score: number;
  origin_country?: string | null;
  origin_region?: string | null;
}

export interface VendorCreate {
  name: string;
  contact_email?: string | null;
  lead_time_days?: number;
  reliability_score?: number;
  origin_country?: string | null;
  origin_region?: string | null;
}

// ---------- Products / Inventory ----------

export interface ProductOut {
  id: number;
  sku: string;
  name: string;
  category?: string | null;
  unit_cost: number;
  unit_price: number;
  preferred_vendor_id?: number | null;
}

export interface InventoryItemOut {
  id: number;
  product_id: number;
  warehouse_id: number;
  qty_on_hand: number;
  qty_reserved: number;
  reorder_point: number;
  reorder_qty: number;
  updated_at: string;
  product?: ProductOut | null;
}

// ---------- Vendor sourcing options ----------

export interface VendorProductOut {
  id: number;
  vendor_id: number;
  product_id: number;
  unit_cost: number;
  lead_time_days: number;
  min_order_qty: number;
  vendor?: VendorOut | null;
}

export interface VendorProductCreate {
  vendor_id: number;
  product_id: number;
  unit_cost: number;
  lead_time_days?: number;
  min_order_qty?: number;
}

export interface VendorCandidateOut {
  vendor_product_id: number;
  vendor_id: number;
  vendor_name: string;
  unit_cost: number;
  lead_time_days: number;
  min_order_qty: number;
  reliability_score: number;
  composite_score: number;
}

// ---------- Demand / Forecasting ----------

export interface DemandRecordOut {
  id: number;
  product_id: number;
  warehouse_id?: number | null;
  record_date: string;
  qty_sold: number;
}

export interface DemandForecastOut {
  id: number;
  product_id: number;
  forecast_date: string;
  horizon_days: number;
  predicted_qty: number;
  confidence: number;
  method: string;
  rationale?: string | null;
  agent_run_id?: number | null;
  created_at: string;
  product?: ProductOut | null;
}

// ---------- Purchase Orders ----------

export interface POLineOut {
  id: number;
  product_id: number;
  qty: number;
  unit_cost: number;
  product?: ProductOut | null;
}

export interface PurchaseOrderOut {
  id: number;
  vendor_id: number;
  status: string;
  total_amount: number;
  order_date?: string | null;
  expected_date?: string | null;
  created_by: string;
  agent_run_id?: number | null;
  notes?: string | null;
  created_at: string;
  updated_at: string;
  vendor?: VendorOut | null;
  lines: POLineOut[];
}

export interface POLineCreate {
  product_id: number;
  qty: number;
  unit_cost?: number | null;
}

export interface PurchaseOrderCreate {
  vendor_id: number;
  expected_date?: string | null;
  notes?: string | null;
  lines: POLineCreate[];
}

// ---------- Shipping routes ----------

export interface RouteLegOut {
  id: number;
  sequence: number;
  leg_type: string;
  location: string;
  country?: string | null;
  description?: string | null;
  duration_days: number;
  latitude?: number | null;
  longitude?: number | null;
  alt_mode?: string | null;
  alt_duration_days?: number | null;
  distance_nm?: number | null;
  waypoints?: Array<Record<string, unknown>> | null;
}

export interface WarehouseOut {
  id: number;
  name: string;
  location?: string | null;
  latitude?: number | null;
  longitude?: number | null;
}

export type DisruptionCategory =
  | "tariff"
  | "trade_war"
  | "factory_strike"
  | "trucker_strike"
  | "currency_fluctuation"
  | "customs_fee"
  | "container_shortage"
  | "canal_restriction"
  | "weather"
  | string;

export type DisruptionStatus = "active" | "monitoring" | "resolved" | string;

export interface DisruptionEventOut {
  id: number;
  category: DisruptionCategory;
  title: string;
  description?: string | null;
  region?: string | null;
  status: DisruptionStatus;
  severity: number;
  cost_impact_pct: number;
  delay_impact_days: number;
  reliability_impact: number;
  source_note?: string | null;
  started_at: string;
  resolved_at?: string | null;
  affected_route_ids: number[];
}

export interface DisruptionEventCreate {
  category: string;
  title: string;
  description?: string | null;
  region?: string | null;
  severity?: number;
  cost_impact_pct?: number;
  delay_impact_days?: number;
  reliability_impact?: number;
  source_note?: string | null;
  route_ids?: number[];
}

export interface ShippingRouteOut {
  id: number;
  origin: string;
  origin_country?: string | null;
  origin_region?: string | null;
  destination: string;
  carrier: string;
  mode: string;
  distance_km: number;
  cost: number;
  avg_transit_days: number;
  reliability_score: number;
  ocean_distance_nm?: number | null;
  ocean_cost?: number | null;
  legs: RouteLegOut[];
}

export interface ShippingRouteCreate {
  origin: string;
  origin_country?: string | null;
  origin_region?: string | null;
  destination: string;
  carrier: string;
  mode?: string;
  distance_km: number;
  cost: number;
  avg_transit_days: number;
  reliability_score?: number;
}

export interface RouteCandidateOut {
  route_id: number;
  origin: string;
  origin_country?: string | null;
  origin_region?: string | null;
  destination: string;
  carrier: string;
  mode: string;
  distance_km: number;
  avg_transit_days: number;
  cost: number;
  reliability_score: number;
  effective_cost: number;
  effective_transit_days: number;
  effective_reliability_score: number;
  active_disruptions: DisruptionEventOut[];
  composite_score: number;
  baseline_composite_score: number;
  ocean_distance_nm?: number | null;
  ocean_cost?: number | null;
}

// ---------- Shipments ----------

export type ShipmentStatus = "pending" | "in_transit" | "delivered" | "delayed" | string;

export interface ShipmentOut {
  id: number;
  purchase_order_id?: number | null;
  shipping_route_id?: number | null;
  scheduled_route_id?: number | null;
  reroute_reason?: string | null;
  carrier?: string | null;
  tracking_number?: string | null;
  origin?: string | null;
  destination?: string | null;
  distance_km?: number | null;
  cost?: number | null;
  status: ShipmentStatus;
  ship_date?: string | null;
  eta?: string | null;
  delivered_date?: string | null;
  shipping_route?: ShippingRouteOut | null;
  scheduled_route?: ShippingRouteOut | null;
  rerouted: boolean;
}

export interface ShipmentCreate {
  purchase_order_id?: number | null;
  carrier: string;
  tracking_number?: string | null;
  origin: string;
  destination: string;
  ship_date?: string | null;
  eta?: string | null;
}

// ---------- Agents ----------

export interface AgentMessageOut {
  id: number;
  run_id: number;
  agent_name: string;
  role: string;
  content: string;
  extra_data?: unknown;
  created_at: string;
}

export type ApprovalStatus = "pending" | "approved" | "rejected" | string;

export interface ApprovalRequestOut {
  id: number;
  run_id: number;
  agent_name: string;
  action_type: string;
  description?: string | null;
  payload?: unknown;
  status: ApprovalStatus;
  decided_by?: string | null;
  decided_at?: string | null;
  created_at: string;
}

export type AgentRunStatus =
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | string;

export interface AgentRunOut {
  id: number;
  trigger: string;
  goal?: string | null;
  status: AgentRunStatus;
  current_node?: string | null;
  summary?: string | null;
  started_at: string;
  finished_at?: string | null;
  sim_date?: string | null;
  target_product_id?: number | null;
  target_product_name?: string | null;
  vendor_name?: string | null;
  messages: AgentMessageOut[];
  approvals: ApprovalRequestOut[];
}

// Payload shape of an ApprovalRequestOut whose action_type is a vendor-PO
// approval batch (procurement_node) — see AgentsPage's approval panel.
export interface POApprovalDraftLine {
  product_id: number;
  sku: string;
  qty: number;
  unit_cost: number;
  baseline_unit_cost: number;
  warehouse_id: number;
}

export interface POApprovalDraft {
  vendor_id: number;
  vendor_name: string;
  total_amount: number;
  baseline_total_amount: number;
  cost_disruptions: string[];
  lines: POApprovalDraftLine[];
}

// ---------- Time evolver / simulation ----------

export interface SimulationStateOut {
  year: number;
  month: number;
  elapsed_months: number;
  time_span_months: number;
  finished: boolean;
}

export interface SalesReductionOut {
  inventory_item_id: number;
  product_id: number;
  sku: string;
  warehouse_id: number;
  qty_before: number;
  qty_after: number;
  reduced_qty: number;
  reduced_pct: number;
}

export interface RestockedItemOut {
  inventory_item_id: number;
  product_id: number;
  sku: string;
  warehouse_id: number;
  qty_before: number;
  qty_after: number;
  restocked_qty: number;
}

export interface ShipmentArrivalOut {
  shipment_id: number;
  purchase_order_id?: number | null;
  destination?: string | null;
  restocked_items: RestockedItemOut[];
}

export interface NextMonthResult extends SimulationStateOut {
  shipments_arrived: ShipmentArrivalOut[];
  sales_reductions: SalesReductionOut[];
  new_disruption: DisruptionEventOut;
  resolved_disruptions: DisruptionEventOut[];
}

// ---------- Dashboard ----------

export interface DashboardKPIs {
  total_skus: number;
  low_stock_count: number;
  open_purchase_orders: number;
  pending_approvals: number;
  shipments_in_transit: number;
  shipments_delayed: number;
  inventory_value: number;
}

export interface CatalogStats {
  vendor_count: number;
  product_count: number;
  warehouse_count: number;
  vendor_sourcing_option_count: number;
  shipping_route_count: number;
}

// ---------- Trends ----------

export interface WarehouseOrderVolumeOut {
  warehouse_id: number;
  warehouse_name: string;
  months: string[];
  inbound_volume: number[];
  outbound_volume: number[];
}

export interface SalesForecastPointOut {
  month: string;
  actual_volume: number;
  forecast_volume: number;
}

export interface SalesForecastOut {
  months: string[];
  points: SalesForecastPointOut[];
}

export interface TopSkuOut {
  product_id: number;
  sku: string;
  product_name: string;
  volume: number;
}

export interface CarrierCostOut {
  carrier: string;
  total_cost: number;
}
