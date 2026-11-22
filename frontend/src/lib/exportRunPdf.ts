import { jsPDF } from "jspdf";
import type { AgentRunOut, POApprovalDraft } from "../types/api";

const MARGIN = 48;
const PAGE_WIDTH = 612; // US Letter, points
const PAGE_HEIGHT = 792;
const CONTENT_WIDTH = PAGE_WIDTH - MARGIN * 2;

function fmt(dateStr: string | null | undefined): string {
  if (!dateStr) return "—";
  const d = new Date(dateStr);
  return Number.isNaN(d.getTime()) ? dateStr : d.toLocaleString();
}

interface WriteLinesOptions {
  fontSize?: number;
  lineHeight?: number;
  gapAfter?: number;
  bold?: boolean;
}

/**
 * Builds a printable PDF summary of an agent run (goal, status, timeline,
 * and any approval decisions) so it can be shared with someone who doesn't
 * have access to the app — e.g. emailed to a manager.
 */
export function exportRunToPdf(run: AgentRunOut | null | undefined): void {
  if (!run) return;

  const doc = new jsPDF({ unit: "pt", format: "letter" });
  let y = MARGIN;

  const ensureSpace = (needed: number) => {
    if (y + needed > PAGE_HEIGHT - MARGIN) {
      doc.addPage();
      y = MARGIN;
    }
  };

  const writeLines = (text: unknown, options: WriteLinesOptions = {}) => {
    const { fontSize = 10.5, lineHeight = 14, gapAfter = 10, bold = false } = options;
    doc.setFont("helvetica", bold ? "bold" : "normal");
    doc.setFontSize(fontSize);
    const lines: string[] = doc.splitTextToSize(String(text ?? ""), CONTENT_WIDTH);
    for (const line of lines) {
      ensureSpace(lineHeight);
      doc.text(line, MARGIN, y);
      y += lineHeight;
    }
    y += gapAfter;
  };

  const heading = (text: string) => {
    ensureSpace(26);
    doc.setDrawColor(225, 229, 236);
    doc.line(MARGIN, y, PAGE_WIDTH - MARGIN, y);
    y += 16;
    writeLines(text, { fontSize: 13, lineHeight: 16, gapAfter: 6, bold: true });
  };

  // Title
  writeLines("Supply Chain Agent — Run Report", { fontSize: 18, lineHeight: 22, gapAfter: 4, bold: true });
  writeLines(`Generated ${new Date().toLocaleString()}`, { fontSize: 9.5, lineHeight: 12, gapAfter: 14 });

  // Summary block
  heading("Run summary");
  writeLines(`Run ID: ${run.id}`, { gapAfter: 2 });
  writeLines(`Status: ${(run.status || "").replace(/_/g, " ")}`, { gapAfter: 2 });
  writeLines(`Trigger: ${run.trigger || "—"}`, { gapAfter: 2 });
  writeLines(`Started: ${fmt(run.started_at)}`, { gapAfter: 2 });
  writeLines(`Finished: ${fmt(run.finished_at)}`, { gapAfter: 10 });

  if (run.goal) {
    writeLines("Goal:", { bold: true, gapAfter: 2 });
    writeLines(run.goal, { gapAfter: 10 });
  }

  if (run.summary) {
    writeLines("Outcome:", { bold: true, gapAfter: 2 });
    writeLines(run.summary, { gapAfter: 10 });
  }

  // Approvals
  if (run.approvals && run.approvals.length > 0) {
    heading("Approvals");
    for (const a of run.approvals) {
      writeLines(`${a.agent_name} — ${a.action_type} (${a.status})`, { bold: true, gapAfter: 2 });
      if (a.description) writeLines(a.description, { gapAfter: 2 });
      const drafts = (a.payload as { drafts?: POApprovalDraft[] } | null | undefined)?.drafts;
      if (Array.isArray(drafts)) {
        for (const d of drafts) {
          const amt = typeof d.total_amount === "number" ? d.total_amount.toFixed(2) : d.total_amount;
          writeLines(`  • ${d.vendor_name}: $${amt} (${d.lines?.length ?? 0} line item(s))`, {
            fontSize: 9.5,
            gapAfter: 1,
          });
        }
      }
      writeLines(`  Decided by: ${a.decided_by || "—"}  |  Decided at: ${fmt(a.decided_at)}`, {
        fontSize: 9.5,
        gapAfter: 10,
      });
    }
  }

  // Timeline
  heading("Agent timeline");
  const messages = [...(run.messages || [])].sort(
    (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
  );
  if (messages.length === 0) {
    writeLines("No messages recorded for this run.", { gapAfter: 0 });
  }
  for (const m of messages) {
    writeLines(`${m.agent_name}  •  ${fmt(m.created_at)}`, { fontSize: 9.5, bold: true, gapAfter: 2 });
    writeLines(m.content, { gapAfter: 10 });
  }

  // jsPDF's type defs don't declare getNumberOfPages() on `internal` even
  // though it exists at runtime on every jsPDF build — cast locally rather
  // than widen the type of `doc.internal` everywhere else in this file.
  const pageCount = (doc.internal as unknown as { getNumberOfPages: () => number }).getNumberOfPages();
  for (let i = 1; i <= pageCount; i++) {
    doc.setPage(i);
    doc.setFont("helvetica", "normal");
    doc.setFontSize(8.5);
    doc.setTextColor(140, 140, 140);
    doc.text(`Page ${i} of ${pageCount}`, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - MARGIN / 2, { align: "right" });
    doc.setTextColor(0, 0, 0);
  }

  doc.save(`agent-run-${run.id}.pdf`);
}
