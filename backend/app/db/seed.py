"""Populate the database with a realistic sample supply-chain dataset:
vendors, warehouses, products, current inventory (some intentionally
below reorder point so the agents have work to do), 90 days of demand
history per product, multi-vendor sourcing options, candidate shipping
routes, a couple of open purchase orders, and shipments (including a
couple that are already late).

Run with:  python -m app.db.seed
"""
import random
from datetime import date, timedelta

from faker import Faker

from app.core.db import Base, engine, SessionLocal
from app.models import (
    Vendor, Product, VendorProduct, Warehouse, InventoryItem, DemandRecord,
    ShippingRoute, PurchaseOrder, PurchaseOrderLine, Shipment, POStatus, ShipmentStatus,
)

fake = Faker()
random.seed(42)
Faker.seed(42)

CATEGORIES = ["Electronics", "Packaging", "Raw Materials", "Hardware", "Office Supplies"]

VENDOR_NAMES = [
    "Pacific Components Inc.", "Meridian Supply Co.", "Northstar Industrial",
    "BlueRiver Logistics Parts", "Summit Manufacturing", "Atlas Materials Group",
]

PRODUCT_TEMPLATES = [
    ("Steel Bracket", "Hardware"),
    ("Corrugated Box - Large", "Packaging"),
    ("Circuit Board Rev C", "Electronics"),
    ("USB-C Cable 1m", "Electronics"),
    ("Packing Foam Sheet", "Packaging"),
    ("Hex Bolt M8", "Hardware"),
    ("Aluminum Sheet 2mm", "Raw Materials"),
    ("Shipping Label Roll", "Office Supplies"),
    ("Lithium Battery Pack", "Electronics"),
    ("Pallet Wrap", "Packaging"),
    ("Copper Wire Spool", "Raw Materials"),
    ("Safety Gloves (pair)", "Office Supplies"),
    ("Cardboard Divider Insert", "Packaging"),
    ("Power Supply Unit 65W", "Electronics"),
    ("Stainless Screw Set", "Hardware"),
    ("Industrial Adhesive Tube", "Raw Materials"),
]

# Candidate shipping lanes into each destination warehouse. Each lane is one
# carrier's cost/speed/reliability trade-off; the logistics agent scores
# these and an LLM picks one whenever a purchase order is ready to ship.
# (Simplification: lanes are keyed by destination warehouse only, not by
# vendor origin, since the current schema doesn't carry a vendor location —
# good enough to give the agent real trade-offs to reason about.)
ROUTE_TEMPLATES = {
    "Main Distribution Center": [
        ("Regional Hub, OH", "UPS Ground", 180, 95.0, 2.5, 0.96),
        ("Regional Hub, OH", "FedEx Freight", 180, 140.0, 1.5, 0.93),
        ("Regional Hub, OH", "YRC Freight", 180, 70.0, 4.0, 0.85),
        ("National DC, TX", "Schneider National", 1450, 410.0, 3.0, 0.90),
    ],
    "West Coast Hub": [
        ("Port of Long Beach, CA", "UPS Ground", 450, 180.0, 3.0, 0.94),
        ("Port of Long Beach, CA", "FedEx Freight", 450, 260.0, 1.8, 0.92),
        ("Port of Long Beach, CA", "Old Dominion Freight", 450, 150.0, 4.5, 0.88),
        ("National DC, TX", "Schneider National", 1900, 520.0, 3.5, 0.89),
    ],
}


