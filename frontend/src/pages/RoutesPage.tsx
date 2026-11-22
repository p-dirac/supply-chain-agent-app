import { Fragment, useEffect, useMemo, useState, type CSSProperties } from "react";
import { api } from "../api/client.ts";
import RouteMap, { type DestCoord } from "../components/RouteMap.tsx";
import type { DisruptionEventOut, RouteCandidateOut, RouteLegOut } from "../types/api";

const REGION_ORDER = ["Asia", "Europe", "South America", "North America"];
const MAX_ALTERNATES = 3;

type LegsState = RouteLegOut[] | "loading" | "error";

// Heuristic: which leg types a given disruption category plausibly hits,
// used only to highlight the right marker(s) on the map / journey list —
// the disruption is already correctly scoped to the route server-side
// (RouteDisruption); this just picks which hop(s) of that route to flag.
const CATEGORY_LEG_TYPES: Record<string, string[]> = {
  tariff: ["customs"],
  trade_war: ["customs"],
  war_conflict: ["ocean", "canal"],
  port_strike: ["port"],
  factory_strike: ["factory_pickup"],
  trucker_strike: ["trucking", "last_mile"],
  container_shortage: ["port"],
  suez_canal: ["canal"],
  panama_canal: ["canal"],
  severe_weather: ["port", "ocean"],
  currency_fluctuation: [],
  port_congestion: ["port"],
  oil_price_spike: ["ocean", "air"],
  customs_fee: ["customs", "port"],
  other: [],
};

// A handful of distinct colors cycled across the 15 disruption categories —
// there are too many categories for the existing 4-variant badge classes,
// so these are applied as inline overrides on the same `.badge` class.
const CATEGORY_COLORS: Record<string, string> = {
  tariff: "#c2680a",
  trade_war: "#b33a9e",
  war_conflict: "#c0291e",
  port_strike: "#b8860b",
  factory_strike: "#b8860b",
  trucker_strike: "#b8860b",
  container_shortage: "#2563eb",
  suez_canal: "#0e7490",
  panama_canal: "#0e7490",
  severe_weather: "#4338ca",
  currency_fluctuation: "#15803d",
  port_congestion: "#2563eb",
  oil_price_spike: "#c0291e",
  customs_fee: "#6b7280",
  other: "#6b7280",
};

function categoryBadgeStyle(category: string): CSSProperties {
  const color = CATEGORY_COLORS[category] || "#6b7280";
  return { background: `${color}22`, color };
}

function humanize(s: string | null | undefined): string {
  return (s || "").replace(/_/g, " ");
}

function impactSummary(d: DisruptionEventOut): string {
  const parts: string[] = [];
  if (d.cost_impact_pct) parts.push(`+${Math.round(d.cost_impact_pct * 100)}% cost`);
  if (d.delay_impact_days) parts.push(`+${d.delay_impact_days}d transit`);
  if (d.reliability_impact) parts.push(`-${Math.round(d.reliability_impact * 100)}% reliability`);
  return parts.length ? parts.join(" · ") : "advisory only";
}

