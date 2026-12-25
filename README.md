# TestForge

TestForge 是基于 Python 3.12 和 LangGraph 的 API 测试工作流骨架。

## 安装与运行

在仓库根目录运行：

```sh
uv sync --locked --python 3.12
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

## 导入本地 OpenAPI

```sh
uv run --offline testforge generate-api-tests --openapi examples/openapi.yaml --scope /users
uv run --offline testforge generate-api-tests --openapi examples/openapi.yaml --scope /users --resume approve
uv run --offline testforge generate-api-tests --openapi examples/openapi.yaml --scope /users/42
```

第一条输出 `awaiting_review`，清单包含 `GET /users` 和 `GET /users/{id}`，不包含
`GET /users2`。第二条在同一进程内批准并完成模拟执行。第三条因 scope 未命中而以
退出码 1 失败，不会回退到 demo。

只接受本地普通文件（UTF-8 的 `.json`、`.yaml` 或 `.yml`），版本为 OpenAPI 3.0.x
或 3.1.x。`$ref` 只支持本文件内 `#/…` JSON Pointer，不读取其他文件或 URL，
也不会请求 `servers`。省略 `--scope` 或指定 `/` 时选择全部接口。可重复指定 scope，
每项都必须匹配；匹配区分大小写，忽略非根路径尾斜杠，按完整模板段匹配相等路径或
后代（如 `/users/{id}` 不匹配 `/users/42` 或 `/users/{name}`）。

## 测试与静态检查

```sh
uv run --offline pytest
uv run --offline ruff format --check src tests
uv run --offline ruff check src tests
uv run --offline pylint src/testforge tests
```

## 当前范围

- 已实现：本地 OpenAPI 导入、领域模型、主图、人工审核、中断恢复、独立重试上限和离线 stub。
- 未实现：任意项目源码解析、完整 OpenAPI/JSON Schema 验证、LLM 请求、HTTP 测试、生成代码执行、数据库或容器沙箱。
- 后续接入：真实 LLM、pytest/httpx 代码生成、隔离执行器、Postgres
  checkpointer、失败归因和维护图。

参见 [工作流与扩展边界](docs/api-test-workflow.md)。
