from datetime import date, datetime
from typing import Optional, Any

from pydantic import BaseModel, ConfigDict


class ORMBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Vendors ----------

class VendorOut(ORMBase):
    id: str
    name: str
    contact_email: Optional[str] = None
    lead_time_days: int
    reliability_score: float


class VendorCreate(BaseModel):
    name: str
    contact_email: Optional[str] = None
    lead_time_days: int = 7
    reliability_score: float = 0.9


# ---------- Products / Inventory ----------

class ProductOut(ORMBase):
    id: str
    sku: str
    name: str
    category: Optional[str] = None
    unit_cost: float
    unit_price: float
    preferred_vendor_id: Optional[str] = None


class InventoryItemOut(ORMBase):
    id: str
    product_id: str
    warehouse_id: str
    qty_on_hand: int
    qty_reserved: int
    reorder_point: int
    reorder_qty: int
    updated_at: datetime
    product: Optional[ProductOut] = None


class InventoryAdjust(BaseModel):
    delta: int
    reason: Optional[str] = None


# ---------- Vendor sourcing options ----------

class VendorProductOut(ORMBase):
    id: str
    vendor_id: str
    product_id: str
    unit_cost: float
    lead_time_days: int
    min_order_qty: int
    vendor: Optional[VendorOut] = None


class VendorProductCreate(BaseModel):
    vendor_id: str
    product_id: str
    unit_cost: float
    lead_time_days: int = 7
    min_order_qty: int = 1


class VendorCandidateOut(BaseModel):
    """A deterministically-scored vendor option for a product — the same
    candidate set the supplier-scoring agent hands the LLM to choose from.
    Exposed read-only so the UI can show the comparison a run made (or
    would make) without having to trigger a run.
    """
    vendor_product_id: str
    vendor_id: str
    vendor_name: str
    unit_cost: float
    lead_time_days: int
    min_order_qty: int
    reliability_score: float
    composite_score: float


# ---------- Demand / Forecasting ----------

class DemandRecordOut(ORMBase):
    id: str
    product_id: str
    record_date: date
    qty_sold: int


class DemandForecastOut(ORMBase):
    id: str
    product_id: str
    forecast_date: date
    horizon_days: int
    predicted_qty: float
    confidence: float
    method: str
    rationale: Optional[str] = None
    agent_run_id: Optional[str] = None
    created_at: datetime
    product: Optional[ProductOut] = None


# ---------- Purchase Orders ----------

class POLineOut(ORMBase):
    id: str
    product_id: str
    qty: int
    unit_cost: float
    product: Optional[ProductOut] = None


class PurchaseOrderOut(ORMBase):
    id: str
    vendor_id: str
    status: str
    total_amount: float
    expected_date: Optional[date] = None
    created_by: str
    agent_run_id: Optional[str] = None
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    vendor: Optional[VendorOut] = None
    lines: list[POLineOut] = []


class POLineCreate(BaseModel):
    product_id: str
    qty: int
    unit_cost: Optional[float] = None


class PurchaseOrderCreate(BaseModel):
    vendor_id: str
    expected_date: Optional[date] = None
    notes: Optional[str] = None
    lines: list[POLineCreate]


class POStatusUpdate(BaseModel):
    status: str


# ---------- Shipping routes ----------

class ShippingRouteOut(ORMBase):
    id: str
    origin: str
    destination: str
    carrier: str
    distance_km: float
    cost: float
    avg_transit_days: float
    reliability_score: float


class ShippingRouteCreate(BaseModel):
    origin: str
    destination: str
    carrier: str
    distance_km: float
    cost: float
    avg_transit_days: float
    reliability_score: float = 0.9


class RouteCandidateOut(BaseModel):
    """A deterministically-scored shipping-route option into a destination
    warehouse — the same candidate set the logistics agent hands the LLM
    to choose from. Exposed read-only for the same reason as
    VendorCandidateOut above.
    """
    route_id: str
    origin: str
    destination: str
    carrier: str
    distance_km: float
    cost: float
    avg_transit_days: float
    reliability_score: float
    composite_score: float


# ---------- Shipments ----------

class ShipmentOut(ORMBase):
    id: str
    purchase_order_id: Optional[str] = None
    shipping_route_id: Optional[str] = None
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


class ShipmentCreate(BaseModel):
    purchase_order_id: Optional[str] = None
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
    id: str
    run_id: str
    agent_name: str
    role: str
    content: str
    extra_data: Optional[Any] = None
    created_at: datetime


class ApprovalRequestOut(ORMBase):
    id: str
    run_id: str
    agent_name: str
    action_type: str
    description: Optional[str] = None
    payload: Optional[Any] = None
    status: str
    decided_by: Optional[str] = None
    decided_at: Optional[datetime] = None
    created_at: datetime


class AgentRunOut(ORMBase):
    id: str
    trigger: str
    goal: Optional[str] = None
    status: str
    current_node: Optional[str] = None
    summary: Optional[str] = None
    started_at: datetime
    finished_at: Optional[datetime] = None
    messages: list[AgentMessageOut] = []
    approvals: list[ApprovalRequestOut] = []


class AgentRunCreate(BaseModel):
    goal: Optional[str] = None
    trigger: str = "manual"


class ApprovalDecision(BaseModel):
    approve: bool  # default decision applied to every draft in the batch
    decisions: Optional[dict[str, bool]] = None  # optional per-vendor_id override
    decided_by: str = "user"
    comment: Optional[str] = None


# ---------- Dashboard ----------

class DashboardKPIs(BaseModel):
    total_skus: int
    low_stock_count: int
    open_purchase_orders: int
    pending_approvals: int
    shipments_in_transit: int
    shipments_delayed: int
    inventory_value: float
