import enum
from datetime import datetime, date

from sqlalchemy import (
    Column, String, Integer, Float, DateTime, Date, ForeignKey, Text, Boolean, Enum, JSON, Identity
)
from sqlalchemy.orm import relationship

from app.core.db import Base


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
    running_approval = "running_approval"
    completed = "completed"
    failed = "failed"


class ApprovalStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class RouteLegType(str, enum.Enum):
    """One hop of an end-to-end shipping route. Not every route uses every
    type — a domestic truck lane is a single `trucking` leg; an
    international ocean lane strings several of these together so the UI
    can show the actual journey (factory → port → ocean → canal → port →
    customs → last-mile) instead of a single origin/destination pair.
    """
    factory_pickup = "factory_pickup"
    trucking = "trucking"
    rail = "rail"
    port = "port"
    ocean = "ocean"
    canal = "canal"
    air = "air"
    customs = "customs"
    last_mile = "last_mile"


class DisruptionCategory(str, enum.Enum):
    """The kinds of real-world events that can knock a shipping lane's
    cost/speed/reliability off its baseline. Kept as a flat, specific list
    (rather than a generic "delay"/"surcharge" pair) so the UI and the
    logistics agent's prompt can both name the actual cause.
    """
    tariff = "tariff"
    trade_war = "trade_war"
    war_conflict = "war_conflict"
    port_strike = "port_strike"
    factory_strike = "factory_strike"
    trucker_strike = "trucker_strike"
    container_shortage = "container_shortage"
    suez_canal = "suez_canal"
    panama_canal = "panama_canal"
    severe_weather = "severe_weather"
    currency_fluctuation = "currency_fluctuation"
    port_congestion = "port_congestion"
    oil_price_spike = "oil_price_spike"
    customs_fee = "customs_fee"
    other = "other"


class DisruptionStatus(str, enum.Enum):
    active = "active"
    monitoring = "monitoring"  # easing but not fully resolved
    resolved = "resolved"


