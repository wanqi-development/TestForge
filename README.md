# TestForge

TestForge 是基于 Python 3.12 和 LangGraph 的 API 测试工作流骨架。

## 安装与运行

在仓库根目录运行：

```sh
uv sync --python 3.12
uv run python -m testforge --help
uv run testforge generate-api-tests --task-file examples/api_test_task.json
uv run testforge generate-api-tests --task-file examples/api_test_task.json --resume approve
uv run testforge generate-api-tests --resume reject
```

后三条命令依次输出 `awaiting_review`、`completed` 和 `rejected`。不传任务参数时
使用内置示例；也可同时传入 `--objective` 和一个或多个 `--scope`，用 `--task-id`
指定线程。`--resume edit --edited-cases <文件>` 读取 JSON 用例数组，校验通过后
再次等待审核。CLI 每次启动新任务，`--resume` 只在同一次调用内应用，不恢复其他
进程的检查点。

## 测试与静态检查

```sh
uv run pytest
uv run ruff format --check src tests
uv run ruff check src tests
uv run pylint src/testforge tests
```

## 当前范围

- 已实现：领域模型、主图、人工审核、中断恢复、独立重试上限和离线 stub。
- 未实现：真实项目解析、LLM 请求、HTTP 测试、生成代码执行、数据库或容器沙箱。
- 后续接入：OpenAPI 解析、真实 LLM、pytest/httpx 代码生成、隔离执行器、Postgres
  checkpointer、失败归因和维护图。

参见 [工作流与扩展边界](docs/api-test-workflow.md)。
