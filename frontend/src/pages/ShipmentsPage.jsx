import { Fragment, useEffect, useState } from "react";
import { api } from "../api/client.js";
import { StatusBadge } from "./DashboardPage.jsx";

export default function ShipmentsPage() {
  const [shipments, setShipments] = useState([]);
  const [error, setError] = useState(null);
  const [expandedId, setExpandedId] = useState(null);
  const [routeOptions, setRouteOptions] = useState({}); // destination -> candidates[] | "loading" | "error"

  useEffect(() => {
    load();
  }, []);

  function load() {
    setError(null);
    api.listShipments().then(setShipments).catch((e) => setError(e.message));
  }

  function toggleRoutes(shipment) {
    const id = shipment.id;
    if (expandedId === id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(id);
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
                  const options = s.destination ? routeOptions[s.destination] : null;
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
                        <td>{s.origin} → {s.destination}</td>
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
                            <RouteComparison options={options} chosenRouteId={s.shipping_route_id} />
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

function RouteComparison({ options, chosenRouteId }) {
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
            <th>Carrier</th><th>Origin</th><th>Cost</th><th>Avg transit</th>
            <th>Reliability</th><th>Composite score</th><th></th>
          </tr>
        </thead>
        <tbody>
          {options.map((c, i) => (
            <tr key={c.route_id}>
              <td>{c.carrier}</td>
              <td>{c.origin}</td>
              <td>${c.cost.toFixed(2)}</td>
              <td>{c.avg_transit_days}d</td>
              <td>{Math.round(c.reliability_score * 100)}%</td>
              <td>{c.composite_score.toFixed(3)}</td>
              <td style={{ display: "flex", gap: 6 }}>
                {i === 0 && <span className="badge badge-ok">top pick</span>}
                {c.route_id === chosenRouteId && <span className="badge badge-neutral">chosen</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