class Vendor(Base):
    __tablename__ = "vendors"

    id = Column(Integer, Identity(always=False), primary_key=True)
    name = Column(String(200), nullable=False)
    contact_email = Column(String(200))
    lead_time_days = Column(Integer, default=7)
    reliability_score = Column(Float, default=0.9)  # 0-1, on-time delivery rate
    created_at = Column(DateTime, default=datetime.utcnow)

    # Null = domestic (US). Set for an overseas vendor so the logistics
    # agent ships its POs on international lanes out of this region/country
    # (see `route_candidates_for_destination`'s `origin_region` filter)
    # instead of a US domestic truck route.
    origin_country = Column(String(100))
    origin_region = Column(String(50))

    products = relationship("Product", back_populates="preferred_vendor")
    purchase_orders = relationship("PurchaseOrder", back_populates="vendor")
    vendor_products = relationship("VendorProduct", back_populates="vendor", cascade="all, delete-orphan")


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, Identity(always=False), primary_key=True)
    sku = Column(String(50), unique=True, nullable=False)
    name = Column(String(200), nullable=False)
    category = Column(String(100))
    unit_cost = Column(Float, default=0.0)
    unit_price = Column(Float, default=0.0)
    preferred_vendor_id = Column(Integer, ForeignKey("vendors.id"))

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

    id = Column(Integer, Identity(always=False), primary_key=True)
    vendor_id = Column(Integer, ForeignKey("vendors.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    unit_cost = Column(Float, nullable=False)
    lead_time_days = Column(Integer, default=7)
    min_order_qty = Column(Integer, default=1)

    vendor = relationship("Vendor", back_populates="vendor_products")
    product = relationship("Product", back_populates="vendor_products")


class Warehouse(Base):
    __tablename__ = "warehouses"

    id = Column(Integer, Identity(always=False), primary_key=True)
    name = Column(String(200), nullable=False)
    location = Column(String(200))
    latitude = Column(Float)
    longitude = Column(Float)

    inventory_items = relationship("InventoryItem", back_populates="warehouse")


class InventoryItem(Base):
    __tablename__ = "inventory_items"

    id = Column(Integer, Identity(always=False), primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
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
    """Historical actual demand/sales, used as training signal for forecasting.

    `warehouse_id` records which warehouse the sale came out of. A product
    can be stocked at more than one warehouse (one InventoryItem per
    product/warehouse pair), so this is what lets demand — and the Trends
    page's outbound-volume chart — be attributed to the right location
    instead of guessed from the product alone. Nullable so older rows
    written before this column existed (if any survive a migration rather
    than a reseed) don't break.
    """
    __tablename__ = "demand_records"

    id = Column(Integer, Identity(always=False), primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"))
    record_date = Column(Date, nullable=False)
    qty_sold = Column(Integer, default=0)

    product = relationship("Product", back_populates="demand_records")
    warehouse = relationship("Warehouse")


class DemandForecast(Base):
    """Agent-generated forecast for a product over a future window."""
    __tablename__ = "demand_forecasts"

    id = Column(Integer, Identity(always=False), primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    forecast_date = Column(Date, nullable=False)
    horizon_days = Column(Integer, default=30)
    predicted_qty = Column(Float, default=0.0)
    confidence = Column(Float, default=0.7)
    method = Column(String(100), default="moving_average")
    rationale = Column(Text)
    agent_run_id = Column(Integer, ForeignKey("agent_runs.id"))
    created_at = Column(DateTime, default=datetime.utcnow)

    product = relationship("Product", back_populates="forecasts")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id = Column(Integer, Identity(always=False), primary_key=True)
    vendor_id = Column(Integer, ForeignKey("vendors.id"), nullable=False)
    status = Column(Enum(POStatus), default=POStatus.draft)
    total_amount = Column(Float, default=0.0)
    # The business date the order was placed, within the app's *simulated*
    # calendar (the time evolver's Year/Month) — NOT when this row was
    # actually written to the database. created_at below stays a real
    # wall-clock timestamp (as a real app's audit trail should); order_date
    # is what the Trends page and other "when did this happen in the
    # business" views should read, so they keep advancing with "Next Month"
    # instead of collapsing onto whatever day it actually is.
    order_date = Column(Date)
    expected_date = Column(Date)
    created_by = Column(String(50), default="procurement_agent")
    agent_run_id = Column(Integer, ForeignKey("agent_runs.id"))
    notes = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    vendor = relationship("Vendor", back_populates="purchase_orders")
    lines = relationship("PurchaseOrderLine", back_populates="purchase_order", cascade="all, delete-orphan")
    shipments = relationship("Shipment", back_populates="purchase_order")


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"

    id = Column(Integer, Identity(always=False), primary_key=True)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    qty = Column(Integer, nullable=False)
    unit_cost = Column(Float, nullable=False)

    purchase_order = relationship("PurchaseOrder", back_populates="lines")
    product = relationship("Product")


class ShippingRoute(Base):
    """A candidate shipping lane into a destination warehouse: one carrier's
    cost/speed/reliability trade-off on that lane. The logistics agent scores
    these and picks one whenever a purchase order is ready to ship.

    `origin` stays a free-text label (port/city) for backward compatibility
    with the original domestic-only lanes; `origin_country`/`origin_region`
    and `mode` are new and let international lanes be grouped and filtered
    (e.g. "every ocean lane out of Asia"). `legs` is the end-to-end
    breakdown of the journey — empty for the original simple domestic
    lanes, populated for international ones.
    """
    __tablename__ = "shipping_routes"

    id = Column(Integer, Identity(always=False), primary_key=True)
    origin = Column(String(200), nullable=False)
    origin_country = Column(String(100))
    origin_region = Column(String(50))  # Asia | Europe | South America | North America
    destination = Column(String(200), nullable=False)
    carrier = Column(String(100), nullable=False)
    mode = Column(String(50), default="truck")  # truck | ocean | air | rail | multimodal
    distance_km = Column(Float, nullable=False)
    cost = Column(Float, nullable=False)
    avg_transit_days = Column(Float, nullable=False)
    reliability_score = Column(Float, default=0.9)  # 0-1, on-time rate for this lane/carrier

    # Ocean-leg distance (nautical miles, summed from every `ocean` leg's
    # real land-avoiding sea path) and the freight cost computed from it —
    # see `backend/scripts/ocean_routing`. Both null for routes with no
    # ocean leg (domestic truck/rail/air-only lanes), whose `cost` already
    # covers the whole lane. For an ocean route, `cost` = a flat handling
    # fee + `ocean_cost`, so the real distance actually drives the price
    # instead of being an arbitrary seeded number.
    ocean_distance_nm = Column(Float)
    ocean_cost = Column(Float)

    shipments = relationship(
        "Shipment", back_populates="shipping_route", foreign_keys="Shipment.shipping_route_id"
    )
    legs = relationship(
        "RouteLeg", back_populates="route", cascade="all, delete-orphan",
        order_by="RouteLeg.sequence",
    )
    disruption_links = relationship(
        "RouteDisruption", back_populates="route", cascade="all, delete-orphan",
    )


class RouteLeg(Base):
    """One ordered hop of an end-to-end shipping route (factory pickup,
    inland trucking, port departure, ocean crossing, canal transit, port
    arrival, customs, last-mile delivery, ...). Purely descriptive — used
    to render the journey and to let disruptions target a specific leg
    (e.g. "Suez Canal transit") rather than the whole route.
    """
    __tablename__ = "route_legs"

    id = Column(Integer, Identity(always=False), primary_key=True)
    route_id = Column(Integer, ForeignKey("shipping_routes.id"), nullable=False)
    sequence = Column(Integer, nullable=False, default=0)
    leg_type = Column(Enum(RouteLegType), nullable=False)
    location = Column(String(200), nullable=False)  # e.g. "Port of Shanghai" or "Suez Canal"
    country = Column(String(100))
    description = Column(String(300))
    duration_days = Column(Float, default=0.0)  # baseline, before any disruption impact
    latitude = Column(Float)  # for plotting the leg on the route map
    longitude = Column(Float)

    # If this leg's scheduled mode of transport (trucking/rail/ocean/air) is
    # disrupted, an alternate transport mode that could cover the same hop —
    # e.g. a long inland trucking leg with rail as a fallback, or an ocean
    # leg with emergency air freight as a (far pricier, much faster) backup.
    # Purely informational: switching to it means booking a different route
    # candidate, not an automatic substitution.
    alt_mode = Column(String(50))
    alt_duration_days = Column(Float)

    # Ocean legs only: a real, land-avoiding sea path computed by the
    # @arcnautical/maritime-routing engine between this leg's departure
    # point and the next leg's arrival point, plus its great-circle-summed
    # distance in nautical miles. Populated once at seed time; null for any
    # non-ocean leg (trucking/rail/port/customs/canal/air/last-mile), and
    # null for ocean legs too if the routing engine wasn't reachable when
    # seeding ran (the route still works — the map just falls back to a
    # straight line for that leg).
    distance_nm = Column(Float)
    waypoints = Column(JSON)  # [{"lat": .., "lng": ..}, ...] along the sea path

    route = relationship("ShippingRoute", back_populates="legs")


class DisruptionEvent(Base):
    """A real-world-style event affecting one or more shipping lanes —
    tariffs, strikes, canal restrictions, weather, trade wars, fuel-cost
    spikes, etc. Impacts are deterministic multipliers/offsets applied on
    top of a route's baseline cost/transit/reliability wherever this event
    is linked to that route (see `RouteDisruption`); the logistics agent's
    route scoring and prompt both factor these in.
    """
    __tablename__ = "disruption_events"

    id = Column(Integer, Identity(always=False), primary_key=True)
    category = Column(Enum(DisruptionCategory), nullable=False)
    title = Column(String(200), nullable=False)
    description = Column(Text)
    region = Column(String(200))  # free-text label, e.g. "Red Sea / Suez Canal", "China"
    status = Column(Enum(DisruptionStatus), default=DisruptionStatus.active)
    severity = Column(Float, default=0.5)  # 0-1, for display/sorting only
    cost_impact_pct = Column(Float, default=0.0)  # e.g. 0.15 = +15% surcharge on affected lanes
    delay_impact_days = Column(Float, default=0.0)  # extra transit days on affected lanes
    reliability_impact = Column(Float, default=0.0)  # subtracted from affected lanes' reliability
    source_note = Column(String(300))  # short attribution/flavor text, not a live feed
    started_at = Column(DateTime, default=datetime.utcnow)
    resolved_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)

    route_links = relationship(
        "RouteDisruption", back_populates="disruption", cascade="all, delete-orphan",
    )

    @property
    def affected_route_ids(self) -> list[int]:
        return [link.route_id for link in self.route_links]


class RouteDisruption(Base):
    """Links a disruption event to every shipping route it affects. An
    explicit join (rather than matching on region text at query time) keeps
    "which routes does this affect" both directions deterministic and easy
    to query.
    """
    __tablename__ = "route_disruptions"

    id = Column(Integer, Identity(always=False), primary_key=True)
    route_id = Column(Integer, ForeignKey("shipping_routes.id"), nullable=False)
    disruption_id = Column(Integer, ForeignKey("disruption_events.id"), nullable=False)

    route = relationship("ShippingRoute", back_populates="disruption_links")
    disruption = relationship("DisruptionEvent", back_populates="route_links")


class Shipment(Base):
    __tablename__ = "shipments"

    id = Column(Integer, Identity(always=False), primary_key=True)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"))
    shipping_route_id = Column(Integer, ForeignKey("shipping_routes.id"))
    # The route the logistics agent would have picked with zero active
    # disruptions (best baseline cost/transit/reliability score). Equal to
    # shipping_route_id unless a disruption on that lane made an alternate
    # route score better at booking time, in which case this stays pointed
    # at the original "as scheduled" route so the Shipments page can show
    # both and explain the reroute.
    scheduled_route_id = Column(Integer, ForeignKey("shipping_routes.id"))
    reroute_reason = Column(Text)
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
    shipping_route = relationship("ShippingRoute", foreign_keys=[shipping_route_id], back_populates="shipments")
    scheduled_route = relationship("ShippingRoute", foreign_keys=[scheduled_route_id])

    @property
    def rerouted(self) -> bool:
        """True when the route actually booked differs from the one that
        would have been picked with zero active disruptions — i.e. a
        disruption on the originally-scheduled lane forced an alternate."""
        return bool(
            self.scheduled_route_id
            and self.shipping_route_id
            and self.scheduled_route_id != self.shipping_route_id
        )


class AgentRun(Base):
    """One execution of the multi-agent LangGraph pipeline."""
    __tablename__ = "agent_runs"

    id = Column(Integer, Identity(always=False), primary_key=True)
    trigger = Column(String(100), default="manual")  # manual | scheduled | event:<name>
    goal = Column(Text)
    status = Column(Enum(AgentRunStatus), default=AgentRunStatus.running)
    current_node = Column(String(100))
    summary = Column(Text)
    started_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime)

    # The simulated calendar date (from the time evolver's Year/Month, see
    # db_tools.current_sim_date) at the moment this run started — distinct
    # from started_at, which is the real wall-clock audit timestamp. Lets
    # the Runs list show "ran on this real date, representing sim month X"
    # even when several simulated months are advanced within one real
    # sitting.
    sim_date = Column(Date)

    # When this run was triggered for one specific low-stock product
    # ("Run agent for this item" on the Agent Workflow page) rather than a
    # full inventory sweep, these let the Runs list show something more
    # useful than a bare run id — the product and vendor the run was about,
    # and (via started_at) the date. target_product_name/vendor_name are
    # cached plain strings (not FKs) so the run list stays readable even if
    # the product or vendor is later deleted.
    target_product_id = Column(Integer, ForeignKey("products.id"))
    target_product_name = Column(String(200))
    vendor_name = Column(String(200))

    messages = relationship("AgentMessage", back_populates="run", cascade="all, delete-orphan")
    approvals = relationship("ApprovalRequest", back_populates="run", cascade="all, delete-orphan")


class AgentMessage(Base):
    """A single step/utterance emitted by an agent node during a run, for the UI timeline."""
    __tablename__ = "agent_messages"

    id = Column(Integer, Identity(always=False), primary_key=True)
    run_id = Column(Integer, ForeignKey("agent_runs.id"), nullable=False)
    agent_name = Column(String(100), nullable=False)  # supervisor | forecasting | procurement | logistics
    role = Column(String(50), default="agent")  # agent | tool | system
    content = Column(Text, nullable=False)
    extra_data = Column(JSON)
    created_at = Column(DateTime, default=datetime.utcnow)

    run = relationship("AgentRun", back_populates="messages")


class ApprovalRequest(Base):
    """Human-in-the-loop checkpoint raised by an agent (e.g. before placing a PO)."""
    __tablename__ = "approval_requests"

    id = Column(Integer, Identity(always=False), primary_key=True)
    run_id = Column(Integer, ForeignKey("agent_runs.id"), nullable=False)
    agent_name = Column(String(100), nullable=False)
    action_type = Column(String(100), nullable=False)  # create_purchase_order | expedite_shipment | ...
    description = Column(Text)
    payload = Column(JSON)
    status = Column(Enum(ApprovalStatus), default=ApprovalStatus.pending)
    decided_by = Column(String(100))
    decided_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)

    run = relationship("AgentRun", back_populates="approvals")


class SimulationClock(Base):
    """Singleton row tracking the simulated Year/Month the app is "at", plus
    the user-chosen time span for the run. Advanced one month at a time by
    the "Next Month" button on the Agent Workflow page; the monthly sales
    decay, shipment restocks, and the simulated-news-feed disruption
    generator (see `app.agents.simulation`) are all driven off this clock
    rather than the real wall-clock date.
    """
    __tablename__ = "simulation_clock"

    id = Column(String(20), primary_key=True, default=lambda: "singleton")
    year = Column(Integer, nullable=False)
    month = Column(Integer, nullable=False)  # 1-12
    time_span_months = Column(Integer, nullable=False, default=12)
    elapsed_months = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
