"""Populate the database with a realistic sample supply-chain dataset:
vendors, warehouses, products, current inventory (some intentionally
below reorder point so the agents have work to do), 90 days of demand
history per product, multi-vendor sourcing options, candidate shipping
routes — domestic plus end-to-end international lanes out of Asia, Europe
and South America, each broken into legs (factory → port → ocean/canal →
port → customs → last-mile) — a set of real-world-style disruption events
(tariffs, strikes, canal restrictions, weather, trade wars, ...) linked to
the lanes they affect, a couple of open purchase orders, and shipments
(including a couple that are already late).

Run with:  python -m app.db.seed
"""
import json
import random
import shutil
import subprocess
import tempfile
from pathlib import Path
from datetime import date, datetime, timedelta

from faker import Faker
from sqlalchemy import text

from app.core.db import Base, engine, SessionLocal
from app.models import (
    Vendor, Product, VendorProduct, Warehouse, InventoryItem, DemandRecord,
    ShippingRoute, RouteLeg, RouteLegType, DisruptionEvent, DisruptionCategory,
    DisruptionStatus, RouteDisruption,
    PurchaseOrder, PurchaseOrderLine, Shipment, POStatus, ShipmentStatus,
)

fake = Faker()
random.seed(42)
Faker.seed(42)

# ---------------------------------------------------------------------------
# Ocean-leg geometry (real, land-avoiding sea paths + distance), computed via
# the @arcnautical/maritime-routing Node package in backend/scripts/ocean_routing.
# ---------------------------------------------------------------------------

OCEAN_SCRIPT_DIR = Path(__file__).resolve().parents[2] / "scripts" / "ocean_routing"
OCEAN_SPEED_KNOTS = 18.0  # blended average incl. port maneuvering/slow steaming
OCEAN_RATE_PER_NM = 0.14  # $/nautical mile, scaled for a 40ft container
OCEAN_HANDLING_FEE = 420.0  # flat $, covers factory/trucking/port/customs legs


def compute_ocean_leg_geometry(routes: list[dict]) -> dict[str, dict]:
    """For every `ocean` leg across all international route specs, ask the
    maritime-routing Node package for a real land-avoiding sea path between
    the leg before it and the leg after it, plus that path's distance in
    nautical miles. Returns {} (and prints a warning) if Node or the
    package isn't available — every caller treats that as "no data for this
    leg" and falls back to the original hand-authored distance/cost/timing,
    so a missing Node toolchain never breaks seeding.
    """
    requests = []
    for spec in routes:
        legs = spec["legs"]
        for i, l in enumerate(legs):
            if l["type"] != RouteLegType.ocean:
                continue
            start = legs[i - 1] if i > 0 else l
            end = legs[i + 1] if i + 1 < len(legs) else l
            requests.append({
                "key": f"{spec['key']}::{i}",
                "startLat": start["lat"], "startLng": start["lng"],
                "endLat": end["lat"], "endLng": end["lng"],
            })

    if not requests:
        return {}

    node = shutil.which("node")
    script = OCEAN_SCRIPT_DIR / "compute_ocean_legs.mjs"
    if not node or not script.exists() or not (OCEAN_SCRIPT_DIR / "node_modules").exists():
        print("  [ocean-routing] node / @arcnautical/maritime-routing not available — "
              "keeping hand-authored distances for ocean legs.")
        return {}

    with tempfile.TemporaryDirectory() as tmp:
        in_path = Path(tmp) / "in.json"
        out_path = Path(tmp) / "out.json"
        in_path.write_text(json.dumps(requests))
        try:
            subprocess.run(
                [node, str(script), str(in_path), str(out_path)],
                cwd=str(OCEAN_SCRIPT_DIR), check=True, capture_output=True, text=True, timeout=240,
            )
            data = json.loads(out_path.read_text())
        except Exception as exc:  # noqa: BLE001
            print(f"  [ocean-routing] computation failed ({exc}) — keeping hand-authored distances.")
            return {}

    print(f"  [ocean-routing] computed {sum(1 for v in data.values() if v)} / {len(requests)} ocean leg path(s).")
    return data

CATEGORIES = ["Electronics", "Packaging", "Raw Materials", "Hardware", "Office Supplies"]

VENDOR_NAMES = [
    "Pacific Components Inc.", "Meridian Supply Co.", "Northstar Industrial",
    "BlueRiver Logistics Parts", "Summit Manufacturing", "Atlas Materials Group",
]

# A vendor based overseas ships on the international lanes out of its
# region/country (see logistics_node), not a domestic US truck route, so
# its PO's shipping cost/time — and any reroute — is driven by the real
# ocean-leg geometry and disruptions on that lane. Domestic vendors (not
# listed here) get origin_country/origin_region left null, which the
# logistics agent treats as "North America" / US truck lanes only.
OVERSEAS_VENDORS = [
    ("Shenzhen Precision Components", "China", "Asia"),
    ("Hanoi Textile & Hardware Co.", "Vietnam", "Asia"),
    ("EuroTech Fasteners GmbH", "Germany", "Europe"),
    ("Andes Materials S.A.", "Chile", "South America"),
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

# Newer product line stocked only at the two newer, single-warehouse
# locations (Austin, TX and Columbia, SC) rather than round-robined across
# the original two warehouses like PRODUCT_TEMPLATES above. Each entry is
# (name, category, warehouse_name, cost_min, cost_max) — a tighter,
# component-appropriate cost range instead of the generic $0.50-$120 spread
# used for the original catalog, since a LiDAR unit and a servo motor don't
# belong on the same price curve.
NEW_PRODUCT_TEMPLATES = [
    ("Microcontroller", "Electronics", "Austin, TX", 6, 28),
    ("LiDAR Instrument", "Electronics", "Austin, TX", 180, 650),
    ("Ultrasonic Sensor", "Electronics", "Austin, TX", 5, 22),
    ("Inertial Measurement Unit", "Electronics", "Austin, TX", 22, 85),
    ("DC Motor", "Hardware", "Austin, TX", 10, 45),
    ("Infrared Sensor", "Electronics", "Columbia, SC", 6, 26),
    ("Gyroscope", "Electronics", "Columbia, SC", 15, 60),
    ("Solar Power Pack", "Electronics", "Columbia, SC", 45, 160),
    ("3D-Printed Frame", "Raw Materials", "Columbia, SC", 12, 65),
    ("Servo Motor", "Hardware", "Columbia, SC", 8, 38),
]

# An existing product stocked at BOTH original warehouses, on top of its
# normal round-robin assignment — a simple, realistic example of a product
# that lives in more than one location (e.g. a generic packaging material
# that both distribution centers keep on hand, or the kind of item that
# ends up re-homed to the nearer warehouse after an alternate-route reroute
# through the canal).
DUAL_WAREHOUSE_PRODUCT_NAME = "Pallet Wrap"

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
    "Austin, TX": [
        ("Regional Hub, TX", "UPS Ground", 150, 85.0, 2.0, 0.96),
        ("Regional Hub, TX", "FedEx Freight", 150, 125.0, 1.3, 0.93),
        ("Regional Hub, TX", "YRC Freight", 150, 60.0, 3.5, 0.85),
        ("National DC, OH", "Schneider National", 1750, 480.0, 3.5, 0.89),
    ],
    "Columbia, SC": [
        ("Regional Hub, SC", "UPS Ground", 140, 80.0, 2.0, 0.96),
        ("Regional Hub, SC", "FedEx Freight", 140, 120.0, 1.3, 0.93),
        ("Regional Hub, SC", "Old Dominion Freight", 140, 65.0, 3.2, 0.87),
        ("National DC, OH", "Schneider National", 650, 260.0, 2.0, 0.91),
    ],
}

# ---------------------------------------------------------------------------
# International lanes: end-to-end routes from vendor-manufacturing regions
# in Asia, Europe and South America into the two US warehouses, each broken
# into the real legs a shipment actually makes (factory pickup → inland
# trucking → port → ocean crossing → [canal transit] → port → customs →
# last-mile). `key` is only used below to attach disruption events to the
# right lanes; it isn't stored.
#
# Several lanes intentionally land at a *different* US port, or leave from a
# different foreign port, than the "primary" lane for the same country —
# those are the reroute options: if a scheduled port, canal, or inland
# service has a problem, these are what the logistics agent (and the Routes
# page's map) can offer as an alternative. `leg()` also takes `lat`/`lng`
# for mapping and an optional `alt_mode`/`alt_days` where a leg's transport
# mode has a realistic fallback (e.g. rail instead of truck on a long
# inland haul, or emergency air freight across a blocked canal).
# ---------------------------------------------------------------------------
def leg(leg_type, location, country, description, days, lat, lng, alt_mode=None, alt_days=None):
    return {
        "type": leg_type, "location": location, "country": country, "description": description,
        "days": days, "lat": lat, "lng": lng, "alt_mode": alt_mode, "alt_days": alt_days,
    }


