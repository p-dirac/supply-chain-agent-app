// Seed-time helper for backend/app/db/seed.py.
//
// Computes a real, land-avoiding sea path (and its distance in nautical
// miles) for every `ocean` leg of every international shipping route,
// using @arcnautical/maritime-routing's A* ocean-grid pathfinder — instead
// of the single straight-line "midpoint" each ocean leg used to be plotted
// as. seed.py calls this once per seed run and feeds the result back into
// each RouteLeg's distance_nm/waypoints and the route's ocean-distance-
// based cost.
//
// Usage: node compute_ocean_legs.mjs <input.json> <output.json>
//
// input.json:  [{ "key": "<route_key>::<leg_index>",
//                 "startLat": .., "startLng": .., "endLat": .., "endLng": .. }, ...]
// output.json: { "<key>": { "distance_nm": .., "waypoints": [{"lat":..,"lng":..}, ...] },
//                "<key>": null   // if that one leg's path couldn't be computed
//              }
import { readFileSync, writeFileSync } from "node:fs";
import { findOceanPath, haversineDistanceNm } from "@arcnautical/maritime-routing";

const [, , inputPath, outputPath] = process.argv;
if (!inputPath || !outputPath) {
  console.error("Usage: node compute_ocean_legs.mjs <input.json> <output.json>");
  process.exit(1);
}

const requests = JSON.parse(readFileSync(inputPath, "utf8"));
const results = {};

for (const req of requests) {
  try {
    // findOceanPath(lat1, lon1, lat2, lon2) -> [lon, lat][] (GeoJSON order),
    // guaranteed to never cross land. Summing haversine distance along the
    // path (rather than a straight line) reflects the real routing around
    // coastlines/chokepoints, not just great-circle distance.
    const path = findOceanPath(req.startLat, req.startLng, req.endLat, req.endLng);
    if (!path || path.length < 2) {
      results[req.key] = null;
      continue;
    }
    let distanceNm = 0;
    for (let i = 1; i < path.length; i++) {
      const [lon1, lat1] = path[i - 1];
      const [lon2, lat2] = path[i];
      distanceNm += haversineDistanceNm(lat1, lon1, lat2, lon2);
    }
    // The raw ocean-grid path can have 1000+ points, which is far more
    // detail than a map polyline needs (and bloats the API response) — the
    // *distance* above is computed from the full path, but the stored
    // waypoints are downsampled to a map-friendly count while always
    // keeping the first and last point.
    const MAX_WAYPOINTS = 120;
    let sampled = path;
    if (path.length > MAX_WAYPOINTS) {
      const step = (path.length - 1) / (MAX_WAYPOINTS - 1);
      sampled = Array.from({ length: MAX_WAYPOINTS }, (_, i) => path[Math.round(i * step)]);
    }
    results[req.key] = {
      distance_nm: Math.round(distanceNm),
      waypoints: sampled.map(([lon, lat]) => ({ lat, lng: lon })),
    };
  } catch (err) {
    console.error(`ocean path failed for ${req.key}: ${err?.message || err}`);
    results[req.key] = null;
  }
}

writeFileSync(outputPath, JSON.stringify(results));
