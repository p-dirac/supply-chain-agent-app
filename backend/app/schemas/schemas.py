from datetime import date, datetime
from typing import Optional, Any

from pydantic import BaseModel, ConfigDict


class ORMBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Vendors ----------

class VendorOut(ORMBase):
    id: int
    name: str
    contact_email: Optional[str] = None
    lead_time_days: int
    reliability_score: float
    origin_country: Optional[str] = None
    origin_region: Optional[str] = None


class VendorCreate(BaseModel):
    name: str
    contact_email: Optional[str] = None
    lead_time_days: int = 7
    reliability_score: float = 0.9
    origin_country: Optional[str] = None
    origin_region: Optional[str] = None


# ---------- Products / Inventory ----------

class ProductOut(ORMBase):
    id: int
    sku: str
    name: str
    category: Optional[str] = None
    unit_cost: float
    unit_price: float
    preferred_vendor_id: Optional[int] = None


class InventoryItemOut(ORMBase):
    id: int
    product_id: int
    warehouse_id: int
    qty_on_hand: int
    qty_reserved: int
    reorder_point: int
    reorder_qty: int
    updated_at: datetime
    product: Optional[ProductOut] = None


# ---------- Vendor sourcing options ----------

class VendorProductOut(ORMBase):
    id: int
    vendor_id: int
    product_id: int
    unit_cost: float
    lead_time_days: int
    min_order_qty: int
    vendor: Optional[VendorOut] = None


class VendorProductCreate(BaseModel):
    vendor_id: int
    product_id: int
    unit_cost: float
    lead_time_days: int = 7
    min_order_qty: int = 1


class VendorCandidateOut(BaseModel):
    """A deterministically-scored vendor option for a product — the same
    candidate set the supplier-scoring agent hands the LLM to choose from.
    Exposed read-only so the UI can show the comparison a run made (or
    would make) without having to trigger a run.
    """
    vendor_product_id: int
    vendor_id: int
    vendor_name: str
    unit_cost: float
    lead_time_days: int
    min_order_qty: int
    reliability_score: float
    composite_score: float


# ---------- Demand / Forecasting ----------

class DemandRecordOut(ORMBase):
    id: int
    product_id: int
    warehouse_id: Optional[int] = None
    record_date: date
    qty_sold: int


class DemandForecastOut(ORMBase):
    id: int
    product_id: int
    forecast_date: date
    horizon_days: int
    predicted_qty: float
    confidence: float
    method: str
    rationale: Optional[str] = None
    agent_run_id: Optional[int] = None
    created_at: datetime
    product: Optional[ProductOut] = None


# ---------- Purchase Orders ----------

class POLineOut(ORMBase):
    id: int
    product_id: int
    qty: int
    unit_cost: float
    product: Optional[ProductOut] = None


class PurchaseOrderOut(ORMBase):
    id: int
    vendor_id: int
    status: str
    total_amount: float
    order_date: Optional[date] = None
    expected_date: Optional[date] = None
    created_by: str
    agent_run_id: Optional[int] = None
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    vendor: Optional[VendorOut] = None
    lines: list[POLineOut] = []


class POLineCreate(BaseModel):
    product_id: int
    qty: int
    unit_cost: Optional[float] = None


class PurchaseOrderCreate(BaseModel):
    vendor_id: int
    expected_date: Optional[date] = None
    notes: Optional[str] = None
    lines: list[POLineCreate]


class POStatusUpdate(BaseModel):
    status: str


# ---------- Shipping routes ----------

class RouteLegOut(ORMBase):
    id: int
    sequence: int
    leg_type: str
    location: str
    country: Optional[str] = None
    description: Optional[str] = None
    duration_days: float
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    alt_mode: Optional[str] = None
    alt_duration_days: Optional[float] = None
    distance_nm: Optional[float] = None
    waypoints: Optional[list[dict]] = None


class WarehouseOut(ORMBase):
    id: int
    name: str
    location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None


class DisruptionEventOut(ORMBase):
    id: int
    category: str
    title: str
    description: Optional[str] = None
    region: Optional[str] = None
    status: str
    severity: float
    cost_impact_pct: float
    delay_impact_days: float
    reliability_impact: float
    source_note: Optional[str] = None
    started_at: datetime
    resolved_at: Optional[datetime] = None
    affected_route_ids: list[int] = []


class DisruptionEventCreate(BaseModel):
    category: str
    title: str
    description: Optional[str] = None
    region: Optional[str] = None
    severity: float = 0.5
    cost_impact_pct: float = 0.0
    delay_impact_days: float = 0.0
    reliability_impact: float = 0.0
    source_note: Optional[str] = None
    route_ids: list[int] = []  # routes this event affects


class DisruptionStatusUpdate(BaseModel):
    status: str  # active | monitoring | resolved


class ShippingRouteOut(ORMBase):
    id: int
    origin: str
    origin_country: Optional[str] = None
    origin_region: Optional[str] = None
    destination: str
    carrier: str
    mode: str
    distance_km: float
    cost: float
    avg_transit_days: float
    reliability_score: float
    ocean_distance_nm: Optional[float] = None
    ocean_cost: Optional[float] = None
    legs: list[RouteLegOut] = []


class ShippingRouteCreate(BaseModel):
    origin: str
    origin_country: Optional[str] = None
    origin_region: Optional[str] = None
    destination: str
    carrier: str
    mode: str = "truck"
    distance_km: float
    cost: float
    avg_transit_days: float
    reliability_score: float = 0.9