def seed():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        warehouses = [
            Warehouse(name="Main Distribution Center", location="Columbus, OH"),
            Warehouse(name="West Coast Hub", location="Reno, NV"),
        ]
        db.add_all(warehouses)
        db.flush()

        vendors = []
        for name in VENDOR_NAMES:
            v = Vendor(
                name=name,
                contact_email=fake.company_email(),
                lead_time_days=random.choice([3, 5, 7, 10, 14]),
                reliability_score=round(random.uniform(0.75, 0.99), 2),
            )
            vendors.append(v)
        db.add_all(vendors)
        db.flush()

        products = []
        for name, category in PRODUCT_TEMPLATES:
            unit_cost = round(random.uniform(0.5, 120), 2)
            product = Product(
                sku=f"SKU-{fake.unique.random_number(digits=5)}",
                name=name,
                category=category,
                unit_cost=unit_cost,
                unit_price=round(unit_cost * random.uniform(1.3, 1.9), 2),
                preferred_vendor_id=random.choice(vendors).id,
            )
            products.append(product)
        db.add_all(products)
        db.flush()

        # Deliberately leave 3 products with no preferred vendor, to exercise
        # the "no vendor assigned yet" path. Two of them still get vendor
        # sourcing options below (so the supplier-scoring agent can pick one
        # on its own); the third is left with none at all, to keep the
        # "skipped — no vendor on file" path exercised too.
        unassigned_products = random.sample(products, 3)
        for p in unassigned_products:
            p.preferred_vendor_id = None
        db.commit()
        no_sourcing_product_id = unassigned_products[0].id

        # --- Vendor sourcing options: 2-3 vendors per product, with real
        # cost/lead-time trade-offs for the supplier-scoring agent to weigh ---
        for product in products:
            if product.id == no_sourcing_product_id:
                continue
            candidate_vendors = random.sample(vendors, k=random.choice([2, 3]))
            if product.preferred_vendor_id and product.preferred_vendor_id not in [v.id for v in candidate_vendors]:
                candidate_vendors[0] = next(v for v in vendors if v.id == product.preferred_vendor_id)
            for v in candidate_vendors:
                cost_variance = random.uniform(0.85, 1.25)
                db.add(VendorProduct(
                    vendor_id=v.id,
                    product_id=product.id,
                    unit_cost=round(product.unit_cost * cost_variance, 2),
                    lead_time_days=max(2, v.lead_time_days + random.randint(-2, 4)),
                    min_order_qty=random.choice([1, 10, 25, 50]),
                ))
        db.commit()

        # --- Shipping routes: a few candidate lanes into each warehouse ---
        for warehouse in warehouses:
            for origin, carrier, distance_km, cost, avg_transit_days, reliability in ROUTE_TEMPLATES.get(warehouse.name, []):
                db.add(ShippingRoute(
                    origin=origin,
                    destination=warehouse.name,
                    carrier=carrier,
                    distance_km=distance_km,
                    cost=cost,
                    avg_transit_days=avg_transit_days,
                    reliability_score=reliability,
                ))
        db.commit()

        # --- Inventory: make ~40% of products low-stock on purpose ---
        for i, product in enumerate(products):
            warehouse = warehouses[i % len(warehouses)]
            reorder_point = random.randint(15, 60)
            reorder_qty = random.randint(80, 300)
            is_low = i % 5 < 2  # 2 of every 5 products start low on stock
            qty_on_hand = random.randint(0, reorder_point) if is_low else random.randint(reorder_point + 20, reorder_point + 400)
            item = InventoryItem(
                product_id=product.id,
                warehouse_id=warehouse.id,
                qty_on_hand=qty_on_hand,
                qty_reserved=random.randint(0, min(10, qty_on_hand)),
                reorder_point=reorder_point,
                reorder_qty=reorder_qty,
            )
            db.add(item)
        db.commit()

        # --- 90 days of demand history per product, with mild trend + noise ---
        today = date.today()
        for product in products:
            base_rate = random.uniform(0.5, 8)
            trend = random.uniform(-0.01, 0.02)
            for d in range(90, 0, -1):
                day = today - timedelta(days=d)
                rate = max(base_rate * (1 + trend * (90 - d)), 0)
                qty = max(int(random.gauss(rate, rate * 0.4 + 0.3)), 0)
                db.add(DemandRecord(product_id=product.id, record_date=day, qty_sold=qty))
        db.commit()

        # --- A couple of pre-existing purchase orders ---
        vendor_a, vendor_b = vendors[0], vendors[1]
        po1 = PurchaseOrder(
            vendor_id=vendor_a.id, status=POStatus.sent,
            expected_date=today + timedelta(days=4), created_by="user",
        )
        db.add(po1)
        db.flush()
        line_products = [p for p in products if p.preferred_vendor_id == vendor_a.id][:2] or products[:2]
        total = 0
        for p in line_products:
            qty = random.randint(50, 150)
            db.add(PurchaseOrderLine(purchase_order_id=po1.id, product_id=p.id, qty=qty, unit_cost=p.unit_cost))
            total += qty * p.unit_cost
        po1.total_amount = total
        db.commit()

        # --- Shipments: a couple in transit, one already late, one delivered ---
        route_main = db.query(ShippingRoute).filter(ShippingRoute.destination == "Main Distribution Center").first()
        route_west = db.query(ShippingRoute).filter(ShippingRoute.destination == "West Coast Hub").first()
        db.add_all([
            Shipment(
                purchase_order_id=po1.id, shipping_route_id=route_main.id if route_main else None,
                carrier="FedEx Freight",
                tracking_number=f"FX{fake.unique.random_number(digits=9)}",
                origin="Columbus, OH", destination="Main Distribution Center",
                distance_km=route_main.distance_km if route_main else None,
                cost=route_main.cost if route_main else None,
                status=ShipmentStatus.in_transit,
                ship_date=today - timedelta(days=2), eta=today + timedelta(days=2),
            ),
            Shipment(
                shipping_route_id=route_west.id if route_west else None,
                carrier="YRC Freight",
                tracking_number=f"YR{fake.unique.random_number(digits=9)}",
                origin="Reno, NV", destination="West Coast Hub",
                distance_km=route_west.distance_km if route_west else None,
                cost=route_west.cost if route_west else None,
                status=ShipmentStatus.in_transit,
                ship_date=today - timedelta(days=6), eta=today - timedelta(days=1),
            ),
            Shipment(
                carrier="UPS Ground",
                tracking_number=f"UP{fake.unique.random_number(digits=9)}",
                origin="Columbus, OH", destination="Main Distribution Center",
                status=ShipmentStatus.delivered,
                ship_date=today - timedelta(days=10), eta=today - timedelta(days=5),
                delivered_date=today - timedelta(days=4),
            ),
        ])
        db.commit()

        vendor_product_count = db.query(VendorProduct).count()
        route_count = db.query(ShippingRoute).count()
        print(f"Seeded {len(vendors)} vendors, {len(products)} products, "
              f"{len(warehouses)} warehouses, {vendor_product_count} vendor sourcing options, "
              f"{route_count} candidate shipping routes, 90 days of demand history, "
              f"1 open PO, and 3 shipments.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
