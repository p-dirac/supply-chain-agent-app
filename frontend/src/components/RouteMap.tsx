import { useEffect, useMemo, type CSSProperties } from "react";
import { MapContainer, TileLayer, Polyline, CircleMarker, Popup, Tooltip, useMap } from "react-leaflet";
import "leaflet/dist/leaflet.css";
import type { RouteLegOut } from "../types/api";

function humanize(s: string | null | undefined): string {
  return (s || "").replace(/_/g, " ");
}

// ISO 3166-1 alpha-3 codes for the countries actually used as a route
// origin/destination in this app. Falls back to the first 3 letters
// uppercased for anything not listed, rather than showing nothing.
const COUNTRY_ALPHA3: Record<string, string> = {
  "China": "CHN", "Vietnam": "VNM", "South Korea": "KOR", "India": "IND",
  "Germany": "DEU", "Netherlands": "NLD", "Italy": "ITA",
  "Brazil": "BRA", "Chile": "CHL", "United States": "USA",
};

function alpha3(country: string | null | undefined): string | null {
  if (!country) return null;
  return COUNTRY_ALPHA3[country] || country.slice(0, 3).toUpperCase();
}

// Base map tiles. Plain OpenStreetMap raster tiles bake country-name labels
// directly into the tile images at each country's own fixed label anchor
// point — there's no Leaflet-side control over them, and whether one shows
// up for a given route just depends on whether that anchor happens to fall
// inside the auto-fitted view (which is why, e.g., European country names
// often show up here while an Asian country's doesn't, for the exact same
// kind of route). That collides with our own country-code pills
// (COUNTRY_ALPHA3 above), so when a CARTO API key is configured
// (VITE_CARTO_API_KEY — see .env.example; carto.com/basemaps, free, no
// signup cost for non-commercial use) we switch to CARTO's Voyager
// "no labels" style instead: same colorful look as the OSM tiles we had,
// just with all text labels stripped out of the basemap itself, so our
// pills are the only labels on the map anywhere. Without a key configured,
// this falls back to the plain OSM tiles (with their baked-in labels) so
// the map still works out of the box.
const CARTO_KEY: string = import.meta.env.VITE_CARTO_API_KEY || "";
const TILE_LAYER = CARTO_KEY
  ? {
      url: `https://{s}.basemaps.cartocdn.com/rastertiles/voyager_nolabels/{z}/{x}/{y}{r}.png?key=${CARTO_KEY}`,
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors, ' +
        '&copy; <a href="https://carto.com/attributions">CARTO</a>',
    }
  : {
      url: "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    };

interface LatLng {
  lat: number;
  lng: number;
}

export interface DestCoord extends LatLng {
  name: string;
}

// Leaflet draws polylines as straight lat/lng interpolation, not geodesics —
// a trans-Pacific lane (e.g. Shanghai 121E -> Long Beach -118W) would
// otherwise get drawn "the long way" through Europe and Africa, since
// -118 < 121 numerically. This keeps each successive point within 180° of
// the last by shifting longitude in ±360° steps, so the line always takes
// the short way around, matching the ocean it's actually crossing.
function unwrapPath(points: LatLng[]): [number, number][] {
  const out: [number, number][] = [];
  let prevLng: number | null = null;
  let offset = 0;
  for (const p of points) {
    let lng = p.lng + offset;
    if (prevLng !== null) {
      while (lng - prevLng > 180) { offset -= 360; lng -= 360; }
      while (lng - prevLng < -180) { offset += 360; lng += 360; }
    }
    out.push([p.lat, lng]);
    prevLng = lng;
  }
  return out;
}

function routeToPath(legs: RouteLegOut[] | null | undefined, destCoord: DestCoord | null | undefined): [number, number][] {
  const pts: LatLng[] = [];
  const arr = legs || [];
  for (let i = 0; i < arr.length; i++) {
    const l = arr[i];
    // An ocean leg's own lat/lng is just a representative point — when a
    // real, shipping-lane-aware sea path was computed for it (see
    // backend/app/db/ocean_routing.py), route through that instead of
    // jumping straight from the departure point to the arrival point.
    if (l.leg_type === "ocean" && Array.isArray(l.waypoints) && l.waypoints.length > 0) {
      for (const wp of l.waypoints as Array<{ lat: number; lng: number }>) pts.push({ lat: wp.lat, lng: wp.lng });
    } else if (l.leg_type === "ocean" && arr[i - 1]?.leg_type === "ocean") {
      // A run of several consecutive ocean legs is computed as ONE
      // combined path, attached to the run's first leg; this leg is a
      // later member of that same run, so its stretch of the journey is
      // already included above — inserting its own representative point
      // here would jump backward from wherever the combined path ended.
      continue;
    } else if (
      l.leg_type === "canal" &&
      arr[i - 1]?.leg_type === "ocean" && Array.isArray(arr[i - 1]?.waypoints) && (arr[i - 1].waypoints?.length ?? 0) > 0 &&
      arr[i + 1]?.leg_type === "ocean" && Array.isArray(arr[i + 1]?.waypoints) && (arr[i + 1].waypoints?.length ?? 0) > 0
    ) {
      // A canal transit is stored as one marker point roughly midway
      // between its two real sea-level mouths (the backend's ocean-leg
      // geometry now aims each adjoining ocean run's own waypoints at the
      // CORRECT mouth for that side — see _sea_endpoint in
      // ocean_routing.py) — so when both neighbors are ocean legs with
      // their own computed waypoints already ending/starting right next
      // to the real mouths, inserting this single blended point between
      // them would zigzag through the isthmus/delta twice rather than
      // once. Skip it from the drawn line (it's still shown as its own
      // marker/popup, unaffected — see the separate leg iteration below).
      continue;
    } else if (l.latitude != null && l.longitude != null) {
      pts.push({ lat: l.latitude, lng: l.longitude });
    }
  }
  if (destCoord) pts.push({ lat: destCoord.lat, lng: destCoord.lng });
  return unwrapPath(pts);
}

function FitBounds({ points }: { points: [number, number][] }) {
  const map = useMap();
  useEffect(() => {
    if (points.length > 0) {
      map.fitBounds(points, { padding: [28, 28], maxZoom: 5 });
    }
  }, [points, map]);
  return null;
}

const dotStyle = (color: string): CSSProperties => ({
  display: "inline-block", width: 9, height: 9, borderRadius: "50%",
  background: color, marginRight: 5,
});

// Thickness (in px) of the drawn route line on the map. Tweak this to make
// the line thicker/thinner.
const ROUTE_LINE_WEIGHT = 1;

export interface RouteMapProps {
  primaryLegs: RouteLegOut[] | null | undefined;
  destCoord: DestCoord | null | undefined;
  disruptedLegIds?: Set<number>;
  originCountry?: string | null;
  destCountry?: string;
}

/**
 * Plots the scheduled route only (solid blue line, one marker per leg —
 * red for any leg an active disruption on this route plausibly affects).
 * Alternate candidate lanes aren't drawn here — into the same destination
 * they usually retrace most of the same path, so a second line just
 * overlaps the first rather than adding anything; the alternates are
 * listed as text alongside the map instead.
 */
export default function RouteMap({
  primaryLegs,
  destCoord,
  disruptedLegIds,
  originCountry,
  destCountry = "United States",
}: RouteMapProps) {
  // The destination marker must sit at the SAME (possibly longitude-shifted)
  // point as the path's last point, not at destCoord's raw, un-shifted
  // lng — otherwise, on a route whose unwrapping shifted by +/-360°, the
  // marker renders far outside the map's fitted bounds and never appears.
  const primaryPath = useMemo(() => routeToPath(primaryLegs, destCoord), [primaryLegs, destCoord]);
  const destPoint = destCoord && primaryPath.length > 0 ? primaryPath[primaryPath.length - 1] : null;
  const originLeg = (primaryLegs || []).find((l) => l.latitude != null && l.longitude != null);
  const originCode = alpha3(originCountry);
  const destCode = alpha3(destCountry);

  if (primaryPath.length === 0) {
    return (
      <div style={{ fontSize: 13, color: "var(--text-dim)" }}>
        No geographic leg detail on file for this lane — map unavailable.
      </div>
    );
  }

  return (
    <div>
      <div style={{ height: 380, borderRadius: 10, overflow: "hidden", border: "1px solid var(--panel-border)" }}>
        <MapContainer
          center={primaryPath[0]}
          zoom={2}
          style={{ height: "100%", width: "100%" }}
          scrollWheelZoom={false}
        >
          <TileLayer attribution={TILE_LAYER.attribution} url={TILE_LAYER.url} />
          <FitBounds points={primaryPath} />

          <Polyline positions={primaryPath} pathOptions={{ color: "#2563eb", weight: ROUTE_LINE_WEIGHT, opacity: 0.95 }} />

          {(primaryLegs || []).filter((l) => l.latitude != null && l.longitude != null).map((l) => {
            const disrupted = disruptedLegIds?.has(l.id);
            const color = disrupted ? "#c0291e" : "#2563eb";
            const isOrigin = l.id === originLeg?.id;
            return (
              <CircleMarker
                key={l.id}
                center={[l.latitude as number, l.longitude as number]}
                radius={disrupted ? 2 : 2}
                pathOptions={{ color, fillColor: color, fillOpacity: 0.9, weight: 1 }}
              >
                {isOrigin && originCode && (
                  <Tooltip permanent direction="top" offset={[0, -6]} className="route-map-country-label">
                    {originCode}
                  </Tooltip>
                )}
                <Popup>
                  <strong>{humanize(l.leg_type)}</strong><br />
                  {l.location}{l.country ? ` (${l.country})` : ""}<br />
                  {l.description}<br />
                  ~{l.duration_days}d
                  {l.distance_nm != null && <> · {l.distance_nm.toLocaleString()} nm</>}
                  {l.alt_mode && <><br /><em>Alt mode: {l.alt_mode} (~{l.alt_duration_days}d)</em></>}
                  {disrupted && <><br /><span style={{ color: "#c0291e" }}>Affected by an active disruption</span></>}
                </Popup>
              </CircleMarker>
            );
          })}

          {destPoint && (
            <CircleMarker
              center={destPoint}
              radius={2}
              pathOptions={{ color: "#15803d", fillColor: "#15803d", fillOpacity: 1, weight: 1 }}
            >
              {destCode && (
                <Tooltip permanent direction="top" offset={[0, -6]} className="route-map-country-label">
                  {destCode}
                </Tooltip>
              )}
              <Popup><strong>{destCoord?.name}</strong> (destination warehouse)</Popup>
            </CircleMarker>
          )}
        </MapContainer>
      </div>
      <div style={{ fontSize: 11, color: "var(--text-dim)", marginTop: 8, display: "flex", gap: 16, flexWrap: "wrap" }}>
        <span><span style={dotStyle("#2563eb")} />Scheduled route</span>
        {disruptedLegIds && disruptedLegIds.size > 0 && <span><span style={dotStyle("#c0291e")} />Disrupted leg</span>}
        <span><span style={dotStyle("#15803d")} />Destination warehouse</span>
      </div>
    </div>
  );
}
