from typing import TypedDict, Optional, Any


class LowStockItem(TypedDict):
    inventory_item_id: int
    product_id: int
    sku: str
    product_name: str
    warehouse_id: int
    qty_available: int
    reorder_point: int
    reorder_qty: int
    preferred_vendor_id: Optional[int]
    unit_cost: float


class ForecastResult(TypedDict):
    product_id: int
    sku: str
    product_name: str
    predicted_qty: float
    confidence: float
    method: str
    ai_adjusted: bool
    baseline_qty: float


class VendorAssignment(TypedDict):
    vendor_id: int
    vendor_name: str
    unit_cost: float
    lead_time_days: int
    reliability_score: float
    rationale: str
    ai_chosen: bool
    candidate_count: int


class POAction(TypedDict):
    vendor_id: int
    vendor_name: str
    lines: list[dict]
    total_amount: float
    expected_date: str
    destination_warehouse_id: Optional[int]
    auto_approved: bool
    purchase_order_id: Optional[int]
    approval_id: Optional[int]


class ShipmentAction(TypedDict):
    purchase_order_id: int
    shipment_id: int
    route_id: int
    scheduled_route_id: int
    rerouted: bool
    reroute_reason: Optional[str]
    carrier: str
    origin: str
    distance_km: float
    cost: float
    avg_transit_days: float
    eta: Optional[str]
    ai_chosen: bool


class ShipmentIssue(TypedDict):
    shipment_id: int
    tracking_number: Optional[str]
    status: str
    eta: Optional[str]
    days_late: int


class GraphState(TypedDict, total=False):
    run_id: int
    goal: str
    trigger: str
    target_product_id: Optional[int]  # scope the run to one low-stock product, if set

    low_stock_items: list[LowStockItem]
    forecasts: list[ForecastResult]
    vendor_assignments: dict[int, VendorAssignment]
    po_actions: list[POAction]
    shipment_actions: list[ShipmentAction]
    shipment_issues: list[ShipmentIssue]

    summary: str
