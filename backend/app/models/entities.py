import enum
import uuid
from datetime import datetime, date

from sqlalchemy import (
    Column, String, Integer, Float, DateTime, Date, ForeignKey, Text, Boolean, Enum, JSON
)
from sqlalchemy.orm import relationship

from app.core.db import Base


def gen_id() -> str:
    return uuid.uuid4().hex[:12]


class POStatus(str, enum.Enum):
    draft = "draft"
    pending_approval = "pending_approval"
    approved = "approved"
    rejected = "rejected"
    sent = "sent"
    received = "received"
    cancelled = "cancelled"


class ShipmentStatus(str, enum.Enum):
    pending = "pending"
    in_transit = "in_transit"
    delayed = "delayed"
    delivered = "delivered"
    exception = "exception"


class AgentRunStatus(str, enum.Enum):
    running = "running"
    waiting_approval = "waiting_approval"
    completed = "completed"
    failed = "failed"


class ApprovalStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class Vendor(Base):
    __tablename__ = "vendors"

    id = Column(String(12), primary_key=True, default=gen_id)
    name = Column(String(200), nullable=False)
    contact_email = Column(String(200))
    lead_time_days = Column(Integer, default=7)
    reliability_score = Column(Float, default=0.9)  # 0-1, on-time delivery rate
    created_at = Column(DateTime, default=datetime.utcnow)

    products = relationship("Product", back_populates="preferred_vendor")
    purchase_orders = relationship("PurchaseOrder", back_populates="vendor")
    vendor_products = relationship("VendorProduct", back_populates="vendor", cascade="all, delete-orphan")


class Product(Base):
    __tablename__ = "products"

    id = Column(String(12), primary_key=True, default=gen_id)
    sku = Column(String(50), unique=True, nullable=False)
    name = Column(String(200), nullable=False)
    category = Column(String(100))
    unit_cost = Column(Float, default=0.0)
    unit_price = Column(Float, default=0.0)
    preferred_vendor_id = Column(String(12), ForeignKey("vendors.id"))

    preferred_vendor = relationship("Vendor", back_populates="products")
    inventory_items = relationship("InventoryItem", back_populates="product")
    demand_records = relationship("DemandRecord", back_populates="product")
    forecasts = relationship("DemandForecast", back_populates="product")
    vendor_products = relationship("VendorProduct", back_populates="product", cascade="all, delete-orphan")


class VendorProduct(Base):
    """A vendor's offer to supply a given product: its own cost, lead time
    and minimum order quantity. A product can have several of these, which
    is what gives the supplier-scoring agent real cost/lead-time/reliability
    trade-offs to weigh instead of a single fixed preferred vendor.
    """
    __tablename__ = "vendor_products"

    id = Column(String(12), primary_key=True, default=gen_id)
    vendor_id = Column(String(12), ForeignKey("vendors.id"), nullable=False)
    product_id = Column(String(12), ForeignKey("products.id"), nullable=False)
    unit_cost = Column(Float, nullable=False)
    lead_time_days = Column(Integer, default=7)
    min_order_qty = Column(Integer, default=1)

    vendor = relationship("Vendor", back_populates="vendor_products")
    product = relationship("Product", back_populates="vendor_products")


class Warehouse(Base):
    __tablename__ = "warehouses"

    id = Column(String(12), primary_key=True, default=gen_id)
    name = Column(String(200), nullable=False)
    location = Column(String(200))

    inventory_items = relationship("InventoryItem", back_populates="warehouse")


class InventoryItem(Base):
    __tablename__ = "inventory_items"

    id = Column(String(12), primary_key=True, default=gen_id)
    product_id = Column(String(12), ForeignKey("products.id"), nullable=False)
    warehouse_id = Column(String(12), ForeignKey("warehouses.id"), nullable=False)
    qty_on_hand = Column(Integer, default=0)
    qty_reserved = Column(Integer, default=0)
    reorder_point = Column(Integer, default=20)
    reorder_qty = Column(Integer, default=100)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    product = relationship("Product", back_populates="inventory_items")
    warehouse = relationship("Warehouse", back_populates="inventory_items")

    @property
    def qty_available(self) -> int:
        return (self.qty_on_hand or 0) - (self.qty_reserved or 0)


class DemandRecord(Base):
    """Historical actual demand/sales, used as training signal for forecasting."""
    __tablename__ = "demand_records"

    id = Column(String(12), primary_key=True, default=gen_id)
    product_id = Column(String(12), ForeignKey("products.id"), nullable=False)
    record_date = Column(Date, nullable=False)
    qty_sold = Column(Integer, default=0)

    product = relationship("Product", back_populates="demand_records")


