import { useEffect, useState } from "react";
import {
  LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend,
  ResponsiveContainer,
} from "recharts";
import { api } from "../api/client.ts";
import type { CarrierCostOut, SalesForecastOut, TopSkuOut, WarehouseOrderVolumeOut } from "../types/api";

const MONTH_OPTIONS = [1, 3, 6, 12, 24];

// Fixed categorical slots (reference palette) — color follows series identity
// (inbound/actual = slot 1, outbound/forecast = slot 2), never rank.
const SERIES_1 = "#2a78d6"; // blue — inbound / actual
const SERIES_2 = "#eb6834"; // orange — outbound / forecast
const SKU_COLOR = "#1baf7a"; // aqua — top SKUs bar
const CARRIER_COLOR = "#6250d6"; // violet — carrier cost bar

// Month labels come back from the API as "Jan 2026" — recharts' default tick
// behavior drops ticks that don't fit the available width (so e.g. "Feb"
// disappears on a crowded 6- or 12-month axis). Splitting the label onto two
// lines (month on top, year underneath, as Ron asked for) makes each tick
// narrower so `interval={0}` below can force every single one to render
// without the default auto-skipping or overlap.
interface MonthYearTickProps {
  x?: number;
  y?: number;
  payload?: { value: string | number };
}

function MonthYearTick({ x, y, payload }: MonthYearTickProps) {
  const [mon, year] = String(payload?.value ?? "").split(" ");
  return (
    <g transform={`translate(${x},${y})`}>
      <text x={0} y={0} dy={11} textAnchor="middle" fontSize={11} fill="var(--text-dim)">{mon}</text>
      <text x={0} y={0} dy={24} textAnchor="middle" fontSize={9.5} fill="var(--text-dim)" opacity={0.7}>{year}</text>
    </g>
  );
}

