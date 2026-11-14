"""Seed-time real ocean-routing geometry.

Computes a real, shipping-lane-aware sea path (and its distance in
nautical miles) for every contiguous run of `ocean` legs in each
international route spec in seed.py's INTERNATIONAL_ROUTES, using the
`searoute` package's maritime-network pathfinder — instead of the single
straight-line "midpoint" each ocean leg used to be plotted as.

This supersedes the earlier Node.js (@arcnautical/maritime-routing)
subprocess that used to live under backend/scripts/ocean_routing/.
searoute is pure Python and runs in-process (no Node toolchain / subprocess
needed), and its maritime-network graph is built from real shipping lanes
rather than a land/water avoidance grid — the old grid-based A* search
would occasionally return a technically-all-water but unrealistic path
(e.g. looping up through the Bering Strait/Arctic for a long trans-Pacific
crossing) since nothing in a plain "avoid land" search tells it that isn't
a route a container ship would ever take.

Multiple consecutive `ocean` legs within one route spec (e.g. an "Indian
Ocean crossing" -> "Cape of Good Hope passage" -> "South Atlantic
crossing" sequence that together bypass the Suez Canal) are computed as
ONE combined routing request end-to-end, not one request per leg —
computing each leg independently previously produced 2-3 separately-
shortest-pathed segments that didn't connect smoothly and could visibly
double back on / overlap each other near their shared endpoint. The
combined path's full distance/waypoints are attached to the FIRST leg of
the run; the other legs in that run keep their own label/location and
lat-lng (still shown as a map marker/popup) but contribute no separate
distance or waypoints of their own, since their stretch of the journey is
already included in the first leg's combined path — see seed.py's
consumption of this module's output for how leg duration is apportioned
accordingly (the run's full transit time on the first leg, zero on the
rest, so it isn't double-counted).
"""
from __future__ import annotations

import math

try:
    import searoute as sr
except ImportError:  # pragma: no cover - handled by caller's fallback
    sr = None

try:
    from global_land_mask import globe as _land_globe
except ImportError:  # pragma: no cover - handled by _trim_land_approach
    _land_globe = None

from app.models.entities import RouteLegType

# A computed path is kept only if it stays within reason of what a real
# shipping lane would do. searoute's maritime-network graph is far less
# prone to the old grid-search's polar-detour bug, but this defensive
# check costs nothing and guards against the same class of problem from
# any future network data, edge-case endpoint pair, or library update.
MAX_LAT_EXCURSION_DEG = 35  # beyond the higher of the two endpoint latitudes
MAX_LAT_ABS_DEG = 60  # hard ceiling regardless of endpoints
MAX_DISTANCE_RATIO = 2.5  # vs. great-circle endpoint distance
MAX_WAYPOINTS = 120  # downsample cap — plenty for a map polyline

# searoute's maritime network approximates the final stretch into a
# river-mouth port (New Orleans, Houston, Hamburg, Rotterdam, Santos, ...)
# or the Panama Canal with a straight edge from its nearest graph node to
# the exact coordinate we asked for — and that edge occasionally clips a
# sliver of coastline, a barrier island, or marshland that a land mask
# flags as land, almost always right at one end of the path, never in the
# open-ocean middle of it. These tolerances let `_trim_land_approach`
# trim that harbor-approach artifact off the ends without discarding the
# real open-water crossing, while still rejecting anything that looks like
# a genuine mid-ocean land crossing.
MAX_INTERIOR_LAND_RUN = 2  # consecutive interior land points tolerated (e.g. brushing a tiny island)
MAX_INTERIOR_LAND_FRAC = 0.05  # share of the (post-trim) interior allowed to be land

# A canal transit is represented in route specs as a single leg/point (one
# marker, one "Canal transit" label) for simplicity — but a canal's two
# real sea-level mouths can be tens of km apart and on opposite sides of a
# narrow isthmus. Using that single blended point as the `before`/`after`
# endpoint for BOTH of its adjoining ocean runs made each one's straight
# connector line clip a corner of the isthmus it's actually threading
# through (e.g. part of Panama/Costa Rica for the Panama Canal, part of
# the Sinai/Nile delta for the Suez Canal) — this is almost certainly what
# reads as "the route crosses Latin America" / "crosses Saudi Arabia and
# Northern Africa" on the map. These give each known canal's two real
# sea-level entrances; `_sea_endpoint` below picks whichever side is
# actually relevant for a given connection instead of the blended point.
CANAL_APPROACH_COORDS = {
    "Panama Canal": {
        "pacific": (8.95, -79.57),   # Balboa, Pacific entrance
        "atlantic": (9.35, -79.92),  # Cristóbal/Colón, Caribbean entrance
    },
    "Suez Canal": {
        "south": (29.93, 32.57),  # Port Tewfik/Suez, Red Sea entrance
        "north": (31.26, 32.31),  # Port Said, Mediterranean entrance
    },
}