export default function RoutesPage() {
  const [candidates, setCandidates] = useState<RouteCandidateOut[]>([]);
  const [disruptions, setDisruptions] = useState<DisruptionEventOut[]>([]);
  const [warehousesByName, setWarehousesByName] = useState<Record<string, DestCoord>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [regionFilter, setRegionFilter] = useState("all");
  const [expandedRouteId, setExpandedRouteId] = useState<number | null>(null);
  const [legsByRoute, setLegsByRoute] = useState<Record<number, LegsState>>({});

  useEffect(() => {
    load();
  }, []);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const [routes, allDisruptions, warehouses] = await Promise.all([
        api.listRoutes(),
        api.listDisruptions(),
        api.listWarehouses(),
      ]);
      const destinations = [...new Set(routes.map((r) => r.destination))];
      const scoredByDestination = await Promise.all(destinations.map((d) => api.scoredRoutes(d)));
      setCandidates(scoredByDestination.flat());
      setDisruptions(allDisruptions);
      setWarehousesByName(
        Object.fromEntries(
          warehouses
            .filter((w) => w.latitude != null && w.longitude != null)
            .map((w) => [w.name, { lat: w.latitude as number, lng: w.longitude as number, name: w.name }])
        )
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  function fetchLegs(routeId: number) {
    if (legsByRoute[routeId]) return;
    setLegsByRoute((prev) => ({ ...prev, [routeId]: "loading" }));
    api
      .getRoute(routeId)
      .then((r) => setLegsByRoute((prev) => ({ ...prev, [routeId]: r.legs || [] })))
      .catch(() => setLegsByRoute((prev) => ({ ...prev, [routeId]: "error" })));
  }

  function toggleExpand(candidate: RouteCandidateOut) {
    const routeId = candidate.route_id;
    if (expandedRouteId === routeId) {
      setExpandedRouteId(null);
      return;
    }
    setExpandedRouteId(routeId);
    fetchLegs(routeId);
    // Prefetch legs for the best few alternates into the same destination
    // too, so the map can draw them alongside the scheduled route.
    candidates
      .filter((c) => c.destination === candidate.destination && c.route_id !== routeId)
      .sort((a, b) => b.composite_score - a.composite_score)
      .slice(0, MAX_ALTERNATES)
      .forEach((c) => fetchLegs(c.route_id));
  }

  const regions = useMemo(() => {
    const present = new Set(candidates.map((c) => c.origin_region).filter(Boolean));
    return REGION_ORDER.filter((r) => present.has(r));
  }, [candidates]);

  const filtered = useMemo(() => {
    if (regionFilter === "all") return candidates;
    return candidates.filter((c) => c.origin_region === regionFilter);
  }, [candidates, regionFilter]);

  const grouped = useMemo(() => {
    const byRegion: Record<string, RouteCandidateOut[]> = {};
    for (const c of filtered) {
      const region = c.origin_region || "Other";
      if (!byRegion[region]) byRegion[region] = [];
      byRegion[region].push(c);
    }
    for (const region of Object.keys(byRegion)) {
      byRegion[region].sort((a, b) => (a.origin_country?.localeCompare(b.origin_country || "") || 0) || a.cost - b.cost);
    }
    return byRegion;
  }, [filtered]);

  const activeDisruptions = disruptions.filter((d) => d.status !== "resolved");
  const resolvedDisruptions = disruptions.filter((d) => d.status === "resolved");

  return (
    <div>
      <h1>Global Shipping Routes</h1>
      <p className="page-subtitle">
        End-to-end lanes from vendor-manufacturing regions in Asia, Europe, and South America (plus
        domestic US lanes) into each warehouse — the same candidate set, and the same real-world
        complications, the logistics agent weighs when it books a shipment.
      </p>
      {error && <div className="error-banner">{error}</div>}

      <div className="panel">
        <div className="flex-row">
          <h2>Active disruptions ({activeDisruptions.length})</h2>
          <button className="secondary" onClick={load}>Refresh</button>
        </div>
        {activeDisruptions.length === 0 ? (
          <div className="empty-state">No active disruptions on file.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {activeDisruptions.map((d) => (
              <div
                key={d.id}
                style={{
                  border: "1px solid var(--panel-border)", borderRadius: 10, padding: "10px 12px",
                  display: "flex", justifyContent: "space-between", gap: 16, alignItems: "flex-start",
                }}
              >
                <div style={{ flex: 1 }}>
                  <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4 }}>
                    <span className="badge" style={categoryBadgeStyle(d.category)}>{humanize(d.category)}</span>
                    <span className={`badge ${d.status === "active" ? "badge-bad" : "badge-warn"}`}>
                      {humanize(d.status)}
                    </span>
                    <strong style={{ fontSize: 13.5 }}>{d.title}</strong>
                  </div>
                  <div style={{ fontSize: 12.5, color: "var(--text-dim)" }}>{d.region}</div>
                  {d.description && (
                    <div style={{ fontSize: 12.5, marginTop: 4 }}>{d.description}</div>
                  )}
                </div>
                <div style={{ textAlign: "right", fontSize: 12, color: "var(--text-dim)", whiteSpace: "nowrap" }}>
                  {impactSummary(d)}
                  <div style={{ marginTop: 4 }}>{d.affected_route_ids.length} lane(s) affected</div>
                </div>
              </div>
            ))}
          </div>
        )}
        {resolvedDisruptions.length > 0 && (
          <details style={{ marginTop: 12 }}>
            <summary style={{ fontSize: 12.5, color: "var(--text-dim)", cursor: "pointer" }}>
              {resolvedDisruptions.length} resolved disruption(s)
            </summary>
            <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 8 }}>
              {resolvedDisruptions.map((d) => (
                <div key={d.id} style={{ fontSize: 12.5, color: "var(--text-dim)" }}>
                  <span className="badge badge-neutral" style={{ marginRight: 6 }}>{humanize(d.category)}</span>
                  {d.title} — {d.region}
                </div>
              ))}
            </div>
          </details>
        )}
      </div>

      <div className="panel">
        <div className="flex-row">
          <h2>Candidate lanes</h2>
          <select
            value={regionFilter}
            onChange={(e) => setRegionFilter(e.target.value)}
            style={{
              background: "#f5f7fa", border: "1px solid var(--panel-border)", borderRadius: 8,
              padding: "7px 10px", fontSize: 13,
            }}
          >
            <option value="all">All origin regions</option>
            {regions.map((r) => (
              <option key={r} value={r}>{r}</option>
            ))}
          </select>
        </div>

        {loading ? (
          <div className="empty-state">Loading routes…</div>
        ) : filtered.length === 0 ? (
          <div className="empty-state">No candidate routes on file.</div>
        ) : (
          REGION_ORDER.filter((r) => grouped[r]?.length).map((region) => (
            <div key={region} style={{ marginBottom: 18 }}>
              <div style={{ fontSize: 12, fontWeight: 700, textTransform: "uppercase", letterSpacing: 0.4, color: "var(--text-dim)", margin: "4px 0 8px" }}>
                {region}
              </div>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Origin</th><th>Destination</th><th>Carrier</th><th>Mode</th>
                      <th>Cost</th><th>Transit</th><th>Reliability</th><th>Disruptions</th><th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {grouped[region].map((c) => {
                      const expanded = expandedRouteId === c.route_id;
                      const disrupted = c.active_disruptions.length > 0;
                      const legs = legsByRoute[c.route_id];
                      return (
                        <Fragment key={c.route_id}>
                          <tr>
                            <td>{c.origin}{c.origin_country ? `, ${c.origin_country}` : ""}</td>
                            <td>{c.destination}</td>
                            <td>{c.carrier}</td>
                            <td><span className="badge badge-neutral">{c.mode}</span></td>
                            <td>
                              ${c.effective_cost.toFixed(2)}
                              {disrupted && (
                                <span style={{ color: "var(--text-dim)", fontSize: 11 }}> (base ${c.cost.toFixed(2)})</span>
                              )}
                            </td>
                            <td>
                              {c.effective_transit_days}d
                              {disrupted && (
                                <span style={{ color: "var(--text-dim)", fontSize: 11 }}> (base {c.avg_transit_days}d)</span>
                              )}
                            </td>
                            <td>{Math.round(c.effective_reliability_score * 100)}%</td>
                            <td>
                              {disrupted ? (
                                <span className="badge badge-warn">{c.active_disruptions.length} active</span>
                              ) : (
                                <span className="badge badge-ok">clear</span>
                              )}
                            </td>
                            <td>
                              <button className="secondary" onClick={() => toggleExpand(c)}>
                                {expanded ? "Hide" : "Details"}
                              </button>
                            </td>
                          </tr>
                          {expanded && (
                            <tr>
                              <td colSpan={9} style={{ background: "#f5f7fa" }}>
                                <RouteDetail
                                  candidate={c}
                                  legs={legs}
                                  candidates={candidates}
                                  destCoord={warehousesByName[c.destination]}
                                />
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}

interface RouteDetailProps {
  candidate: RouteCandidateOut;
  legs: LegsState | undefined;
  candidates: RouteCandidateOut[];
  destCoord: DestCoord | undefined;
}

function RouteDetail({ candidate: c, legs, candidates, destCoord }: RouteDetailProps) {
  const disruptedLegIds = useMemo(() => {
    const ids = new Set<number>();
    if (!Array.isArray(legs)) return ids;
    for (const d of c.active_disruptions) {
      const types = CATEGORY_LEG_TYPES[d.category] || [];
      if (types.length === 0) continue;
      for (const leg of legs) {
        if (types.includes(leg.leg_type)) ids.add(leg.id);
      }
    }
    return ids;
  }, [legs, c.active_disruptions]);

  // Alternates are scoped to the same origin region as the scheduled lane —
  // a domestic US truck route isn't a real substitute for an international
  // ocean/air shipment, even if it happens to score higher into the same
  // warehouse. Within that scope, a different port in the *same* origin
  // country (e.g. Ningbo vs. Houston-bound Ningbo) ranks ahead of a
  // different country entirely, then by composite score.
  const alternateCandidates = useMemo(
    () =>
      candidates
        .filter((cand) =>
          cand.destination === c.destination &&
          cand.route_id !== c.route_id &&
          cand.origin_region === c.origin_region
        )
        .sort((a, b) => {
          const sameCountry = (cand: RouteCandidateOut) => (cand.origin_country === c.origin_country ? 0 : 1);
          return sameCountry(a) - sameCountry(b) || b.composite_score - a.composite_score;
        })
        .slice(0, MAX_ALTERNATES),
    [candidates, c.destination, c.route_id, c.origin_region, c.origin_country]
  );

  return (
    <div style={{ padding: 10 }}>
      <div style={{ fontSize: 12, fontWeight: 700, color: "var(--text-dim)", marginBottom: 8 }}>
        ROUTE MAP — scheduled lane
      </div>
      {Array.isArray(legs) && legs.length > 0 ? (
        <RouteMap
          primaryLegs={legs}
          destCoord={destCoord}
          disruptedLegIds={disruptedLegIds}
          originCountry={c.origin_country}
          destCountry="United States"
        />
      ) : Array.isArray(legs) ? (
        <div style={{ fontSize: 13, color: "var(--text-dim)" }}>
          Single-hop domestic lane — no leg-by-leg detail to map.
        </div>
      ) : legs === "loading" ? (
        <div style={{ fontSize: 13 }}>Loading map…</div>
      ) : (
        <div style={{ fontSize: 13, color: "var(--bad)" }}>Couldn't load map data.</div>
      )}

      <div style={{ display: "flex", gap: 28, flexWrap: "wrap", marginTop: 18 }}>
        <div style={{ flex: "1 1 320px" }}>
          <div style={{ fontSize: 12, fontWeight: 700, color: "var(--text-dim)", marginBottom: 8 }}>
            END-TO-END JOURNEY
          </div>
          {c.ocean_distance_nm != null && (
            <div style={{ fontSize: 12, color: "var(--text-dim)", marginBottom: 10 }}>
              {c.ocean_distance_nm.toLocaleString()} nm of real, land-avoiding ocean routing
              (${(c.ocean_cost ?? 0).toFixed(2)} of this lane's ${c.cost.toFixed(2)} baseline cost)
            </div>
          )}
          {legs === "loading" && <div style={{ fontSize: 13 }}>Loading legs…</div>}
          {legs === "error" && <div style={{ fontSize: 13, color: "var(--bad)" }}>Couldn't load leg detail.</div>}
          {Array.isArray(legs) && legs.length === 0 && (
            <div style={{ fontSize: 13, color: "var(--text-dim)" }}>
              Single-hop domestic lane — no leg breakdown on file.
            </div>
          )}
          {Array.isArray(legs) && legs.length > 0 && (
            <div className="timeline">
              {legs.map((leg) => (
                <div className="timeline-item" key={leg.id}>
                  <div className="timeline-agent">
                    {humanize(leg.leg_type)}
                    {disruptedLegIds.has(leg.id) && (
                      <span className="badge badge-bad" style={{ marginLeft: 6 }}>disrupted</span>
                    )}
                  </div>
                  <div className="timeline-content">
                    {leg.location}{leg.country ? ` (${leg.country})` : ""}
                    {leg.description ? ` — ${leg.description}` : ""}
                    {leg.alt_mode && (
                      <div style={{ color: "var(--accent)", marginTop: 2 }}>
                        Alternate: {leg.alt_mode} (~{leg.alt_duration_days}d) if this leg's scheduled service is disrupted
                      </div>
                    )}
                  </div>
                  <div className="timeline-time">~{leg.duration_days}d</div>
                </div>
              ))}
            </div>
          )}
        </div>
        <div style={{ flex: "1 1 280px" }}>
          <div style={{ fontSize: 12, fontWeight: 700, color: "var(--text-dim)", marginBottom: 8 }}>
            ACTIVE DISRUPTIONS ON THIS LANE
          </div>
          {c.active_disruptions.length === 0 ? (
            <div style={{ fontSize: 13, color: "var(--text-dim)" }}>None — running at baseline.</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {c.active_disruptions.map((d) => (
                <div key={d.id} style={{ fontSize: 12.5 }}>
                  <span className="badge" style={{ ...categoryBadgeStyle(d.category), marginRight: 6 }}>
                    {humanize(d.category)}
                  </span>
                  <strong>{d.title}</strong>
                  <div style={{ color: "var(--text-dim)", marginTop: 2 }}>{impactSummary(d)}</div>
                </div>
              ))}
            </div>
          )}
          {alternateCandidates.length > 0 && (
            <>
              <div style={{ fontSize: 12, fontWeight: 700, color: "var(--text-dim)", margin: "16px 0 8px" }}>
                BEST ALTERNATES INTO {c.destination.toUpperCase()}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {alternateCandidates.map((alt) => {
                  const altDisrupted = alt.active_disruptions.length > 0;
                  return (
                    <div key={alt.route_id} style={{ fontSize: 12.5, display: "flex", justifyContent: "space-between", gap: 10 }}>
                      <span>
                        <strong>{alt.carrier}</strong> via {alt.origin}{alt.origin_country ? `, ${alt.origin_country}` : ""}
                      </span>
                      <span style={{ color: "var(--text-dim)", whiteSpace: "nowrap" }}>
                        ${alt.effective_cost.toFixed(0)} · {alt.effective_transit_days}d ·{" "}
                        {altDisrupted ? (
                          <span className="badge badge-warn">{alt.active_disruptions.length} active</span>
                        ) : (
                          <span className="badge badge-ok">clear</span>
                        )}
                      </span>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
