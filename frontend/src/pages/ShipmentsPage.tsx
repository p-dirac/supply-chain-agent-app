import { Fragment, useEffect, useState } from "react";
import { api } from "../api/client.ts";
import { StatusBadge } from "./DashboardPage.tsx";
import type { RouteCandidateOut, ShipmentOut, ShippingRouteOut } from "../types/api";

type RouteOptionsState = RouteCandidateOut[] | "loading" | "error";

export default function ShipmentsPage() {
  const [shipments, setShipments] = useState<ShipmentOut[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [routeOptions, setRouteOptions] = useState<Record<string, RouteOptionsState>>({});

  useEffect(() => {
    load();
  }, []);

  function load() {
    setError(null);
    api.listShipments().then(setShipments).catch((e: Error) => setError(e.message));
  }

  function toggleRoutes(shipment: ShipmentOut) {
    const id = shipment.id;
    if (expandedId === id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(id);
    // Delivered shipments compare the lane they actually used against the
    // one the logistics agent booked (both already embedded on the
    // shipment) rather than today's live-scored candidates — the live
    // scoring reflects *current* disruptions, which may well have changed
    // or resolved since this shipment was booked.
    if (shipment.status === "delivered") return;
    const destination = shipment.destination;
    if (!destination) return;
    if (!routeOptions[destination]) {
      setRouteOptions((prev) => ({ ...prev, [destination]: "loading" }));
      api
        .scoredRoutes(destination)
        .then((candidates) => setRouteOptions((prev) => ({ ...prev, [destination]: candidates })))
        .catch(() => setRouteOptions((prev) => ({ ...prev, [destination]: "error" })));
    }
  }

  return (
    <div>
      <h1>Shipments</h1>
      <p className="page-subtitle">
        Inbound shipments against open purchase orders. The logistics agent books a carrier
        route for every approved PO — weighing cost, transit time, and reliability — and
        flags anything past its ETA.
      </p>
      {error && <div className="error-banner">{error}</div>}

      <div className="panel">
        <div className="flex-row">
          <h2>Shipments</h2>
          <button className="secondary" onClick={load}>Refresh</button>
        </div>
        {shipments.length === 0 ? (
          <div className="empty-state">No shipments recorded.</div>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Tracking</th><th>Carrier</th><th>Route</th>
                  <th>Distance</th><th>Cost</th><th>ETA</th><th>Status</th><th></th>
                </tr>
              </thead>
              <tbody>
                {shipments.map((s) => {
                  const expanded = expandedId === s.id;
                  const options = s.destination ? routeOptions[s.destination] : undefined;
                  const reliability = s.shipping_route?.reliability_score;
                  return (
                    <Fragment key={s.id}>
                      <tr>
                        <td>{s.tracking_number || s.id}</td>
                        <td>
                          {s.carrier}
                          {reliability != null && (
                            <span style={{ marginLeft: 6, fontSize: 11, color: "var(--text-dim)" }}>
                              ({Math.round(reliability * 100)}% on-time)
                            </span>
                          )}
                        </td>
                        <td>
                          {s.origin}: {s.destination}
                          {s.rerouted && <span className="badge badge-warn" style={{ marginLeft: 6 }}>rerouted</span>}
                        </td>
                        <td>{s.distance_km != null ? `${s.distance_km.toLocaleString()} km` : "—"}</td>
                        <td>{s.cost != null ? `$${s.cost.toFixed(2)}` : "—"}</td>
                        <td>{s.eta || "—"}</td>
                        <td><StatusBadge status={s.status} /></td>
                        <td>
                          {s.destination && (
                            <button className="secondary" onClick={() => toggleRoutes(s)}>
                              {expanded ? "Hide routes" : "Compare routes"}
                            </button>
                          )}
                        </td>
                      </tr>
                      {expanded && (
                        <tr>
                          <td colSpan={8} style={{ background: "#f5f7fa" }}>
                            {s.status === "delivered" ? (
                              <DeliveredRouteComparison shipment={s} />
                            ) : (
                              <RouteComparison options={options} chosenRouteId={s.shipping_route_id} />
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

interface ActualFigures {
  cost?: number | null;
  distance_km?: number | null;
  avg_transit_days?: number;
}

// `actual` overrides cost/transit/distance with what the shipment itself
// recorded (its disruption-adjusted, as-booked figures) rather than the
// route's static baseline — relevant for the lane that was actually used;
// the scheduled-but-not-taken lane has no such record, so it shows baseline.
function RouteRow({
  route,
  tag,
  tagClass,
  actual,
}: {
  route: ShippingRouteOut | null | undefined;
  tag: string;
  tagClass: string;
  actual?: ActualFigures;
}) {
  if (!route) return null;
  const cost = actual?.cost ?? route.cost;
  const transitDays = actual?.avg_transit_days ?? route.avg_transit_days;
  const distanceKm = actual?.distance_km ?? route.distance_km;
  return (
    <tr>
      <td>{route.carrier}</td>
      <td>{route.origin}{route.origin_country ? `, ${route.origin_country}` : ""}</td>
      <td><span className="badge badge-neutral">{route.mode}</span></td>
      <td>${(cost ?? 0).toFixed(2)}</td>
      <td>{transitDays}d</td>
      <td>{(distanceKm ?? 0).toLocaleString()} km</td>
      <td>{Math.round((route.reliability_score || 0) * 100)}%</td>
      <td><span className={`badge ${tagClass}`}>{tag}</span></td>
    </tr>
  );
}

// For a delivered shipment: no disruption meant no reroute, so the
// scheduled lane and the one used are the same route — just show that one
// row. A disruption-driven reroute shows both, with the reason explaining
// why the agent moved off the scheduled lane.
function transitDaysFor(shipment: ShipmentOut): number | undefined {
  if (!shipment.ship_date || !shipment.eta) return undefined;
  const days = (new Date(shipment.eta).getTime() - new Date(shipment.ship_date).getTime()) / 86400000;
  return Math.round(days * 10) / 10;
}

function DeliveredRouteComparison({ shipment }: { shipment: ShipmentOut }) {
  const actual: ActualFigures = {
    cost: shipment.cost,
    distance_km: shipment.distance_km,
    avg_transit_days: transitDaysFor(shipment),
  };
  if (!shipment.rerouted) {
    return (
      <div style={{ padding: 8 }}>
        <div style={{ fontSize: 12, color: "var(--text-dim)", marginBottom: 6 }}>
          No active disruption forced a reroute — shipped on the scheduled lane.
        </div>
        <table>
          <thead>
            <tr>
              <th>Carrier</th><th>Origin</th><th>Mode</th><th>Cost</th><th>Transit</th>
              <th>Distance</th><th>Reliability</th><th></th>
            </tr>
          </thead>
          <tbody>
            <RouteRow route={shipment.shipping_route} tag="scheduled & shipped" tagClass="badge-ok" actual={actual} />
          </tbody>
        </table>
      </div>
    );
  }
  return (
    <div style={{ padding: 8 }}>
      <div style={{ fontSize: 12, color: "var(--text-dim)", marginBottom: 6 }}>
        A disruption on the scheduled lane made an alternate score better at booking time:
      </div>
      <table>
        <thead>
          <tr>
            <th>Carrier</th><th>Origin</th><th>Mode</th><th>Cost</th><th>Transit</th>
            <th>Distance</th><th>Reliability</th><th></th>
          </tr>
        </thead>
        <tbody>
          <RouteRow route={shipment.scheduled_route} tag="originally scheduled" tagClass="badge-neutral" />
          <RouteRow route={shipment.shipping_route} tag="actually shipped" tagClass="badge-warn" actual={actual} />
        </tbody>
      </table>
      {shipment.reroute_reason && (
        <div style={{ fontSize: 12.5, marginTop: 8, padding: 8, background: "#fff", borderRadius: 6, border: "1px solid var(--panel-border)" }}>
          {shipment.reroute_reason}
        </div>
      )}
    </div>
  );
}

function RouteComparison({
  options,
  chosenRouteId,
}: {
  options: RouteOptionsState | undefined;
  chosenRouteId?: number | null;
}) {
  if (options === "loading") {
    return <div style={{ fontSize: 13, padding: 8 }}>Scoring route options…</div>;
  }
  if (options === "error") {
    return <div style={{ fontSize: 13, padding: 8, color: "var(--bad)" }}>Couldn't load route options.</div>;
  }
  if (!options || options.length === 0) {
    return (
      <div style={{ fontSize: 13, padding: 8, color: "var(--text-dim)" }}>
        No candidate shipping routes on file into this destination.
      </div>
    );
  }
  return (
    <div style={{ padding: 8 }}>
      <div style={{ fontSize: 12, color: "var(--text-dim)", marginBottom: 6 }}>
        Same cost / transit-time / reliability scoring the logistics agent uses — best
        composite score first.
      </div>
      <table>
        <thead>
          <tr>
            <th>Carrier</th><th>Origin</th><th>Mode</th><th>Cost</th><th>Transit</th>
            <th>Reliability</th><th>Disruptions</th><th>Composite score</th><th></th>
          </tr>
        </thead>
        <tbody>
          {options.map((c, i) => {
            const disrupted = c.active_disruptions?.length > 0;
            return (
              <tr key={c.route_id}>
                <td>{c.carrier}</td>
                <td>{c.origin}{c.origin_country ? `, ${c.origin_country}` : ""}</td>
                <td><span className="badge badge-neutral">{c.mode}</span></td>
                <td>
                  ${c.effective_cost.toFixed(2)}
                  {disrupted && <span style={{ color: "var(--text-dim)", fontSize: 11 }}> (base ${c.cost.toFixed(2)})</span>}
                </td>
                <td>
                  {c.effective_transit_days}d
                  {disrupted && <span style={{ color: "var(--text-dim)", fontSize: 11 }}> (base {c.avg_transit_days}d)</span>}
                </td>
                <td>{Math.round(c.effective_reliability_score * 100)}%</td>
                <td>
                  {disrupted ? (
                    <span className="badge badge-warn" title={c.active_disruptions.map((d) => d.title).join(", ")}>
                      {c.active_disruptions.length} active
                    </span>
                  ) : (
                    <span className="badge badge-ok">clear</span>
                  )}
                </td>
                <td>{c.composite_score.toFixed(3)}</td>
                <td style={{ display: "flex", gap: 6 }}>
                  {i === 0 && <span className="badge badge-ok">top pick</span>}
                  {c.route_id === chosenRouteId && <span className="badge badge-neutral">chosen</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