# A handful of major ports sit well inland up a long, winding river/bay
# channel (the real shipping lane genuinely travels through it) rather
# than right on the open coast — their own marker coordinate is the city
# facility itself, dozens to over a hundred km from open water. A straight
# connector line from the open-water ocean path to that inland point
# necessarily cuts across whatever land lies between the two, since there's
# no pathfinding for that short final "connector" stretch (see
# compute_ocean_leg_geometry below). These give each one's recognized open-
# water approach point instead — used only for that connector/searoute
# endpoint, never for the leg's own marker or the truck leg that departs
# from the real facility afterward.
PORT_APPROACH_COORDS = {
    "Port of New Orleans, LA": (28.90, -89.40),  # Southwest Pass, Mississippi River mouth
    "Port of Houston, TX": (29.36, -94.72),  # Bolivar Roads, Galveston Bay entrance
}


def _sea_endpoint(leg: dict, other_lat: float, other_lng: float) -> tuple[float, float]:
    """The (lat, lng) to actually use as a searoute endpoint for `leg`,
    given the OTHER endpoint of this connection (`other_lat`/`other_lng`)
    — not necessarily `leg`'s own marker coordinate. For a known canal,
    picks whichever of its two real sea-level mouths is closer to the
    other endpoint (i.e. the correct side for this particular ocean run).
    For a known inland river port, uses its recognized open-water
    approach point instead of the city facility itself. Anything else
    (an ordinary coastal port, or a leg with no override) falls through
    to the leg's own point unchanged.
    """
    sides = CANAL_APPROACH_COORDS.get(leg.get("location"))
    if sides:
        return min(sides.values(), key=lambda c: (c[0] - other_lat) ** 2 + (c[1] - other_lng) ** 2)
    override = PORT_APPROACH_COORDS.get(leg.get("location"))
    if override:
        return override
    return leg["lat"], leg["lng"]


def _haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return r_nm * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _is_plausible(coords, start_lat, start_lng, end_lat, end_lng, distance_nm) -> bool:
    endpoint_max_lat = max(abs(start_lat), abs(end_lat))
    for lng, lat in coords:
        if abs(lat) > MAX_LAT_ABS_DEG:
            return False
        if abs(lat) > endpoint_max_lat + MAX_LAT_EXCURSION_DEG:
            return False
    great_circle_nm = _haversine_nm(start_lat, start_lng, end_lat, end_lng)
    if great_circle_nm > 0 and distance_nm > great_circle_nm * MAX_DISTANCE_RATIO:
        return False
    return True


def _trim_land_approach(coords):
    """Trim a harbor/canal-approach land artifact off the ends of a computed
    path (see the module-level comment above MAX_INTERIOR_LAND_RUN for why
    this happens), without discarding a real open-water crossing over it.

    Returns the (possibly shortened) coords list with any leading/trailing
    run of land-flagged points removed; `coords` unchanged if none of it is
    over land; or None if the path should be discarded outright — either
    nothing but land is left, or land remains in the interior beyond the
    small tolerance above, which means this isn't a harbor-approach
    artifact but a genuine land crossing. Also returns `coords` unchanged
    (no check performed) if `global_land_mask` isn't installed, matching
    `searoute` itself: an optional dependency never blocks seeding, it just
    means this particular safety net is skipped.
    """
    if _land_globe is None or not coords:
        return coords

    def is_land(lng, lat):
        lng2 = ((lng + 180) % 360) - 180  # searoute can return unwrapped longitudes past ±180
        return bool(_land_globe.is_land(lat, lng2))

    flags = [is_land(lng, lat) for lng, lat in coords]
    if not any(flags):
        return coords

    n = len(flags)
    start = 0
    while start < n and flags[start]:
        start += 1
    end = n - 1
    while end >= start and flags[end]:
        end -= 1
    if start > end:
        return None  # the entire path is over land — nonsense, discard

    interior_coords = coords[start:end + 1]
    interior_flags = flags[start:end + 1]
    interior_land = sum(interior_flags)
    if interior_land:
        longest_run = 0
        run = 0
        for f in interior_flags:
            run = run + 1 if f else 0
            longest_run = max(longest_run, run)
        if longest_run > MAX_INTERIOR_LAND_RUN or interior_land / len(interior_flags) > MAX_INTERIOR_LAND_FRAC:
            return None  # a real stretch of land in the open crossing, not harbor noise
        # A short isolated run (e.g. brushing a tiny mid-ocean island like
        # Bermuda) is tolerated above rather than discarding real geometry
        # over it — but there's no reason to actually draw the line through
        # it when it's just 1-2 points: drop them so the line doesn't touch
        # land at all, which barely changes its shape at this few-point scale.
        return [c for c, f in zip(interior_coords, interior_flags) if not f]

    return interior_coords


