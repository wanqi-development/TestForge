"""Local graph compilation and checkpoint configuration."""

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph

from testforge.service.workflows.api_test_graph import build_api_test_graph
from testforge.service.workflows.nodes import WorkflowAdapters
from testforge.service.workflows.state import (
    ApiTestInput,
    ApiTestOutput,
    ApiTestState,
)

type ApiTestRuntime = CompiledStateGraph[
    ApiTestState, None, ApiTestInput, ApiTestOutput
]


def compile_api_test_graph(
    adapters: WorkflowAdapters | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
) -> ApiTestRuntime:
    """Compile with an injected saver or a process-local in-memory saver."""
    saver = InMemorySaver() if checkpointer is None else checkpointer
    return build_api_test_graph(adapters).compile(checkpointer=saver)


def task_config(task_id: str) -> RunnableConfig:
    """Use the task ID as the thread ID for both invoke and resume."""
    return {"configurable": {"thread_id": task_id}, "recursion_limit": 64}
