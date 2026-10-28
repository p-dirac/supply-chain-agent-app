import { useEffect, useRef, useState } from "react";
import { api } from "../api/client.js";
import { StatusBadge } from "./DashboardPage.jsx";

export default function AgentsPage() {
  const [runs, setRuns] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [selectedRun, setSelectedRun] = useState(null);
  const [goal, setGoal] = useState(
    "Scan inventory, forecast demand, reorder low-stock items, and check shipment delays."
  );
  const [triggering, setTriggering] = useState(false);
  const [error, setError] = useState(null);
  const pollRef = useRef(null);

  useEffect(() => {
    loadRuns();
    return () => clearInterval(pollRef.current);
  }, []);

  useEffect(() => {
    if (!selectedId) return;
    loadRun(selectedId);
    clearInterval(pollRef.current);
    // Poll while a run is active so the timeline and any pending approval
    // appear without the user having to refresh manually.
    pollRef.current = setInterval(() => loadRun(selectedId, true), 2500);
    return () => clearInterval(pollRef.current);
  }, [selectedId]);

  function loadRuns() {
    api.listRuns().then((r) => {
      setRuns(r);
      if (!selectedId && r.length > 0) setSelectedId(r[0].id);
    }).catch((e) => setError(e.message));
  }

  function loadRun(id, silent = false) {
    api.getRun(id).then((r) => {
      setSelectedRun(r);
      if (r.status === "completed" || r.status === "failed") {
        clearInterval(pollRef.current);
      }
    }).catch((e) => {
      if (!silent) setError(e.message);
    });
  }

  async function triggerRun() {
    setTriggering(true);
    setError(null);
    try {
      const run = await api.triggerRun(goal, "manual");
      setTriggering(false);
      setSelectedId(run.id);
      loadRuns();
    } catch (e) {
      setTriggering(false);
      setError(e.message);
    }
  }

  async function decide(approvalId, approve) {
    setError(null);
    try {
      await api.decideApproval(approvalId, approve);
      loadRun(selectedId);
      loadRuns();
    } catch (e) {
      setError(e.message);
    }
  }

  const pendingApproval = selectedRun?.approvals?.find((a) => a.status === "pending");

  return (
    <div>
      <h1>Agent Workflow</h1>
      <p className="page-subtitle">
        LangGraph pipeline — forecasting → supplier scoring → procurement → logistics →
        supervisor — reasoning narrated by a local qwen2.5:7b model via Ollama. The forecasting,
        supplier-scoring, and logistics agents let the model choose between pre-scored options
        (demand forecast adjustment, vendor, and shipping route) rather than just narrating a
        fixed deterministic result; large purchase orders still pause for your approval.
      </p>
      {error && <div className="error-banner">{error}</div>}

      <div className="panel">
        <h2>Trigger a run</h2>
        <textarea
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          rows={2}
          style={{
            width: "100%", background: "#f5f7fa", color: "inherit", border: "1px solid var(--panel-border)",
            borderRadius: 8, padding: 10, fontSize: 13, marginBottom: 10, resize: "vertical",
          }}
        />
        <button onClick={triggerRun} disabled={triggering}>
          {triggering ? "Starting..." : "Run agent pipeline"}
        </button>
      </div>

      <div style={{ display: "flex", gap: 20 }}>
        <div className="panel" style={{ width: 260, flexShrink: 0 }}>
          <h2>Runs</h2>
          {runs.length === 0 ? (
            <div className="empty-state">No runs yet.</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              {runs.map((r) => (
                <button
                  key={r.id}
                  className="secondary"
                  onClick={() => setSelectedId(r.id)}
                  style={{
                    textAlign: "left", display: "flex", justifyContent: "space-between",
                    alignItems: "center", background: r.id === selectedId ? "rgba(37,99,235,0.1)" : "transparent",
                  }}
                >
                  <span style={{ fontSize: 12 }}>{r.id}</span>
                  <StatusBadge status={r.status} />
                </button>
              ))}
            </div>
          )}
        </div>

        <div style={{ flex: 1 }}>
          {!selectedRun ? (
            <div className="panel"><div className="empty-state">Select a run to see its timeline.</div></div>
          ) : (
            <>
              {pendingApproval && (
                <div className="panel" style={{ borderColor: "var(--warn)" }}>
                  <div className="flex-row">
                    <h2 style={{ color: "var(--warn)" }}>Approval needed</h2>
                    <span className="badge badge-warn">waiting on you</span>
                  </div>
                  <p style={{ fontSize: 13 }}>{pendingApproval.description}</p>
                  {pendingApproval.payload?.drafts?.map((d) => (
                    <div key={d.vendor_id} style={{ fontSize: 13, marginBottom: 6, color: "var(--text-dim)" }}>
                      • {d.vendor_name}: ${d.total_amount.toFixed(2)} ({d.lines.length} line item(s))
                    </div>
                  ))}
                  <div style={{ display: "flex", gap: 10, marginTop: 12 }}>
                    <button onClick={() => decide(pendingApproval.id, true)}>Approve all</button>
                    <button className="danger" onClick={() => decide(pendingApproval.id, false)}>Reject all</button>
                  </div>
                </div>
              )}

              <div className="panel">
                <div className="flex-row">
                  <h2>Run {selectedRun.id}</h2>
                  <StatusBadge status={selectedRun.status} />
                </div>
                {selectedRun.summary && (
                  <div style={{ fontSize: 13.5, background: "#f5f7fa", borderRadius: 8, padding: 12, marginBottom: 14 }}>
                    {selectedRun.summary}
                  </div>
                )}
                <div className="timeline">
                  {[...(selectedRun.messages || [])]
                    .sort((a, b) => new Date(a.created_at) - new Date(b.created_at))
                    .map((m) => (
                      <div className="timeline-item" key={m.id}>
                        <div className="timeline-agent">{m.agent_name}</div>
                        <div className="timeline-content">{m.content}</div>
                        <div className="timeline-time">{new Date(m.created_at).toLocaleTimeString()}</div>
                      </div>
                    ))}
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