def iter_ocean_runs(legs: list[dict]):
    """Yield (run_start_index, run_end_index) — both inclusive — for each
    maximal contiguous run of ocean-type legs in `legs`. seed.py reuses
    this (not just compute_ocean_leg_geometry below) so the "which legs
    belong to the same run" logic lives in exactly one place.
    """
    i = 0
    n = len(legs)
    while i < n:
        if legs[i]["type"] != RouteLegType.ocean:
            i += 1
            continue
        start = i
        while i + 1 < n and legs[i + 1]["type"] == RouteLegType.ocean:
            i += 1
        yield start, i
        i += 1


def compute_ocean_leg_geometry(routes: list[dict]) -> dict[str, dict]:
    """For every contiguous run of `ocean` legs across all international
    route specs, compute one real, shipping-lane-aware sea path spanning
    the whole run, plus its distance in nautical miles. Keyed by
    f"{route_key}::{run_start_leg_index}" — only the first leg of each run
    gets an entry; see the module docstring for why later legs in the same
    run are intentionally left out. A route spec can opt a run into extra
    `searoute` restrictions (e.g. forcing a Cape-of-Good-Hope routing that
    bypasses the Suez Canal) via an "ocean_restrictions" key alongside its
    "legs" key, e.g. `"ocean_restrictions": ["suez"]`.

    Returns {} (and prints a warning) if the `searoute` package isn't
    installed — every caller treats that as "no data", falling back to
    the original hand-authored distance/cost/timing, so a missing
    dependency never breaks seeding.
    """
    if sr is None:
        print("  [ocean-routing] `searoute` package not installed — "
              "keeping hand-authored distances for ocean legs.")
        return {}

    results: dict[str, dict] = {}
    computed = 0
    total = 0
    for spec in routes:
        legs = spec["legs"]
        restrictions = ["northwest"] + list(spec.get("ocean_restrictions", []))
        for start, end in iter_ocean_runs(legs):
            total += 1
            before = legs[start - 1] if start > 0 else legs[start]
            after = legs[end + 1] if end + 1 < len(legs) else legs[end]
            # Use each endpoint's real open-water approach point (the
            # correct canal mouth, or a known river port's bay/delta
            # entrance) rather than its raw marker coordinate — see
            # _sea_endpoint's docstring for why.
            before_lat, before_lng = _sea_endpoint(before, after["lat"], after["lng"])
            after_lat, after_lng = _sea_endpoint(after, before["lat"], before["lng"])
            key = f"{spec['key']}::{start}"
            try:
                route = sr.searoute(
                    [before_lng, before_lat],
                    [after_lng, after_lat],
                    units="naut",
                    restrictions=restrictions,
                )
                coords = route["geometry"]["coordinates"]
                distance_nm = route["properties"]["length"]
                if len(coords) < 2:
                    continue
                if not _is_plausible(coords, before_lat, before_lng, after_lat, after_lng, distance_nm):
                    print(f"  [ocean-routing] path for {key} looked implausible "
                          f"(polar detour or excessive length) — discarding.")
                    continue
                trimmed = _trim_land_approach(coords)
                if trimmed is None:
                    print(f"  [ocean-routing] path for {key} crosses land beyond a harbor/canal "
                          f"approach artifact — discarding.")
                    continue
                if len(trimmed) < len(coords):
                    print(f"  [ocean-routing] trimmed {len(coords) - len(trimmed)} land-flagged "
                          f"harbor/canal-approach waypoint(s) off {key}.")
                coords = trimmed
                if len(coords) < 2:
                    continue
                sampled = coords
                if len(coords) > MAX_WAYPOINTS:
                    step = (len(coords) - 1) / (MAX_WAYPOINTS - 1)
                    sampled = [coords[round(i * step)] for i in range(MAX_WAYPOINTS)]
                results[key] = {
                    "distance_nm": round(distance_nm),
                    "waypoints": [{"lat": lat, "lng": lng} for lng, lat in sampled],
                }
                computed += 1
            except Exception as exc:  # noqa: BLE001
                print(f"  [ocean-routing] computation failed for {key} ({exc}) — keeping hand-authored distance.")

    print(f"  [ocean-routing] computed {computed} / {total} ocean-leg-run path(s).")
    return results
