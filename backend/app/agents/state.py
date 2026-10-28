from typing import TypedDict, Optional, Any


class LowStockItem(TypedDict):
    inventory_item_id: str
    product_id: str
    sku: str
    product_name: str
    warehouse_id: str
    qty_available: int
    reorder_point: int
    reorder_qty: int
    preferred_vendor_id: Optional[str]
    unit_cost: float


class ForecastResult(TypedDict):
    product_id: str
    sku: str
    predicted_qty: float
    confidence: float
    method: str
    ai_adjusted: bool
    baseline_qty: float


class VendorAssignment(TypedDict):
    vendor_id: str
    vendor_name: str
    unit_cost: float
    lead_time_days: int
    reliability_score: float
    rationale: str
    ai_chosen: bool
    candidate_count: int


class POAction(TypedDict):
    vendor_id: str
    vendor_name: str
    lines: list[dict]
    total_amount: float
    expected_date: str
    destination_warehouse_id: Optional[str]
    auto_approved: bool
    purchase_order_id: Optional[str]
    approval_id: Optional[str]


class ShipmentAction(TypedDict):
    purchase_order_id: str
    shipment_id: str
    route_id: str
    carrier: str
    cost: float
    avg_transit_days: float
    ai_chosen: bool


class ShipmentIssue(TypedDict):
    shipment_id: str
    tracking_number: Optional[str]
    status: str
    eta: Optional[str]
    days_late: int


class GraphState(TypedDict, total=False):
    run_id: str
    goal: str
    trigger: str

    low_stock_items: list[LowStockItem]
    forecasts: list[ForecastResult]
    vendor_assignments: dict[str, VendorAssignment]
    po_actions: list[POAction]
    shipment_actions: list[ShipmentAction]
    shipment_issues: list[ShipmentIssue]

    summary: str