class DemandForecast(Base):
    """Agent-generated forecast for a product over a future window."""
    __tablename__ = "demand_forecasts"

    id = Column(String(12), primary_key=True, default=gen_id)
    product_id = Column(String(12), ForeignKey("products.id"), nullable=False)
    forecast_date = Column(Date, nullable=False)
    horizon_days = Column(Integer, default=30)
    predicted_qty = Column(Float, default=0.0)
    confidence = Column(Float, default=0.7)
    method = Column(String(100), default="moving_average")
    rationale = Column(Text)
    agent_run_id = Column(String(12), ForeignKey("agent_runs.id"))
    created_at = Column(DateTime, default=datetime.utcnow)

    product = relationship("Product", back_populates="forecasts")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id = Column(String(12), primary_key=True, default=gen_id)
    vendor_id = Column(String(12), ForeignKey("vendors.id"), nullable=False)
    status = Column(Enum(POStatus), default=POStatus.draft)
    total_amount = Column(Float, default=0.0)
    expected_date = Column(Date)
    created_by = Column(String(50), default="procurement_agent")
    agent_run_id = Column(String(12), ForeignKey("agent_runs.id"))
    notes = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    vendor = relationship("Vendor", back_populates="purchase_orders")
    lines = relationship("PurchaseOrderLine", back_populates="purchase_order", cascade="all, delete-orphan")
    shipments = relationship("Shipment", back_populates="purchase_order")


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"

    id = Column(String(12), primary_key=True, default=gen_id)
    purchase_order_id = Column(String(12), ForeignKey("purchase_orders.id"), nullable=False)
    product_id = Column(String(12), ForeignKey("products.id"), nullable=False)
    qty = Column(Integer, nullable=False)
    unit_cost = Column(Float, nullable=False)

    purchase_order = relationship("PurchaseOrder", back_populates="lines")
    product = relationship("Product")


class ShippingRoute(Base):
    """A candidate shipping lane into a destination warehouse: one carrier's
    cost/speed/reliability trade-off on that lane. The logistics agent scores
    these and picks one whenever a purchase order is ready to ship.
    """
    __tablename__ = "shipping_routes"

    id = Column(String(12), primary_key=True, default=gen_id)
    origin = Column(String(200), nullable=False)
    destination = Column(String(200), nullable=False)
    carrier = Column(String(100), nullable=False)
    distance_km = Column(Float, nullable=False)
    cost = Column(Float, nullable=False)
    avg_transit_days = Column(Float, nullable=False)
    reliability_score = Column(Float, default=0.9)  # 0-1, on-time rate for this lane/carrier

    shipments = relationship("Shipment", back_populates="shipping_route")


class Shipment(Base):
    __tablename__ = "shipments"

    id = Column(String(12), primary_key=True, default=gen_id)
    purchase_order_id = Column(String(12), ForeignKey("purchase_orders.id"))
    shipping_route_id = Column(String(12), ForeignKey("shipping_routes.id"))
    carrier = Column(String(100))
    tracking_number = Column(String(100))
    origin = Column(String(200))
    destination = Column(String(200))
    distance_km = Column(Float)
    cost = Column(Float)
    status = Column(Enum(ShipmentStatus), default=ShipmentStatus.pending)
    ship_date = Column(Date)
    eta = Column(Date)
    delivered_date = Column(Date)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    purchase_order = relationship("PurchaseOrder", back_populates="shipments")
    shipping_route = relationship("ShippingRoute", back_populates="shipments")


class AgentRun(Base):
    """One execution of the multi-agent LangGraph pipeline."""
    __tablename__ = "agent_runs"

    id = Column(String(12), primary_key=True, default=gen_id)
    trigger = Column(String(100), default="manual")  # manual | scheduled | event:<name>
    goal = Column(Text)
    status = Column(Enum(AgentRunStatus), default=AgentRunStatus.running)
    current_node = Column(String(100))
    summary = Column(Text)
    started_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime)

    messages = relationship("AgentMessage", back_populates="run", cascade="all, delete-orphan")
    approvals = relationship("ApprovalRequest", back_populates="run", cascade="all, delete-orphan")


class AgentMessage(Base):
    """A single step/utterance emitted by an agent node during a run, for the UI timeline."""
    __tablename__ = "agent_messages"

    id = Column(String(12), primary_key=True, default=gen_id)
    run_id = Column(String(12), ForeignKey("agent_runs.id"), nullable=False)
    agent_name = Column(String(100), nullable=False)  # supervisor | forecasting | procurement | logistics
    role = Column(String(50), default="agent")  # agent | tool | system
    content = Column(Text, nullable=False)
    extra_data = Column(JSON)
    created_at = Column(DateTime, default=datetime.utcnow)

    run = relationship("AgentRun", back_populates="messages")


class ApprovalRequest(Base):
    """Human-in-the-loop checkpoint raised by an agent (e.g. before placing a PO)."""
    __tablename__ = "approval_requests"

    id = Column(String(12), primary_key=True, default=gen_id)
    run_id = Column(String(12), ForeignKey("agent_runs.id"), nullable=False)
    agent_name = Column(String(100), nullable=False)
    action_type = Column(String(100), nullable=False)  # create_purchase_order | expedite_shipment | ...
    description = Column(Text)
    payload = Column(JSON)
    status = Column(Enum(ApprovalStatus), default=ApprovalStatus.pending)
    decided_by = Column(String(100))
    decided_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)

    run = relationship("AgentRun", back_populates="approvals")