INTERNATIONAL_ROUTES = [
    # ---- China: 3 origin ports (Shanghai/Ningbo/Shenzhen) x 4 US arrival
    # ports (Long Beach, Seattle, Savannah via Panama, Houston via Panama) ----
    {
        "key": "china_west_ocean",
        "origin": "Port of Shanghai", "origin_country": "China", "origin_region": "Asia",
        "destination": "West Coast Hub", "carrier": "COSCO Shipping", "mode": "ocean",
        "distance_km": 10900, "cost": 2150.0, "avg_transit_days": 21.0, "reliability_score": 0.88,
        "legs": [
            leg(RouteLegType.factory_pickup, "Shenzhen, China", "China", "Factory pickup & consolidation", 1, 22.54, 114.06),
            leg(RouteLegType.trucking, "Shenzhen → Shanghai", "China", "Inland trucking to port", 2, 26.5, 118.0, alt_mode="rail", alt_days=3),
            leg(RouteLegType.port, "Port of Shanghai", "China", "Export customs & vessel loading", 1, 31.23, 121.47),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Trans-Pacific ocean leg", 14, 40.0, 175.0),
            leg(RouteLegType.port, "Port of Long Beach, CA", "United States", "Import customs & unloading", 2, 33.75, -118.19),
            leg(RouteLegType.last_mile, "Long Beach → West Coast Hub", "United States", "Last-mile trucking", 1, 36.5, -119.0),
        ],
    },
    {
        "key": "china_seattle_alt",
        "origin": "Port of Shanghai", "origin_country": "China", "origin_region": "Asia",
        "destination": "West Coast Hub", "carrier": "Evergreen Line", "mode": "ocean",
        "distance_km": 9700, "cost": 2080.0, "avg_transit_days": 18.0, "reliability_score": 0.90,
        "legs": [
            leg(RouteLegType.factory_pickup, "Shenzhen, China", "China", "Factory pickup & consolidation", 1, 22.54, 114.06),
            leg(RouteLegType.trucking, "Shenzhen → Shanghai", "China", "Inland trucking to port", 2, 26.5, 118.0, alt_mode="rail", alt_days=3),
            leg(RouteLegType.port, "Port of Shanghai", "China", "Export customs & vessel loading", 1, 31.23, 121.47),
            leg(RouteLegType.ocean, "North Pacific great-circle crossing", None, "Trans-Pacific ocean leg (shorter northern route)", 11, 48.0, 178.0),
            leg(RouteLegType.port, "Port of Seattle, WA", "United States", "Import customs & unloading", 2, 47.58, -122.35),
            leg(RouteLegType.last_mile, "Seattle → West Coast Hub", "United States", "Last-mile trucking", 1, 42.5, -121.0),
        ],
    },
    {
        "key": "china_air",
        "origin": "Shenzhen Airport", "origin_country": "China", "origin_region": "Asia",
        "destination": "West Coast Hub", "carrier": "Cathay Pacific Cargo", "mode": "air",
        "distance_km": 11600, "cost": 9200.0, "avg_transit_days": 4.0, "reliability_score": 0.95,
        "legs": [
            leg(RouteLegType.factory_pickup, "Shenzhen, China", "China", "Factory pickup", 1, 22.54, 114.06),
            leg(RouteLegType.trucking, "Shenzhen → HKG Airport", "China", "Trucking to airport", 1, 22.31, 113.91),
            leg(RouteLegType.air, "Trans-Pacific air freight", None, "Air cargo leg", 1, 40.0, -170.0),
            leg(RouteLegType.customs, "LAX import customs", "United States", "Customs clearance", 1, 33.94, -118.41),
            leg(RouteLegType.last_mile, "LAX → West Coast Hub", "United States", "Last-mile trucking", 1, 36.5, -119.5),
        ],
    },
    {
        "key": "china_panama",
        "origin": "Port of Ningbo", "origin_country": "China", "origin_region": "Asia",
        "destination": "Main Distribution Center", "carrier": "Maersk", "mode": "ocean",
        "distance_km": 19700, "cost": 2650.0, "avg_transit_days": 28.0, "reliability_score": 0.82,
        "legs": [
            leg(RouteLegType.factory_pickup, "Ningbo, China", "China", "Factory pickup & consolidation", 1, 29.87, 121.54),
            leg(RouteLegType.port, "Port of Ningbo", "China", "Export customs & vessel loading", 1, 29.87, 121.54),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Pacific leg to the canal", 11, 15.0, -150.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Caribbean / Atlantic crossing", None, "Atlantic leg to US East Coast", 10, 18.0, -75.0),
            leg(RouteLegType.port, "Port of Savannah, GA", "United States", "Import customs & unloading", 2, 32.08, -81.10),
            leg(RouteLegType.last_mile, "Savannah → Main Distribution Center", "United States", "Last-mile trucking", 2, 35.0, -82.0, alt_mode="rail", alt_days=4),
        ],
    },
    {
        "key": "china_houston_alt",
        "origin": "Port of Ningbo", "origin_country": "China", "origin_region": "Asia",
        "destination": "Main Distribution Center", "carrier": "CMA CGM", "mode": "ocean",
        "distance_km": 21500, "cost": 2700.0, "avg_transit_days": 29.0, "reliability_score": 0.80,
        "legs": [
            leg(RouteLegType.factory_pickup, "Ningbo, China", "China", "Factory pickup & consolidation", 1, 29.87, 121.54),
            leg(RouteLegType.port, "Port of Ningbo", "China", "Export customs & vessel loading", 1, 29.87, 121.54),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Pacific leg to the canal", 11, 15.0, -150.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Gulf of Mexico crossing", None, "Leg to the Gulf Coast", 11, 21.0, -90.0),
            leg(RouteLegType.port, "Port of Houston, TX", "United States", "Import customs & unloading", 2, 29.73, -95.26),
            leg(RouteLegType.last_mile, "Houston → Main Distribution Center", "United States", "Last-mile trucking", 2, 33.0, -89.0, alt_mode="rail", alt_days=4),
        ],
    },
    # ---- Vietnam: Ho Chi Minh (south) / Hai Phong (north) ----
    {
        "key": "vietnam_west",
        "origin": "Port of Cat Lai", "origin_country": "Vietnam", "origin_region": "Asia",
        "destination": "West Coast Hub", "carrier": "Ocean Network Express (ONE)", "mode": "ocean",
        "distance_km": 11800, "cost": 1950.0, "avg_transit_days": 19.0, "reliability_score": 0.87,
        "legs": [
            leg(RouteLegType.factory_pickup, "Ho Chi Minh City, Vietnam", "Vietnam", "Factory pickup", 1, 10.82, 106.63),
            leg(RouteLegType.trucking, "Ho Chi Minh City → Cat Lai", "Vietnam", "Inland trucking to port", 1, 10.77, 106.79),
            leg(RouteLegType.port, "Port of Cat Lai", "Vietnam", "Export customs & vessel loading", 1, 10.77, 106.79),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Trans-Pacific ocean leg", 13, 32.0, 175.0),
            leg(RouteLegType.port, "Port of Long Beach, CA", "United States", "Import customs & unloading", 2, 33.75, -118.19),
            leg(RouteLegType.last_mile, "Long Beach → West Coast Hub", "United States", "Last-mile trucking", 1, 36.5, -119.0),
        ],
    },
    {
        "key": "vietnam_la_alt",
        "origin": "Port of Cat Lai", "origin_country": "Vietnam", "origin_region": "Asia",
        "destination": "West Coast Hub", "carrier": "Yang Ming", "mode": "ocean",
        "distance_km": 11850, "cost": 1980.0, "avg_transit_days": 19.5, "reliability_score": 0.86,
        "legs": [
            leg(RouteLegType.factory_pickup, "Ho Chi Minh City, Vietnam", "Vietnam", "Factory pickup", 1, 10.82, 106.63),
            leg(RouteLegType.trucking, "Ho Chi Minh City → Cat Lai", "Vietnam", "Inland trucking to port", 1, 10.77, 106.79),
            leg(RouteLegType.port, "Port of Cat Lai", "Vietnam", "Export customs & vessel loading", 1, 10.77, 106.79),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Trans-Pacific ocean leg", 13.5, 32.0, 177.0),
            leg(RouteLegType.port, "Port of Los Angeles, CA", "United States", "Import customs & unloading", 2, 33.73, -118.26),
            leg(RouteLegType.last_mile, "Los Angeles → West Coast Hub", "United States", "Last-mile trucking", 1, 36.5, -119.0),
        ],
    },
    {
        "key": "vietnam_haiphong_alt",
        "origin": "Port of Hai Phong", "origin_country": "Vietnam", "origin_region": "Asia",
        "destination": "West Coast Hub", "carrier": "Wan Hai Lines", "mode": "ocean",
        "distance_km": 10600, "cost": 1920.0, "avg_transit_days": 19.0, "reliability_score": 0.86,
        "legs": [
            leg(RouteLegType.factory_pickup, "Hanoi, Vietnam", "Vietnam", "Factory pickup & consolidation", 1, 21.03, 105.85),
            leg(RouteLegType.trucking, "Hanoi → Hai Phong", "Vietnam", "Inland trucking to port", 1, 20.86, 106.68),
            leg(RouteLegType.port, "Port of Hai Phong", "Vietnam", "Export customs & vessel loading", 1, 20.86, 106.68),
            leg(RouteLegType.ocean, "North Pacific crossing", None, "Trans-Pacific ocean leg", 11, 46.0, 178.0),
            leg(RouteLegType.port, "Port of Seattle, WA", "United States", "Import customs & unloading", 2, 47.58, -122.35),
            leg(RouteLegType.last_mile, "Seattle → West Coast Hub", "United States", "Last-mile trucking", 1, 42.5, -121.0),
        ],
    },
    # ---- South Korea: Busan (south) / Incheon (northwest) ----
    {
        "key": "south_korea_west",
        "origin": "Port of Busan", "origin_country": "South Korea", "origin_region": "Asia",
        "destination": "West Coast Hub", "carrier": "HMM", "mode": "ocean",
        "distance_km": 9600, "cost": 1700.0, "avg_transit_days": 13.0, "reliability_score": 0.93,
        "legs": [
            leg(RouteLegType.factory_pickup, "Busan, South Korea", "South Korea", "Factory pickup", 1, 35.10, 129.04),
            leg(RouteLegType.port, "Port of Busan", "South Korea", "Export customs & vessel loading", 1, 35.10, 129.04),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Trans-Pacific ocean leg", 9, 40.0, 175.0),
            leg(RouteLegType.port, "Port of Long Beach, CA", "United States", "Import customs & unloading", 1, 33.75, -118.19),
            leg(RouteLegType.last_mile, "Long Beach → West Coast Hub", "United States", "Last-mile trucking", 1, 36.5, -119.0),
        ],
    },
    {
        "key": "south_korea_incheon_alt",
        "origin": "Port of Incheon", "origin_country": "South Korea", "origin_region": "Asia",
        "destination": "West Coast Hub", "carrier": "SM Line", "mode": "ocean",
        "distance_km": 9900, "cost": 1750.0, "avg_transit_days": 12.5, "reliability_score": 0.90,
        "legs": [
            leg(RouteLegType.factory_pickup, "Seoul, South Korea", "South Korea", "Factory pickup", 1, 37.57, 126.98),
            leg(RouteLegType.trucking, "Seoul → Incheon", "South Korea", "Inland trucking to port", 1, 37.45, 126.65),
            leg(RouteLegType.port, "Port of Incheon", "South Korea", "Export customs & vessel loading", 1, 37.45, 126.65),
            leg(RouteLegType.ocean, "North Pacific crossing", None, "Trans-Pacific ocean leg", 9, 45.0, 178.0),
            leg(RouteLegType.port, "Port of Seattle, WA", "United States", "Import customs & unloading", 1, 47.58, -122.35),
            leg(RouteLegType.last_mile, "Seattle → West Coast Hub", "United States", "Last-mile trucking", 1, 42.5, -121.0),
        ],
    },
    # ---- India: Nhava Sheva via Suez / Chennai via Cape of Good Hope ----
    {
        "key": "india_suez",
        "origin": "Nhava Sheva (JNPT)", "origin_country": "India", "origin_region": "Asia",
        "destination": "Main Distribution Center", "carrier": "MSC", "mode": "ocean",
        "distance_km": 20500, "cost": 2400.0, "avg_transit_days": 32.0, "reliability_score": 0.80,
        "legs": [
            leg(RouteLegType.factory_pickup, "Mumbai, India", "India", "Factory pickup & consolidation", 2, 19.08, 72.88),
            leg(RouteLegType.trucking, "Mumbai → Nhava Sheva", "India", "Inland trucking to port", 1, 18.95, 72.95, alt_mode="rail", alt_days=2),
            leg(RouteLegType.port, "Nhava Sheva (JNPT)", "India", "Export customs & vessel loading", 1, 18.95, 72.95),
            leg(RouteLegType.ocean, "Arabian Sea / Red Sea crossing", None, "Leg to the canal", 8, 15.0, 55.0),
            leg(RouteLegType.canal, "Suez Canal", "Egypt", "Canal transit", 1, 30.5, 32.35, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Mediterranean / Atlantic crossing", None, "Leg to US East Coast", 16, 36.0, -20.0),
            leg(RouteLegType.port, "Port of New York/New Jersey", "United States", "Import customs & unloading", 2, 40.67, -74.13),
            leg(RouteLegType.last_mile, "NY/NJ → Main Distribution Center", "United States", "Last-mile trucking", 1, 40.3, -78.0),
        ],
    },
    {
        "key": "india_cape_alt",
        "origin": "Port of Chennai", "origin_country": "India", "origin_region": "Asia",
        "destination": "Main Distribution Center", "carrier": "CMA CGM", "mode": "ocean",
        "distance_km": 28500, "cost": 2750.0, "avg_transit_days": 40.0, "reliability_score": 0.91,
        "legs": [
            leg(RouteLegType.factory_pickup, "Chennai, India", "India", "Factory pickup & consolidation", 1, 13.08, 80.27),
            leg(RouteLegType.port, "Port of Chennai", "India", "Export customs & vessel loading", 1, 13.08, 80.27),
            leg(RouteLegType.ocean, "Indian Ocean crossing", None, "Leg toward southern Africa", 12, -20.0, 60.0),
            leg(RouteLegType.ocean, "Cape of Good Hope passage", "South Africa", "Rounding the Cape — bypasses the Suez Canal entirely", 4, -34.36, 18.47),
            leg(RouteLegType.ocean, "South Atlantic crossing", None, "Leg to US East Coast", 20, 10.0, -30.0),
            leg(RouteLegType.port, "Port of Norfolk, VA", "United States", "Import customs & unloading", 2, 36.85, -76.33),
            leg(RouteLegType.last_mile, "Norfolk → Main Distribution Center", "United States", "Last-mile trucking", 1, 38.5, -79.5),
        ],
    },
    # ---- Germany: Hamburg / Bremerhaven ----
    {
        "key": "germany_east",
        "origin": "Port of Hamburg", "origin_country": "Germany", "origin_region": "Europe",
        "destination": "Main Distribution Center", "carrier": "Hapag-Lloyd", "mode": "ocean",
        "distance_km": 7600, "cost": 1600.0, "avg_transit_days": 12.0, "reliability_score": 0.94,
        "legs": [
            leg(RouteLegType.factory_pickup, "Stuttgart, Germany", "Germany", "Factory pickup", 1, 48.78, 9.18),
            leg(RouteLegType.trucking, "Stuttgart → Hamburg", "Germany", "Inland trucking to port", 1, 51.5, 9.5, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Hamburg", "Germany", "Export customs & vessel loading", 1, 53.55, 9.99),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Trans-Atlantic ocean leg", 7, 45.0, -30.0),
            leg(RouteLegType.port, "Port of New York/New Jersey", "United States", "Import customs & unloading", 1, 40.67, -74.13),
            leg(RouteLegType.last_mile, "NY/NJ → Main Distribution Center", "United States", "Last-mile trucking", 1, 40.3, -78.0),
        ],
    },
    {
        "key": "germany_baltimore_alt",
        "origin": "Port of Bremerhaven", "origin_country": "Germany", "origin_region": "Europe",
        "destination": "Main Distribution Center", "carrier": "ZIM", "mode": "ocean",
        "distance_km": 7400, "cost": 1650.0, "avg_transit_days": 13.0, "reliability_score": 0.93,
        "legs": [
            leg(RouteLegType.factory_pickup, "Stuttgart, Germany", "Germany", "Factory pickup", 1, 48.78, 9.18),
            leg(RouteLegType.trucking, "Stuttgart → Bremerhaven", "Germany", "Inland trucking to port", 1, 51.0, 9.0, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Bremerhaven", "Germany", "Export customs & vessel loading", 1, 53.54, 8.58),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Trans-Atlantic ocean leg", 8, 43.0, -35.0),
            leg(RouteLegType.port, "Port of Baltimore, MD", "United States", "Import customs & unloading", 1, 39.27, -76.58),
            leg(RouteLegType.last_mile, "Baltimore → Main Distribution Center", "United States", "Last-mile trucking", 1, 39.7, -79.0),
        ],
    },
    # ---- Netherlands / Italy: unchanged, single lane each ----
    {
        "key": "netherlands_east",
        "origin": "Port of Rotterdam", "origin_country": "Netherlands", "origin_region": "Europe",
        "destination": "Main Distribution Center", "carrier": "Maersk", "mode": "ocean",
        "distance_km": 7100, "cost": 1550.0, "avg_transit_days": 11.0, "reliability_score": 0.95,
        "legs": [
            leg(RouteLegType.factory_pickup, "Eindhoven, Netherlands", "Netherlands", "Factory pickup", 1, 51.44, 5.48),
            leg(RouteLegType.trucking, "Eindhoven → Rotterdam", "Netherlands", "Inland trucking to port", 1, 51.7, 5.0, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Rotterdam", "Netherlands", "Export customs & vessel loading", 1, 51.92, 4.48),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Trans-Atlantic ocean leg", 6, 45.0, -30.0),
            leg(RouteLegType.port, "Port of New York/New Jersey", "United States", "Import customs & unloading", 1, 40.67, -74.13),
            leg(RouteLegType.last_mile, "NY/NJ → Main Distribution Center", "United States", "Last-mile trucking", 1, 40.3, -78.0),
        ],
    },
    {
        "key": "italy_east",
        "origin": "Port of Genoa", "origin_country": "Italy", "origin_region": "Europe",
        "destination": "Main Distribution Center", "carrier": "MSC", "mode": "ocean",
        "distance_km": 8900, "cost": 1700.0, "avg_transit_days": 14.0, "reliability_score": 0.90,
        "legs": [
            leg(RouteLegType.factory_pickup, "Milan, Italy", "Italy", "Factory pickup", 1, 45.46, 9.19),
            leg(RouteLegType.trucking, "Milan → Genoa", "Italy", "Inland trucking to port", 1, 44.9, 8.9, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Genoa", "Italy", "Export customs & vessel loading", 1, 44.41, 8.93),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Trans-Atlantic ocean leg", 9, 40.0, -25.0),
            leg(RouteLegType.port, "Port of New York/New Jersey", "United States", "Import customs & unloading", 1, 40.67, -74.13),
            leg(RouteLegType.last_mile, "NY/NJ → Main Distribution Center", "United States", "Last-mile trucking", 1, 40.3, -78.0),
        ],
    },
    # ---- Brazil: Santos (south) x 2 US ports / Rio de Janeiro alt ----
    {
        "key": "brazil_east",
        "origin": "Port of Santos", "origin_country": "Brazil", "origin_region": "South America",
        "destination": "Main Distribution Center", "carrier": "Maersk", "mode": "ocean",
        "distance_km": 8200, "cost": 1750.0, "avg_transit_days": 15.0, "reliability_score": 0.88,
        "legs": [
            leg(RouteLegType.factory_pickup, "São Paulo, Brazil", "Brazil", "Factory pickup", 1, -23.55, -46.63),
            leg(RouteLegType.trucking, "São Paulo → Santos", "Brazil", "Inland trucking to port", 1, -23.8, -46.4, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Santos", "Brazil", "Export customs & vessel loading", 1, -23.96, -46.33),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Direct Atlantic ocean leg", 10, 5.0, -45.0),
            leg(RouteLegType.port, "Port of Savannah, GA", "United States", "Import customs & unloading", 1, 32.08, -81.10),
            leg(RouteLegType.last_mile, "Savannah → Main Distribution Center", "United States", "Last-mile trucking", 1, 35.0, -82.0, alt_mode="rail", alt_days=3),
        ],
    },
    {
        "key": "brazil_miami_alt",
        "origin": "Port of Santos", "origin_country": "Brazil", "origin_region": "South America",
        "destination": "Main Distribution Center", "carrier": "MSC", "mode": "ocean",
        "distance_km": 7400, "cost": 1700.0, "avg_transit_days": 13.0, "reliability_score": 0.90,
        "legs": [
            leg(RouteLegType.factory_pickup, "São Paulo, Brazil", "Brazil", "Factory pickup", 1, -23.55, -46.63),
            leg(RouteLegType.trucking, "São Paulo → Santos", "Brazil", "Inland trucking to port", 1, -23.8, -46.4, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Santos", "Brazil", "Export customs & vessel loading", 1, -23.96, -46.33),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Direct Atlantic ocean leg to Miami", 9, 0.0, -42.0),
            leg(RouteLegType.port, "Port of Miami, FL", "United States", "Import customs & unloading", 1, 25.77, -80.17),
            leg(RouteLegType.last_mile, "Miami → Main Distribution Center", "United States", "Last-mile trucking", 2, 31.0, -83.0, alt_mode="rail", alt_days=4),
        ],
    },
    {
        "key": "brazil_neworleans_alt",
        "origin": "Port of Rio de Janeiro", "origin_country": "Brazil", "origin_region": "South America",
        "destination": "Main Distribution Center", "carrier": "CMA CGM", "mode": "ocean",
        "distance_km": 8600, "cost": 1780.0, "avg_transit_days": 16.0, "reliability_score": 0.85,
        "legs": [
            leg(RouteLegType.factory_pickup, "Rio de Janeiro, Brazil", "Brazil", "Factory pickup & consolidation", 1, -22.91, -43.17),
            leg(RouteLegType.port, "Port of Rio de Janeiro", "Brazil", "Export customs & vessel loading", 1, -22.88, -43.20),
            leg(RouteLegType.ocean, "Atlantic → Gulf of Mexico crossing", None, "Leg to the Gulf Coast", 13, 15.0, -55.0),
            leg(RouteLegType.port, "Port of New Orleans, LA", "United States", "Import customs & unloading", 1, 29.95, -90.07),
            leg(RouteLegType.last_mile, "New Orleans → Main Distribution Center", "United States", "Last-mile trucking", 1, 34.0, -86.0, alt_mode="rail", alt_days=4),
        ],
    },
    {
        "key": "brazil_panama_west",
        "origin": "Port of Santos", "origin_country": "Brazil", "origin_region": "South America",
        "destination": "West Coast Hub", "carrier": "CMA CGM", "mode": "ocean",
        "distance_km": 14600, "cost": 2300.0, "avg_transit_days": 24.0, "reliability_score": 0.80,
        "legs": [
            leg(RouteLegType.factory_pickup, "São Paulo, Brazil", "Brazil", "Factory pickup", 1, -23.55, -46.63),
            leg(RouteLegType.trucking, "São Paulo → Santos", "Brazil", "Inland trucking to port", 1, -23.8, -46.4, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Santos", "Brazil", "Export customs & vessel loading", 1, -23.96, -46.33),
            leg(RouteLegType.ocean, "Atlantic crossing to the canal", None, "Atlantic leg", 7, -5.0, -45.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Pacific crossing", None, "Pacific leg to US West Coast", 11, 10.0, -110.0),
            leg(RouteLegType.port, "Port of Long Beach, CA", "United States", "Import customs & unloading", 2, 33.75, -118.19),
            leg(RouteLegType.last_mile, "Long Beach → West Coast Hub", "United States", "Last-mile trucking", 1, 36.5, -119.0),
        ],
    },
    # ---- Chile: unchanged, single lane ----
    {
        "key": "chile_west",
        "origin": "Port of Valparaíso", "origin_country": "Chile", "origin_region": "South America",
        "destination": "West Coast Hub", "carrier": "Hapag-Lloyd", "mode": "ocean",
        "distance_km": 8700, "cost": 1500.0, "avg_transit_days": 10.0, "reliability_score": 0.91,
        "legs": [
            leg(RouteLegType.factory_pickup, "Santiago, Chile", "Chile", "Factory pickup", 1, -33.45, -70.67),
            leg(RouteLegType.trucking, "Santiago → Valparaíso", "Chile", "Inland trucking to port", 1, -33.1, -71.2, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Valparaíso", "Chile", "Export customs & vessel loading", 1, -33.05, -71.62),
            leg(RouteLegType.ocean, "Pacific coastal crossing", None, "Direct Pacific ocean leg", 5, -5.0, -90.0),
            leg(RouteLegType.port, "Port of Long Beach, CA", "United States", "Import customs & unloading", 1, 33.75, -118.19),
            leg(RouteLegType.last_mile, "Long Beach → West Coast Hub", "United States", "Last-mile trucking", 1, 36.5, -119.0),
        ],
    },
    {
        "key": "chile_panama_houston",
        "origin": "Port of Valparaíso", "origin_country": "Chile", "origin_region": "South America",
        "destination": "Main Distribution Center", "carrier": "Maersk", "mode": "ocean",
        "distance_km": 11200, "cost": 2050.0, "avg_transit_days": 19.0, "reliability_score": 0.84,
        "legs": [
            leg(RouteLegType.factory_pickup, "Santiago, Chile", "Chile", "Factory pickup", 1, -33.45, -70.67),
            leg(RouteLegType.trucking, "Santiago → Valparaíso", "Chile", "Inland trucking to port", 1, -33.1, -71.2, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Valparaíso", "Chile", "Export customs & vessel loading", 1, -33.05, -71.62),
            leg(RouteLegType.ocean, "Pacific crossing to the canal", None, "Pacific leg north to the canal", 6, -10.0, -82.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Gulf of Mexico crossing", None, "Leg to the Gulf Coast", 7, 21.0, -90.0),
            leg(RouteLegType.port, "Port of Houston, TX", "United States", "Import customs & unloading", 2, 29.73, -95.26),
            leg(RouteLegType.last_mile, "Houston → Main Distribution Center", "United States", "Last-mile trucking", 2, 33.0, -89.0, alt_mode="rail", alt_days=4),
        ],
    },
    # ---- New Panama Canal lanes: Italy → West Coast Hub, South Korea →
    # Miami — give Europe- and Asia-origin vendors a West-Coast/Gulf-side
    # candidate even when their usual Atlantic-side lane is disrupted. ----
    {
        "key": "italy_panama_west",
        "origin": "Port of Genoa", "origin_country": "Italy", "origin_region": "Europe",
        "destination": "West Coast Hub", "carrier": "MSC", "mode": "ocean",
        "distance_km": 16800, "cost": 2550.0, "avg_transit_days": 27.0, "reliability_score": 0.83,
        "legs": [
            leg(RouteLegType.factory_pickup, "Milan, Italy", "Italy", "Factory pickup", 1, 45.46, 9.19),
            leg(RouteLegType.trucking, "Milan → Genoa", "Italy", "Inland trucking to port", 1, 44.9, 8.9, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Genoa", "Italy", "Export customs & vessel loading", 1, 44.41, 8.93),
            leg(RouteLegType.ocean, "Atlantic crossing to the canal", None, "Atlantic leg", 9, 25.0, -55.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Pacific crossing", None, "Pacific leg to US West Coast", 11, 10.0, -110.0),
            leg(RouteLegType.port, "Port of Long Beach, CA", "United States", "Import customs & unloading", 2, 33.75, -118.19),
            leg(RouteLegType.last_mile, "Long Beach → West Coast Hub", "United States", "Last-mile trucking", 1, 36.5, -119.0),
        ],
    },
    {
        "key": "south_korea_panama_miami",
        "origin": "Port of Busan", "origin_country": "South Korea", "origin_region": "Asia",
        "destination": "Main Distribution Center", "carrier": "HMM", "mode": "ocean",
        "distance_km": 22600, "cost": 2800.0, "avg_transit_days": 30.0, "reliability_score": 0.81,
        "legs": [
            leg(RouteLegType.factory_pickup, "Busan, South Korea", "South Korea", "Factory pickup", 1, 35.10, 129.04),
            leg(RouteLegType.port, "Port of Busan", "South Korea", "Export customs & vessel loading", 1, 35.10, 129.04),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Pacific leg to the canal", 13, 15.0, -140.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Caribbean crossing", None, "Leg to Miami", 3, 15.0, -78.0),
            leg(RouteLegType.port, "Port of Miami, FL", "United States", "Import customs & unloading", 2, 25.77, -80.17),
            leg(RouteLegType.last_mile, "Miami → Main Distribution Center", "United States", "Last-mile trucking", 2, 31.0, -83.0, alt_mode="rail", alt_days=4),
        ],
    },
    # ---- Intra-Europe inland alternates: truck/rail a factory's goods to a
    # *different* European port than its primary lane, so a port strike or
    # congestion advisory at the home port (see DISRUPTIONS below) still
    # leaves a usable candidate instead of stranding the PO. ----
    {
        "key": "germany_rotterdam_alt",
        "origin": "Port of Rotterdam", "origin_country": "Germany", "origin_region": "Europe",
        "destination": "Main Distribution Center", "carrier": "Maersk", "mode": "multimodal",
        "distance_km": 7300, "cost": 1700.0, "avg_transit_days": 12.5, "reliability_score": 0.92,
        "legs": [
            leg(RouteLegType.factory_pickup, "Stuttgart, Germany", "Germany", "Factory pickup", 1, 48.78, 9.18),
            leg(RouteLegType.rail, "Stuttgart → Rotterdam", "Germany", "Overland rail to an alternate port, bypassing Hamburg/Bremerhaven", 2, 51.7, 6.5, alt_mode="truck", alt_days=2.5),
            leg(RouteLegType.port, "Port of Rotterdam", "Netherlands", "Export customs & vessel loading", 1, 51.92, 4.48),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Trans-Atlantic ocean leg", 6, 45.0, -30.0),
            leg(RouteLegType.port, "Port of New York/New Jersey", "United States", "Import customs & unloading", 1, 40.67, -74.13),
            leg(RouteLegType.last_mile, "NY/NJ → Main Distribution Center", "United States", "Last-mile trucking", 1, 40.3, -78.0),
        ],
    },
    {
        "key": "italy_hamburg_alt",
        "origin": "Port of Hamburg", "origin_country": "Italy", "origin_region": "Europe",
        "destination": "Main Distribution Center", "carrier": "Hapag-Lloyd", "mode": "multimodal",
        "distance_km": 8400, "cost": 1800.0, "avg_transit_days": 14.5, "reliability_score": 0.90,
        "legs": [
            leg(RouteLegType.factory_pickup, "Milan, Italy", "Italy", "Factory pickup", 1, 45.46, 9.19),
            leg(RouteLegType.trucking, "Milan → Hamburg", "Italy", "Overland trucking to an alternate port, bypassing Genoa", 3, 48.5, 9.0, alt_mode="rail", alt_days=2.5),
            leg(RouteLegType.port, "Port of Hamburg", "Germany", "Export customs & vessel loading", 1, 53.55, 9.99),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Trans-Atlantic ocean leg", 7, 45.0, -30.0),
            leg(RouteLegType.port, "Port of New York/New Jersey", "United States", "Import customs & unloading", 1, 40.67, -74.13),
            leg(RouteLegType.last_mile, "NY/NJ → Main Distribution Center", "United States", "Last-mile trucking", 1, 40.3, -78.0),
        ],
    },
    # ---- Austin, TX / Columbia, SC lanes: overseas sourcing for the newer
    # product line. Austin gets an Asia lane (China, matching Shenzhen
    # Precision Components — a natural fit for the electronics it ships)
    # plus a South America reroute option (Chile) that lands at the SAME
    # Gulf port, Houston, as the Main Distribution Center's canal lane
    # above — a concrete version of "a canal reroute lands at the nearest
    # warehouse" (Houston is ~2.5hrs from Austin, vs. hauling it on to Ohio).
    # Columbia gets a Europe lane (Germany, matching EuroTech Fasteners
    # GmbH) plus an Asia reroute option (Vietnam) via Panama into
    # Charleston, SC, the real deep-water port nearest Columbia. ----
    {
        "key": "china_austin_houston",
        "origin": "Port of Ningbo", "origin_country": "China", "origin_region": "Asia",
        "destination": "Austin, TX", "carrier": "OOCL", "mode": "ocean",
        "distance_km": 21700, "cost": 2600.0, "avg_transit_days": 29.5, "reliability_score": 0.82,
        "legs": [
            leg(RouteLegType.factory_pickup, "Shenzhen, China", "China", "Factory pickup & consolidation", 1, 22.54, 114.06),
            leg(RouteLegType.trucking, "Shenzhen → Ningbo", "China", "Inland trucking to port", 2, 26.5, 118.0, alt_mode="rail", alt_days=3),
            leg(RouteLegType.port, "Port of Ningbo", "China", "Export customs & vessel loading", 1, 29.87, 121.54),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Pacific leg to the canal", 11, 15.0, -150.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Gulf of Mexico crossing", None, "Leg to the Gulf Coast", 11, 21.0, -90.0),
            leg(RouteLegType.port, "Port of Houston, TX", "United States", "Import customs & unloading", 2, 29.73, -95.26),
            leg(RouteLegType.last_mile, "Houston → Austin, TX", "United States", "Last-mile trucking", 1, 30.0, -96.5),
        ],
    },
    {
        "key": "chile_austin_houston_alt",
        "origin": "Port of Valparaíso", "origin_country": "Chile", "origin_region": "South America",
        "destination": "Austin, TX", "carrier": "CMA CGM", "mode": "ocean",
        "distance_km": 11300, "cost": 2000.0, "avg_transit_days": 19.5, "reliability_score": 0.83,
        "legs": [
            leg(RouteLegType.factory_pickup, "Santiago, Chile", "Chile", "Factory pickup", 1, -33.45, -70.67),
            leg(RouteLegType.trucking, "Santiago → Valparaíso", "Chile", "Inland trucking to port", 1, -33.1, -71.2, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Valparaíso", "Chile", "Export customs & vessel loading", 1, -33.05, -71.62),
            leg(RouteLegType.ocean, "Pacific crossing to the canal", None, "Pacific leg north to the canal", 6, -10.0, -82.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Gulf of Mexico crossing", None, "Leg to the Gulf Coast", 7, 21.0, -90.0),
            leg(RouteLegType.port, "Port of Houston, TX", "United States", "Import customs & unloading", 2, 29.73, -95.26),
            leg(RouteLegType.last_mile, "Houston → Austin, TX", "United States", "Last-mile trucking", 1, 30.0, -96.5),
        ],
    },
    {
        "key": "germany_columbia_charleston",
        "origin": "Port of Hamburg", "origin_country": "Germany", "origin_region": "Europe",
        "destination": "Columbia, SC", "carrier": "Hapag-Lloyd", "mode": "ocean",
        "distance_km": 7500, "cost": 1650.0, "avg_transit_days": 12.5, "reliability_score": 0.93,
        "legs": [
            leg(RouteLegType.factory_pickup, "Stuttgart, Germany", "Germany", "Factory pickup", 1, 48.78, 9.18),
            leg(RouteLegType.trucking, "Stuttgart → Hamburg", "Germany", "Inland trucking to port", 1, 51.5, 9.5, alt_mode="rail", alt_days=1.5),
            leg(RouteLegType.port, "Port of Hamburg", "Germany", "Export customs & vessel loading", 1, 53.55, 9.99),
            leg(RouteLegType.ocean, "Atlantic Ocean crossing", None, "Trans-Atlantic ocean leg", 7, 40.0, -35.0),
            leg(RouteLegType.port, "Port of Charleston, SC", "United States", "Import customs & unloading", 1, 32.78, -79.93),
            leg(RouteLegType.last_mile, "Charleston → Columbia, SC", "United States", "Last-mile trucking", 1, 33.4, -80.5),
        ],
    },
    {
        "key": "vietnam_columbia_charleston_alt",
        "origin": "Port of Hai Phong", "origin_country": "Vietnam", "origin_region": "Asia",
        "destination": "Columbia, SC", "carrier": "Wan Hai Lines", "mode": "ocean",
        "distance_km": 19500, "cost": 2650.0, "avg_transit_days": 31.0, "reliability_score": 0.80,
        "legs": [
            leg(RouteLegType.factory_pickup, "Hanoi, Vietnam", "Vietnam", "Factory pickup & consolidation", 1, 21.03, 105.85),
            leg(RouteLegType.trucking, "Hanoi → Hai Phong", "Vietnam", "Inland trucking to port", 1, 20.86, 106.68),
            leg(RouteLegType.port, "Port of Hai Phong", "Vietnam", "Export customs & vessel loading", 1, 20.86, 106.68),
            leg(RouteLegType.ocean, "Pacific Ocean crossing", None, "Pacific leg to the canal", 13, 10.0, -140.0),
            leg(RouteLegType.canal, "Panama Canal", "Panama", "Canal transit", 1, 9.08, -79.68, alt_mode="air", alt_days=2),
            leg(RouteLegType.ocean, "Caribbean crossing", None, "Leg to the Southeast US coast", 3, 20.0, -75.0),
            leg(RouteLegType.port, "Port of Charleston, SC", "United States", "Import customs & unloading", 2, 32.78, -79.93),
            leg(RouteLegType.last_mile, "Charleston → Columbia, SC", "United States", "Last-mile trucking", 1, 33.4, -80.5),
        ],
    },
]

# ---------------------------------------------------------------------------
# Disruption events: real-world-style complications linked to the
# international lanes above by `key`. `delta_days` lets started_at be
# spread out (some long-running, some very recent) for realism. Impacts
# stack additively when more than one event hits the same lane (see
# `db_tools._apply_disruptions`).
# ---------------------------------------------------------------------------
DISRUPTIONS = [
    {
        "category": DisruptionCategory.war_conflict, "title": "Red Sea Shipping Attacks",
        "region": "Red Sea / Bab-el-Mandeb Strait", "severity": 0.9,
        "cost_impact_pct": 0.15, "delay_impact_days": 7, "reliability_impact": 0.10,
        "status": DisruptionStatus.active, "delta_days": 50,
        "source_note": "Military escalation along the Red Sea shipping lane",
        "description": "Vessel attacks near the Bab-el-Mandeb Strait have pushed many carriers to detour around southern Africa or accept war-risk premiums.",
        "routes": ["india_suez"],
    },
    {
        "category": DisruptionCategory.suez_canal, "title": "Suez Canal Rerouting Advisory",
        "region": "Suez Canal, Egypt", "severity": 0.6,
        "cost_impact_pct": 0.08, "delay_impact_days": 4, "reliability_impact": 0.05,
        "status": DisruptionStatus.monitoring, "delta_days": 50,
        "source_note": "Suez Canal Authority transit advisory",
        "description": "Reduced convoy frequency and war-risk insurance surcharges through the Suez Canal as some carriers continue to divert.",
        "routes": ["india_suez"],
    },
    {
        "category": DisruptionCategory.panama_canal, "title": "Panama Canal Draft Restrictions",
        "region": "Panama Canal", "severity": 0.6,
        "cost_impact_pct": 0.10, "delay_impact_days": 4, "reliability_impact": 0.08,
        "status": DisruptionStatus.active, "delta_days": 90,
        "source_note": "Panama Canal Authority water-level advisory",
        "description": "Below-average reservoir levels continue to cap daily transit slots, with surcharge auctions for priority booking.",
        "routes": [
            "china_panama", "china_houston_alt", "brazil_panama_west",
            "chile_panama_houston", "italy_panama_west", "south_korea_panama_miami",
        ],
    },
    {
        "category": DisruptionCategory.container_shortage, "title": "Asia Export Container Shortage",
        "region": "China, Vietnam & South Korea export terminals", "severity": 0.5,
        "cost_impact_pct": 0.07, "delay_impact_days": 2, "reliability_impact": 0.03,
        "status": DisruptionStatus.active, "delta_days": 20,
        "source_note": "Carrier equipment-availability bulletin",
        "description": "Empty container repositioning hasn't kept pace with export demand out of major Asian terminals.",
        "routes": [
            "china_west_ocean", "china_seattle_alt", "china_panama", "china_houston_alt",
            "vietnam_west", "vietnam_la_alt", "vietnam_haiphong_alt",
            "south_korea_west", "south_korea_incheon_alt",
        ],
    },
    {
        "category": DisruptionCategory.port_congestion, "title": "Port of Long Beach Congestion",
        "region": "Port of Long Beach, CA", "severity": 0.5,
        "cost_impact_pct": 0.0, "delay_impact_days": 3, "reliability_impact": 0.05,
        "status": DisruptionStatus.active, "delta_days": 15,
        "source_note": "Terminal operator berth-wait bulletin",
        "description": "Vessel queuing and yard congestion are adding several days to unloading at the West Coast's busiest port.",
        "routes": ["china_west_ocean", "vietnam_west", "south_korea_west", "brazil_panama_west", "chile_west", "italy_panama_west"],
    },
    {
        "category": DisruptionCategory.port_strike, "title": "Port of Hamburg Labor Action",
        "region": "Port of Hamburg, Germany", "severity": 0.6,
        "cost_impact_pct": 0.03, "delay_impact_days": 6, "reliability_impact": 0.10,
        "status": DisruptionStatus.active, "delta_days": 6,
        "source_note": "Dockworkers' union strike notice",
        "description": "Rolling work stoppages by dockworkers over wage negotiations are backing up vessel loading.",
        "routes": ["germany_east"],
    },
    {
        "category": DisruptionCategory.trucker_strike, "title": "Western Europe Trucker Strike",
        "region": "Germany, Netherlands & Italy inland corridors", "severity": 0.4,
        "cost_impact_pct": 0.04, "delay_impact_days": 2, "reliability_impact": 0.03,
        "status": DisruptionStatus.monitoring, "delta_days": 10,
        "source_note": "Road haulage association advisory",
        "description": "Intermittent highway blockades by independent truckers protesting fuel costs are slowing inland drayage.",
        "routes": ["germany_east", "netherlands_east", "italy_east", "germany_rotterdam_alt", "italy_hamburg_alt"],
    },
    {
        "category": DisruptionCategory.factory_strike, "title": "Ho Chi Minh City Factory Strike",
        "region": "Ho Chi Minh City industrial zone, Vietnam", "severity": 0.5,
        "cost_impact_pct": 0.02, "delay_impact_days": 5, "reliability_impact": 0.06,
        "status": DisruptionStatus.active, "delta_days": 4,
        "source_note": "Local labor-ministry filing",
        "description": "A walkout at several contract manufacturers is delaying outbound consolidation and factory pickup.",
        "routes": ["vietnam_west", "vietnam_la_alt"],
    },
    {
        "category": DisruptionCategory.tariff, "title": "US Section 301 Tariffs on Chinese Goods",
        "region": "China — US import tariffs", "severity": 0.8,
        "cost_impact_pct": 0.25, "delay_impact_days": 0, "reliability_impact": 0.0,
        "status": DisruptionStatus.active, "delta_days": 400,
        "source_note": "USTR Section 301 tariff schedule",
        "description": "Standing additional duties on covered categories imported from China, applied at customs clearance.",
        "routes": ["china_west_ocean", "china_seattle_alt", "china_air", "china_panama", "china_houston_alt"],
    },
    {
        "category": DisruptionCategory.trade_war, "title": "US–China Trade Tensions",
        "region": "US–China trade relations", "severity": 0.6,
        "cost_impact_pct": 0.08, "delay_impact_days": 0, "reliability_impact": 0.03,
        "status": DisruptionStatus.active, "delta_days": 120,
        "source_note": "Trade-policy risk bulletin",
        "description": "Retaliatory measures and added customs scrutiny are increasing both cost and clearance uncertainty on China-origin ocean freight.",
        "routes": ["china_west_ocean", "china_seattle_alt", "china_panama", "china_houston_alt"],
    },
    {
        "category": DisruptionCategory.oil_price_spike, "title": "Bunker Fuel Surcharge Increase",
        "region": "Global — marine & jet fuel", "severity": 0.5,
        "cost_impact_pct": 0.06, "delay_impact_days": 0, "reliability_impact": 0.0,
        "status": DisruptionStatus.active, "delta_days": 25,
        "source_note": "Carrier BAF/fuel-surcharge notice",
        "description": "A run-up in crude oil prices has pushed carriers to raise bunker (and jet fuel) surcharges across the board.",
        "routes": [
            "china_west_ocean", "china_seattle_alt", "china_air", "china_panama", "china_houston_alt",
            "vietnam_west", "vietnam_la_alt", "vietnam_haiphong_alt",
            "south_korea_west", "south_korea_incheon_alt",
            "india_suez", "india_cape_alt",
            "germany_east", "germany_baltimore_alt", "netherlands_east", "italy_east",
            "germany_rotterdam_alt", "italy_hamburg_alt",
            "brazil_east", "brazil_miami_alt", "brazil_neworleans_alt", "brazil_panama_west", "chile_west",
            "chile_panama_houston", "italy_panama_west", "south_korea_panama_miami",
        ],
    },
    {
        "category": DisruptionCategory.currency_fluctuation, "title": "Brazilian Real Volatility",
        "region": "Brazil — BRL/USD exchange rate", "severity": 0.3,
        "cost_impact_pct": 0.04, "delay_impact_days": 0, "reliability_impact": 0.0,
        "status": DisruptionStatus.active, "delta_days": 18,
        "source_note": "Treasury FX risk note",
        "description": "Recent swings in the real against the dollar are adding a hedging premium to Brazil-origin freight quotes.",
        "routes": ["brazil_east", "brazil_miami_alt", "brazil_neworleans_alt", "brazil_panama_west"],
    },
    {
        "category": DisruptionCategory.severe_weather, "title": "Atlantic Hurricane Season Advisory",
        "region": "US Gulf & East Coast ports", "severity": 0.4,
        "cost_impact_pct": 0.0, "delay_impact_days": 3, "reliability_impact": 0.07,
        "status": DisruptionStatus.monitoring, "delta_days": 8,
        "source_note": "NOAA seasonal outlook",
        "description": "Storm activity is intermittently closing East Coast and Gulf terminals and adding schedule risk to inbound vessels.",
        "routes": ["germany_east", "netherlands_east", "italy_east", "brazil_east", "india_suez", "china_houston_alt", "brazil_neworleans_alt"],
    },
    {
        "category": DisruptionCategory.customs_fee, "title": "US Customs Processing Fee Increase",
        "region": "US Customs & Border Protection", "severity": 0.2,
        "cost_impact_pct": 0.02, "delay_impact_days": 0, "reliability_impact": 0.0,
        "status": DisruptionStatus.active, "delta_days": 60,
        "source_note": "CBP Merchandise Processing Fee update",
        "description": "An across-the-board increase to the Merchandise Processing Fee on formal entries.",
        "routes": [
            "china_west_ocean", "china_seattle_alt", "china_air", "china_panama", "china_houston_alt",
            "vietnam_west", "vietnam_la_alt", "vietnam_haiphong_alt",
            "south_korea_west", "south_korea_incheon_alt",
            "india_suez", "india_cape_alt",
            "germany_east", "germany_baltimore_alt", "netherlands_east", "italy_east",
            "germany_rotterdam_alt", "italy_hamburg_alt",
            "brazil_east", "brazil_miami_alt", "brazil_neworleans_alt", "brazil_panama_west", "chile_west",
            "chile_panama_houston", "italy_panama_west", "south_korea_panama_miami",
        ],
    },
    {
        "category": DisruptionCategory.port_strike, "title": "Port of Busan Dockworkers Strike (Resolved)",
        "region": "Port of Busan, South Korea", "severity": 0.5,
        "cost_impact_pct": 0.05, "delay_impact_days": 3, "reliability_impact": 0.05,
        "status": DisruptionStatus.resolved, "delta_days": 60, "resolved_delta_days": 20,
        "source_note": "Dockworkers' union strike notice (settled)",
        "description": "A wage-dispute strike closed terminal gates for several days before a contract settlement was reached.",
        "routes": ["south_korea_west"],
    },
]


def reset_schema(engine):
    """Wipe every table before reseeding. `Base.metadata.drop_all()` drops
    tables one at a time in an order it computes from the *current*
    SQLAlchemy models — if the live database has a leftover constraint from
    an older version of the schema (a renamed/removed model, a column that
    used to have a FK), that order can be wrong and drop_all fails with
    "DependentObjectsStillExist". Dropping and recreating the whole `public`
    schema sidesteps that entirely: everything in it goes, regardless of
    what the current models do or don't know about. Safe for a dev/seed
    database only — never do this against anything with data worth keeping.
    """
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
        else:
            Base.metadata.drop_all(bind=conn)


def seed():
    reset_schema(engine)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        warehouses = [
            Warehouse(name="Main Distribution Center", location="Columbus, OH", latitude=39.96, longitude=-82.99),
            Warehouse(name="West Coast Hub", location="Reno, NV", latitude=39.53, longitude=-119.81),
            Warehouse(name="Austin, TX", location="Austin, TX", latitude=30.27, longitude=-97.74),
            Warehouse(name="Columbia, SC", location="Columbia, SC", latitude=34.00, longitude=-81.03),
        ]
        db.add_all(warehouses)
        db.flush()
        warehouses_by_name_seed = {w.name: w for w in warehouses}
        original_warehouses = [warehouses_by_name_seed["Main Distribution Center"], warehouses_by_name_seed["West Coast Hub"]]

        vendors = []
        for name in VENDOR_NAMES:
            v = Vendor(
                name=name,
                contact_email=fake.company_email(),
                lead_time_days=random.choice([3, 5, 7, 10, 14]),
                reliability_score=round(random.uniform(0.75, 0.99), 2),
            )
            vendors.append(v)
        for name, country, region in OVERSEAS_VENDORS:
            v = Vendor(
                name=name,
                contact_email=fake.company_email(),
                # Overseas lead time is the factory-ready time; the ocean
                # transit itself is accounted for separately by the
                # shipping route the logistics agent books.
                lead_time_days=random.choice([5, 7, 10]),
                reliability_score=round(random.uniform(0.75, 0.97), 2),
                origin_country=country,
                origin_region=region,
            )
            vendors.append(v)
        db.add_all(vendors)
        db.flush()
        # Domestic vendors are exactly the first len(VENDOR_NAMES) entries,
        # since OVERSEAS_VENDORS are appended after them above.
        domestic_vendors = vendors[:len(VENDOR_NAMES)]
        vendors_by_name = {v.name: v for v in vendors}
        # The new product line can only be sourced from a vendor whose
        # region actually has a shipping lane into ITS warehouse (see the
        # new INTERNATIONAL_ROUTES entries above) — otherwise the agent
        # would draft a PO it can never ship, the same "no candidate
        # shipping routes" dead end fixed earlier for the original two
        # warehouses. Austin, TX only has Asia (China) and South America
        # (Chile) lanes; Columbia, SC only has Europe (Germany) and Asia
        # (Vietnam) lanes — every domestic vendor can ship to any warehouse
        # on a plain truck route, so they're always included too.
        warehouse_vendor_pools = {
            "Austin, TX": domestic_vendors + [vendors_by_name["Shenzhen Precision Components"], vendors_by_name["Andes Materials S.A."]],
            "Columbia, SC": domestic_vendors + [vendors_by_name["EuroTech Fasteners GmbH"], vendors_by_name["Hanoi Textile & Hardware Co."]],
        }

        products = []
        product_warehouse_names = {}  # product name -> warehouse name, for the new single-warehouse product line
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
        for name, category, warehouse_name, cost_min, cost_max in NEW_PRODUCT_TEMPLATES:
            unit_cost = round(random.uniform(cost_min, cost_max), 2)
            product = Product(
                sku=f"SKU-{fake.unique.random_number(digits=5)}",
                name=name,
                category=category,
                unit_cost=unit_cost,
                unit_price=round(unit_cost * random.uniform(1.3, 1.9), 2),
                preferred_vendor_id=random.choice(warehouse_vendor_pools[warehouse_name]).id,
            )
            products.append(product)
            product_warehouse_names[name] = warehouse_name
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
            wh_name = product_warehouse_names.get(product.name)
            vendor_pool = warehouse_vendor_pools[wh_name] if wh_name else vendors
            candidate_vendors = random.sample(vendor_pool, k=random.choice([2, 3]))
            if product.preferred_vendor_id and product.preferred_vendor_id not in [v.id for v in candidate_vendors]:
                candidate_vendors[0] = next(v for v in vendor_pool if v.id == product.preferred_vendor_id)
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

        # --- Shipping routes: domestic lanes into each warehouse, plus
        # end-to-end international lanes out of Asia, Europe & South
        # America (each with its own leg-by-leg journey) ---
        for warehouse in warehouses:
            for origin, carrier, distance_km, cost, avg_transit_days, reliability in ROUTE_TEMPLATES.get(warehouse.name, []):
                db.add(ShippingRoute(
                    origin=origin,
                    origin_country="United States",
                    origin_region="North America",
                    destination=warehouse.name,
                    carrier=carrier,
                    mode="truck",
                    distance_km=distance_km,
                    cost=cost,
                    avg_transit_days=avg_transit_days,
                    reliability_score=reliability,
                ))
        db.commit()

        print("Computing ocean-leg geometry (real, land-avoiding sea paths)...")
        ocean_geometry = compute_ocean_leg_geometry(INTERNATIONAL_ROUTES)

        routes_by_key = {}
        for spec in INTERNATIONAL_ROUTES:
            # Ocean legs' duration gets replaced with a distance-derived
            # figure when the geometry computation succeeded for that leg,
            # so the route's total transit time (and the per-leg timeline
            # shown on the frontend) reflects the real sea distance instead
            # of a hand-authored guess. Non-ocean legs are untouched.
            leg_days = [l["days"] for l in spec["legs"]]
            ocean_distance_nm = 0.0
            leg_geo = {}
            for i, l in enumerate(spec["legs"]):
                if l["type"] != RouteLegType.ocean:
                    continue
                geo = ocean_geometry.get(f"{spec['key']}::{i}")
                if not geo:
                    continue
                leg_geo[i] = geo
                leg_days[i] = round(geo["distance_nm"] / (OCEAN_SPEED_KNOTS * 24), 1)
                ocean_distance_nm += geo["distance_nm"]

            if ocean_distance_nm > 0:
                ocean_cost = round(ocean_distance_nm * OCEAN_RATE_PER_NM, 2)
                route_cost = round(OCEAN_HANDLING_FEE + ocean_cost, 2)
                route_transit_days = round(sum(leg_days), 1)
            else:
                ocean_cost = None
                route_cost = spec["cost"]
                route_transit_days = spec["avg_transit_days"]

            route = ShippingRoute(
                origin=spec["origin"],
                origin_country=spec["origin_country"],
                origin_region=spec["origin_region"],
                destination=spec["destination"],
                carrier=spec["carrier"],
                mode=spec["mode"],
                distance_km=spec["distance_km"],
                cost=route_cost,
                avg_transit_days=route_transit_days,
                reliability_score=spec["reliability_score"],
                ocean_distance_nm=ocean_distance_nm or None,
                ocean_cost=ocean_cost,
            )
            db.add(route)
            db.flush()
            for i, l in enumerate(spec["legs"]):
                geo = leg_geo.get(i)
                db.add(RouteLeg(
                    route_id=route.id,
                    sequence=i,
                    leg_type=l["type"],
                    location=l["location"],
                    country=l["country"],
                    description=l["description"],
                    duration_days=leg_days[i],
                    latitude=l["lat"],
                    longitude=l["lng"],
                    alt_mode=l["alt_mode"],
                    alt_duration_days=l["alt_days"],
                    distance_nm=geo["distance_nm"] if geo else None,
                    waypoints=geo["waypoints"] if geo else None,
                ))
            routes_by_key[spec["key"]] = route
        db.commit()

        # --- Disruption events, linked to the international lanes they affect ---
        now = datetime.utcnow()
        for spec in DISRUPTIONS:
            event = DisruptionEvent(
                category=spec["category"],
                title=spec["title"],
                description=spec["description"],
                region=spec["region"],
                status=spec["status"],
                severity=spec["severity"],
                cost_impact_pct=spec["cost_impact_pct"],
                delay_impact_days=spec["delay_impact_days"],
                reliability_impact=spec["reliability_impact"],
                source_note=spec["source_note"],
                started_at=now - timedelta(days=spec["delta_days"]),
                resolved_at=(now - timedelta(days=spec["resolved_delta_days"])) if "resolved_delta_days" in spec else None,
            )
            db.add(event)
            db.flush()
            for key in spec["routes"]:
                route = routes_by_key.get(key)
                if route:
                    db.add(RouteDisruption(route_id=route.id, disruption_id=event.id))
        db.commit()

        # --- Inventory: make ~40% of products low-stock on purpose. Each
        # product normally gets ONE inventory item (and so lives at exactly
        # one warehouse): the original catalog round-robins across the two
        # original warehouses as before, the newer product line goes
        # straight to its designated warehouse (Austin or Columbia). The
        # dual-warehouse product gets a SECOND inventory item at the other
        # original warehouse, so it's genuinely stocked in two places —
        # that's what lets the per-warehouse order-volume numbers on the
        # Trends page actually differ by location for it. ---
        inventory_items = []  # (product, warehouse, item) — used below to build per-location demand history
        rr_idx = 0
        for i, product in enumerate(products):
            warehouse_name = product_warehouse_names.get(product.name)
            if warehouse_name:
                warehouse = warehouses_by_name_seed[warehouse_name]
            else:
                warehouse = original_warehouses[rr_idx % len(original_warehouses)]
                rr_idx += 1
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
            inventory_items.append((product, warehouse, item))

            if product.name == DUAL_WAREHOUSE_PRODUCT_NAME:
                other_warehouse = next(w for w in original_warehouses if w.id != warehouse.id)
                reorder_point2 = random.randint(15, 60)
                reorder_qty2 = random.randint(80, 300)
                qty_on_hand2 = random.randint(reorder_point2 + 20, reorder_point2 + 400)
                item2 = InventoryItem(
                    product_id=product.id,
                    warehouse_id=other_warehouse.id,
                    qty_on_hand=qty_on_hand2,
                    qty_reserved=random.randint(0, min(10, qty_on_hand2)),
                    reorder_point=reorder_point2,
                    reorder_qty=reorder_qty2,
                )
                db.add(item2)
                inventory_items.append((product, other_warehouse, item2))
        db.commit()

        # --- 90 days of demand history, per inventory item (i.e. per
        # product/warehouse pair) rather than per product, with mild trend +
        # noise — so a product stocked at two warehouses gets independent
        # demand history (and a warehouse_id) at each one. ---
        today = date.today()
        for product, warehouse, item in inventory_items:
            base_rate = random.uniform(0.5, 8)
            trend = random.uniform(-0.01, 0.02)
            for d in range(90, 0, -1):
                day = today - timedelta(days=d)
                rate = max(base_rate * (1 + trend * (90 - d)), 0)
                qty = max(int(random.gauss(rate, rate * 0.4 + 0.3)), 0)
                db.add(DemandRecord(product_id=product.id, warehouse_id=warehouse.id, record_date=day, qty_sold=qty))
        db.commit()

        # --- A couple of pre-existing purchase orders ---
        vendor_a, vendor_b = vendors[0], vendors[1]
        po1 = PurchaseOrder(
            vendor_id=vendor_a.id, status=POStatus.sent,
            order_date=today, expected_date=today + timedelta(days=4), created_by="user",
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
        leg_count = db.query(RouteLeg).count()
        disruption_count = db.query(DisruptionEvent).count()
        print(f"Seeded {len(vendors)} vendors, {len(products)} products, "
              f"{len(warehouses)} warehouses, {vendor_product_count} vendor sourcing options, "
              f"{route_count} candidate shipping routes ({leg_count} route legs across "
              f"{len(INTERNATIONAL_ROUTES)} international lanes), {disruption_count} disruption events, "
              f"90 days of demand history, 1 open PO, and 3 shipments.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
