from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from .nodes import Workflow, collect, distribute
from .preferences import LocalStore
from .review import load_preferences, review
from .report import report, statistics
from .state import AgentState


def after_understanding(state):
    if state.get("stop_reason"):
        return END
    return "ask" if state["pending_questions"] else "plan"


def build_graph(workflow: Workflow, store=None):
    graph = StateGraph(AgentState)
    for name in ("understand", "ask", "plan", "search", "analyze"):
        graph.add_node(name, getattr(workflow, name))
    graph.add_node("statistics", statistics)
    graph.add_node("review", review)
    graph.add_node("collect", collect)
    graph.add_node("report", report)
    graph.add_node("defaults", load_preferences)
    graph.add_edge(START, "defaults")
    graph.add_edge("defaults", "understand")
    graph.add_conditional_edges("understand", after_understanding, ["ask", "plan", END])
    graph.add_edge("ask", "understand")

    def after_plan(state):
        if state.get("analysis_warnings"):
            return "statistics"
        return "review" if state.get("review_plan") else "search"

    graph.add_conditional_edges("plan", after_plan, ["review", "search", "statistics"])
    graph.add_conditional_edges("review", lambda s: END if s.get("stop_reason") else "search",
                                [END, "search"])
    graph.add_conditional_edges("search", distribute, ["analyze", "collect"])
    graph.add_edge("analyze", "collect")
    graph.add_conditional_edges("collect", workflow.route, ["plan", "statistics"])
    graph.add_edge("statistics", "report")
    graph.add_edge("report", END)
    return graph.compile(checkpointer=MemorySaver(), store=store if store is not None else LocalStore())
