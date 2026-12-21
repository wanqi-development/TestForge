"""Factory for the API testing workflow graph."""

from langgraph.graph import END, START, StateGraph

from testforge.service.workflows import nodes, routing
from testforge.service.workflows.state import (
    ApiTestInput,
    ApiTestOutput,
    ApiTestState,
)

type ApiTestGraph = StateGraph[ApiTestState, None, ApiTestInput, ApiTestOutput]


def build_api_test_graph(
    adapters: nodes.WorkflowAdapters | None = None,
) -> ApiTestGraph:
    """Wire the nine stages with closed failure and retry routes."""
    operations = nodes.WorkflowNodes(
        adapters if adapters is not None else nodes.WorkflowAdapters()
    )
    graph = StateGraph(
        ApiTestState, input_schema=ApiTestInput, output_schema=ApiTestOutput
    )
    graph.add_node("analyze_project", operations.analyze_project)
    graph.add_node("plan_tests", operations.plan_tests)
    graph.add_node("generate_cases", operations.generate_cases)
    graph.add_node("validate_cases", nodes.validate_cases)
    graph.add_node("review_cases", nodes.review_cases)
    graph.add_node("generate_code", operations.generate_code)
    graph.add_node("static_check", operations.static_check)
    graph.add_node("execute_tests", operations.execute_tests)
    graph.add_node("summarize_result", nodes.summarize_result)

    graph.add_edge(START, "analyze_project")
    for stage, successor in (
        ("analyze_project", "plan_tests"),
        ("plan_tests", "generate_cases"),
        ("generate_cases", "validate_cases"),
        ("generate_code", "static_check"),
    ):
        graph.add_conditional_edges(
            stage,
            routing.adapter_succeeded,
            {True: successor, False: "summarize_result"},
        )
    graph.add_conditional_edges("validate_cases", routing.after_validation)
    graph.add_conditional_edges("review_cases", routing.after_review)
    graph.add_conditional_edges("static_check", routing.after_static_check)
    graph.add_edge("execute_tests", "summarize_result")
    graph.add_edge("summarize_result", END)
    return graph
