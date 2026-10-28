"""The LangGraph multi-agent pipeline.

    START -> forecasting -> supplier_scoring -> procurement -> logistics -> supervisor -> END

forecasting always runs first so procurement can size orders against a
fresh demand forecast; supplier_scoring then picks the best vendor per
low-stock product (cost/lead-time/reliability, AI-assisted) so procurement
drafts purchase orders against the chosen vendor rather than a fixed
preferred vendor; procurement may pause mid-node (via
`langgraph.types.interrupt`) waiting on a human approval for large
purchase orders; logistics then books a shipping route (also
AI-assisted) for every newly-approved PO and checks for delayed
shipments; supervisor writes the closing executive summary.

A single process-wide checkpointer (MemorySaver) is used so that a run
can be interrupted and resumed across separate HTTP requests within the
same server process. For multi-worker or multi-process deployments,
swap this for `langgraph.checkpoint.sqlite.SqliteSaver` pointed at a
file, so any worker can resume any run.
"""
from functools import lru_cache

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver

from app.agents.state import GraphState
from app.agents.nodes import (
    forecasting_node,
    supplier_scoring_node,
    procurement_node,
    logistics_node,
    supervisor_node,
)


@lru_cache
def get_graph():
    builder = StateGraph(GraphState)
    builder.add_node("forecasting", forecasting_node)
    builder.add_node("supplier_scoring", supplier_scoring_node)
    builder.add_node("procurement", procurement_node)
    builder.add_node("logistics", logistics_node)
    builder.add_node("supervisor", supervisor_node)

    builder.add_edge(START, "forecasting")
    builder.add_edge("forecasting", "supplier_scoring")
    builder.add_edge("supplier_scoring", "procurement")
    builder.add_edge("procurement", "logistics")
    builder.add_edge("logistics", "supervisor")
    builder.add_edge("supervisor", END)

    checkpointer = MemorySaver()
    return builder.compile(checkpointer=checkpointer)