export default function TrendsPage() {
  const [lineMonths, setLineMonths] = useState(12);
  const [skuMonths, setSkuMonths] = useState(12);
  const [carrierMonths, setCarrierMonths] = useState(12);

  const [orderVolume, setOrderVolume] = useState<WarehouseOrderVolumeOut[] | null>(null);
  const [salesForecast, setSalesForecast] = useState<SalesForecastOut | null>(null);
  const [topSkus, setTopSkus] = useState<TopSkuOut[] | null>(null);
  const [carrierCost, setCarrierCost] = useState<CarrierCostOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    Promise.all([api.getOrderVolume(lineMonths), api.getSalesForecast(lineMonths)])
      .then(([ov, sf]) => {
        setOrderVolume(ov);
        setSalesForecast(sf);
      })
      .catch((e: Error) => setError(e.message));
  }, [lineMonths]);

  useEffect(() => {
    setError(null);
    api.getTopSkus(skuMonths).then(setTopSkus).catch((e: Error) => setError(e.message));
  }, [skuMonths]);

  useEffect(() => {
    setError(null);
    api.getTransportationCost(carrierMonths).then(setCarrierCost).catch((e: Error) => setError(e.message));
  }, [carrierMonths]);

  return (
    <div>
      <h1>Trends</h1>
      <p className="page-subtitle">Order volume, sales vs. forecast, top SKUs, and transportation cost over time.</p>
      {error && <div className="error-banner">{error}</div>}

      <div className="panel">
        <div className="flex-row">
          <h2>Inbound vs. outbound order volume by warehouse</h2>
          <MonthSelect value={lineMonths} onChange={setLineMonths} />
        </div>
        <p style={{ fontSize: 12.5, color: "var(--text-dim)", margin: "-4px 0 10px" }}>
          <strong>Inbound</strong> = units ordered from vendors into the warehouse (purchase-order quantity, by
          order month) · <strong>Outbound</strong> = units sold out of the warehouse (actual sales history, by
          month).
        </p>
        {!orderVolume ? (
          <div className="empty-state">Loading…</div>
        ) : orderVolume.length === 0 ? (
          <div className="empty-state">No warehouses on file.</div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: orderVolume.length > 1 ? "1fr 1fr" : "1fr", gap: 16 }}>
            {orderVolume.map((wh) => {
              const data = wh.months.map((m, i) => ({
                month: m,
                Inbound: wh.inbound_volume[i],
                Outbound: wh.outbound_volume[i],
              }));
              return (
                <div key={wh.warehouse_id}>
                  <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 6 }}>{wh.warehouse_name}</div>
                  <ResponsiveContainer width="100%" height={280}>
                    <LineChart data={data} margin={{ top: 4, right: 12, left: 0, bottom: 4 }}>
                      <CartesianGrid stroke="var(--panel-border)" vertical={false} />
                      <XAxis dataKey="month" tick={<MonthYearTick />} interval={0} height={38} stroke="var(--text-dim)" />
                      <YAxis tick={{ fontSize: 11 }} stroke="var(--text-dim)" allowDecimals={false} />
                      <Tooltip contentStyle={{ fontSize: 12 }} />
                      <Legend wrapperStyle={{ fontSize: 12 }} />
                      <Line type="monotone" dataKey="Inbound" stroke={SERIES_1} strokeWidth={2} dot={{ r: 3 }} />
                      <Line type="monotone" dataKey="Outbound" stroke={SERIES_2} strokeWidth={2} dot={{ r: 3 }} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="panel">
        <div className="flex-row">
          <h2>Actual vs. forecast sales volume</h2>
          <MonthSelect value={lineMonths} onChange={setLineMonths} />
        </div>
        <p style={{ fontSize: 12.5, color: "var(--text-dim)", margin: "-4px 0 10px" }}>
          All warehouses combined. <strong>Forecast</strong> only appears for months the forecasting agent has
          actually produced a forecast for — it stays at zero otherwise.
        </p>
        {!salesForecast ? (
          <div className="empty-state">Loading…</div>
        ) : (
          <ResponsiveContainer width="100%" height={300}>
            <LineChart data={salesForecast.points} margin={{ top: 4, right: 12, left: 0, bottom: 4 }}>
              <CartesianGrid stroke="var(--panel-border)" vertical={false} />
              <XAxis dataKey="month" tick={<MonthYearTick />} interval={0} height={38} stroke="var(--text-dim)" />
              <YAxis tick={{ fontSize: 11 }} stroke="var(--text-dim)" allowDecimals={false} />
              <Tooltip contentStyle={{ fontSize: 12 }} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Line type="monotone" dataKey="actual_volume" name="Actual" stroke={SERIES_1} strokeWidth={2} dot={{ r: 3 }} />
              <Line type="monotone" dataKey="forecast_volume" name="Forecast" stroke={SERIES_2} strokeWidth={2} dot={{ r: 3 }} />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>

      <div className="panel">
        <div className="flex-row">
          <h2>Top 5 selling SKUs by volume</h2>
          <MonthSelect value={skuMonths} onChange={setSkuMonths} />
        </div>
        {!topSkus ? (
          <div className="empty-state">Loading…</div>
        ) : topSkus.length === 0 ? (
          <div className="empty-state">No sales recorded in this window.</div>
        ) : (
          <ResponsiveContainer width="100%" height={Math.max(220, topSkus.length * 50)}>
            <BarChart
              data={[...topSkus].reverse().map((s) => ({ name: s.product_name, Volume: s.volume }))}
              layout="vertical"
              margin={{ top: 4, right: 24, left: 12, bottom: 4 }}
            >
              <CartesianGrid stroke="var(--panel-border)" horizontal={false} />
              <XAxis type="number" tick={{ fontSize: 11 }} stroke="var(--text-dim)" allowDecimals={false} />
              <YAxis type="category" dataKey="name" tick={{ fontSize: 11 }} stroke="var(--text-dim)" width={150} />
              <Tooltip contentStyle={{ fontSize: 12 }} />
              <Bar dataKey="Volume" fill={SKU_COLOR} radius={[0, 4, 4, 0]} barSize={22} />
            </BarChart>
          </ResponsiveContainer>
        )}
      </div>

      <div className="panel">
        <div className="flex-row">
          <h2>Total transportation cost by carrier</h2>
          <MonthSelect value={carrierMonths} onChange={setCarrierMonths} />
        </div>
        {!carrierCost ? (
          <div className="empty-state">Loading…</div>
        ) : carrierCost.length === 0 ? (
          <div className="empty-state">No shipments in this window.</div>
        ) : (
          <ResponsiveContainer width="100%" height={Math.max(220, carrierCost.length * 50)}>
            <BarChart
              data={[...carrierCost].reverse().map((c) => ({ name: c.carrier, Cost: c.total_cost }))}
              layout="vertical"
              margin={{ top: 4, right: 24, left: 12, bottom: 4 }}
            >
              <CartesianGrid stroke="var(--panel-border)" horizontal={false} />
              <XAxis type="number" tick={{ fontSize: 11 }} stroke="var(--text-dim)" tickFormatter={(v: number) => `$${v.toLocaleString()}`} />
              <YAxis type="category" dataKey="name" tick={{ fontSize: 11 }} stroke="var(--text-dim)" width={150} />
              <Tooltip contentStyle={{ fontSize: 12 }} formatter={(v: number | string) => `$${Number(v).toLocaleString()}`} />
              <Bar dataKey="Cost" fill={CARRIER_COLOR} radius={[0, 4, 4, 0]} barSize={22} />
            </BarChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  );
}

interface MonthSelectProps {
  value: number;
  onChange: (value: number) => void;
}

function MonthSelect({ value, onChange }: MonthSelectProps) {
  return (
    <label style={{ fontSize: 13, display: "flex", alignItems: "center", gap: 6 }}>
      Last
      <select value={value} onChange={(e) => onChange(Number(e.target.value))}>
        {MONTH_OPTIONS.map((m) => (
          <option key={m} value={m}>{m} {m === 1 ? "month" : "months"}</option>
        ))}
      </select>
    </label>
  );
}