class RouteCandidateOut(BaseModel):
    """A deterministically-scored shipping-route option into a destination
    warehouse — the same candidate set the logistics agent hands the LLM
    to choose from. Exposed read-only for the same reason as
    VendorCandidateOut above.

    `cost`/`avg_transit_days`/`reliability_score` stay as the lane's
    baseline (unaffected) numbers; `effective_*` are those same figures
    after applying every currently-active disruption linked to this route,
    which is what the composite score is actually computed from.
    """
    route_id: int
    origin: str
    origin_country: Optional[str] = None
    origin_region: Optional[str] = None
    destination: str
    carrier: str
    mode: str
    distance_km: float
    cost: float
    avg_transit_days: float
    reliability_score: float
    effective_cost: float
    effective_transit_days: float
    effective_reliability_score: float
    active_disruptions: list[DisruptionEventOut] = []
    composite_score: float
    baseline_composite_score: float
    ocean_distance_nm: Optional[float] = None
    ocean_cost: Optional[float] = None


# ---------- Shipments ----------

class ShipmentOut(ORMBase):
    id: int
    purchase_order_id: Optional[int] = None
    shipping_route_id: Optional[int] = None
    scheduled_route_id: Optional[int] = None
    reroute_reason: Optional[str] = None
    carrier: Optional[str] = None
    tracking_number: Optional[str] = None
    origin: Optional[str] = None
    destination: Optional[str] = None
    distance_km: Optional[float] = None
    cost: Optional[float] = None
    status: str
    ship_date: Optional[date] = None
    eta: Optional[date] = None
    delivered_date: Optional[date] = None
    shipping_route: Optional[ShippingRouteOut] = None
    scheduled_route: Optional[ShippingRouteOut] = None
    rerouted: bool = False


class ShipmentCreate(BaseModel):
    purchase_order_id: Optional[int] = None
    carrier: str
    tracking_number: Optional[str] = None
    origin: str
    destination: str
    ship_date: Optional[date] = None
    eta: Optional[date] = None


class ShipmentStatusUpdate(BaseModel):
    status: str
    delivered_date: Optional[date] = None


# ---------- Agents ----------

class AgentMessageOut(ORMBase):
    id: int
    run_id: int
    agent_name: str
    role: str
    content: str
    extra_data: Optional[Any] = None
    created_at: datetime


class ApprovalRequestOut(ORMBase):
    id: int
    run_id: int
    agent_name: str
    action_type: str
    description: Optional[str] = None
    payload: Optional[Any] = None
    status: str
    decided_by: Optional[str] = None
    decided_at: Optional[datetime] = None
    created_at: datetime


class AgentRunOut(ORMBase):
    id: int
    trigger: str
    goal: Optional[str] = None
    status: str
    current_node: Optional[str] = None
    summary: Optional[str] = None
    started_at: datetime
    finished_at: Optional[datetime] = None
    sim_date: Optional[date] = None
    target_product_id: Optional[int] = None
    target_product_name: Optional[str] = None
    vendor_name: Optional[str] = None
    messages: list[AgentMessageOut] = []
    approvals: list[ApprovalRequestOut] = []


class AgentRunCreate(BaseModel):
    goal: Optional[str] = None
    trigger: str = "manual"
    product_id: Optional[int] = None  # scope this run to one low-stock product


class ApprovalDecision(BaseModel):
    approve: bool  # default decision applied to every draft in the batch
    decisions: Optional[dict[int, bool]] = None  # optional per-vendor_id override
    decided_by: str = "user"
    comment: Optional[str] = None


# ---------- Time evolver / simulation ----------

class SimulationStateOut(BaseModel):
    year: int
    month: int
    elapsed_months: int
    time_span_months: int
    finished: bool


class SimulationStartIn(BaseModel):
    time_span_years: int = 1


class SalesReductionOut(BaseModel):
    inventory_item_id: int
    product_id: int
    sku: str
    warehouse_id: int
    qty_before: int
    qty_after: int
    reduced_qty: int
    reduced_pct: float


class RestockedItemOut(BaseModel):
    inventory_item_id: int
    product_id: int
    sku: str
    warehouse_id: int
    qty_before: int
    qty_after: int
    restocked_qty: int


class ShipmentArrivalOut(BaseModel):
    shipment_id: int
    purchase_order_id: Optional[int] = None
    destination: Optional[str] = None
    restocked_items: list[RestockedItemOut] = []


class NextMonthResult(SimulationStateOut):
    shipments_arrived: list[ShipmentArrivalOut] = []
    sales_reductions: list[SalesReductionOut] = []
    new_disruption: DisruptionEventOut
    resolved_disruptions: list[DisruptionEventOut] = []


# ---------- Dashboard ----------

class DashboardKPIs(BaseModel):
    total_skus: int
    low_stock_count: int
    open_purchase_orders: int
    pending_approvals: int
    shipments_in_transit: int
    shipments_delayed: int
    inventory_value: float


class CatalogStats(BaseModel):
    """Counts of the master/reference data set up when the database was
    seeded (vendors, products, warehouses, ...) — looked up live from the
    DB on every request rather than hardcoded, so it always reflects
    whatever is actually in the database, even after a reseed.
    """
    vendor_count: int
    product_count: int
    warehouse_count: int
    vendor_sourcing_option_count: int
    shipping_route_count: int


# ---------- Trends ----------

class WarehouseOrderVolumeOut(BaseModel):
    warehouse_id: int
    warehouse_name: str
    months: list[str]
    inbound_volume: list[int]
    outbound_volume: list[int]


class SalesForecastPointOut(BaseModel):
    month: str
    actual_volume: int
    forecast_volume: float


class SalesForecastOut(BaseModel):
    months: list[str]
    points: list[SalesForecastPointOut]


class TopSkuOut(BaseModel):
    product_id: int
    sku: str
    product_name: str
    volume: int


class CarrierCostOut(BaseModel):
    carrier: str
    total_cost: float
