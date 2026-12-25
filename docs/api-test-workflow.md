# API 测试工作流

下图按 LangGraph 主图中的节点和条件边绘制。

```mermaid
flowchart TD
    S([START]) --> analyze_project
    analyze_project --> plan_tests
    plan_tests --> generate_cases
    generate_cases --> validate_cases
    validate_cases -->|有效| review_cases
    validate_cases -->|无效且可重试| generate_cases
    validate_cases -->|用尽重试：blocked| summarize_result
    review_cases -->|approve| generate_code
    review_cases -->|edit| validate_cases
    review_cases -->|reject 或决策无效| summarize_result
    generate_code --> static_check
    static_check -->|通过| execute_tests
    static_check -->|不通过且可重试| generate_code
    static_check -->|用尽重试或适配器错误| summarize_result
    analyze_project -.->|适配器错误| summarize_result
    plan_tests -.->|适配器错误| summarize_result
    generate_cases -.->|适配器错误| summarize_result
    generate_code -.->|适配器错误| summarize_result
    execute_tests --> summarize_result
    summarize_result --> E([END])
```

## 节点与状态

- `analyze_project` 产生项目画像和符号接口；`plan_tests` 和 `generate_cases` 产生结构化计划
  和用例；`validate_cases` 校验 ID、断言、接口引用和来源关联。
- `review_cases` 通过 `interrupt()` 暂停，并携带任务 ID、计划和用例。批准后，`generate_code`
  保存不含可执行代码的描述符；`static_check` 比对已审核的用例 ID；`execute_tests` 模拟
  执行计数；`summarize_result` 组装终态结果。
- 输入包含 `task_id`、`objective`、`scope` 及两种重试上限。中间状态包含 `project_profile`、
  `api_specs`、`test_plan`、`cases`、`review_decision`、`status`、`case_retries`、
  `code_retries` 和 `errors`。节点显式覆盖字段或追加错误，不使用隐式列表合并。
- `generated_files` 仅存产物引用；`run_ref` 和 `run_summary` 仅存运行引用及计数。State
  不保存源码、完整日志、原始模型消息或适配器实例。
- 两种重试上限默认均为 2，允许 0 到 10，不计首次尝试。用例校验耗尽为 `blocked`，
  静态检查耗尽为 `failed`。适配器异常进入 `failed`。

## 本地 OpenAPI 分析

- 不传 `--openapi` 时沿用 `/health` 离线演示；显式提供本地文件时，应用服务使用
  导入分析器。CLI 也可用 `--openapi` 搭配 `--task-file`；导入任务省略 `scope` 时
  选择全部操作，原 demo 的任务文件仍要求 `scope`。
- `project_profile.openapi` 记录文件路径、OpenAPI 版本和 `info.version`。
  `api_specs` 按原路径和大写方法排序，每项以 `METHOD /path` 为 ID，保留来源位置、
  可选 operationId、标签、参数位置/必填/Schema 摘要、请求体与响应媒体类型、响应码
  和有效鉴权要求。审核计划与占位用例只引用选中接口；状态不包含源文件全文、样例值或堆栈。
- 先校验整份文档内的 `$ref`，再筛选 scope。支持 JSON Pointer 转义与可定位的递归
  Schema 引用，保留引用而不展开；不支持外部引用、无目标的引用环或完整 JSON Schema 求值。
- `/` 为全部；`/users/` 等价于 `/users`，包括 `/users/{id}`，不包括 `/users2`；
  `/users/{id}` 不匹配具体路径 `/users/42`、不同变量名 `/users/{name}`。
  不接受 URL、空白、查询、片段及通配符。多项 scope 取并集并去重，每一项都要命中。
- 文件缺失、错误格式或版本、无效引用、空接口清单或 scope 未命中，均在
  `analyze_project` 终止。CLI 输出结构化失败（含来源、位置和原因），退出码为 1；
  命令行参数错误退出码为 2。导入失败不会生成计划、提示审核或退回 demo。
- 导入与审核不发起真实 HTTP，不连接 LLM 或数据库。即使批准，后续步骤也只生成
  本地占位描述符并模拟计数，不执行客户端代码。

## 审核与恢复

本地应用服务按 `thread_id=task_id` 查找内存检查点。可调用同一个 `ApiTestService`
实例的 `start`、`pending_review`、`resume` 和 `result`。图级调用使用同一个
`task_config(task_id)` 及 `Command(resume=decision)`：

| `action` | 数据 | 路由 |
| --- | --- | --- |
| `approve` | 无替换用例 | 生成描述符、静态检查、模拟执行 |
| `edit` | `edited_cases` 为完整结构化用例数组 | 替换并重新校验；通过后再次审核 |
| `reject` | 可选 `reason` | 进入 `rejected`，不生成或执行 |

非法决策不会进入生成；结构合法但引用无效的编辑走用例校验的有界重试路径。默认
检查点和产物仓库均仅存在于当前进程。

## 扩展边界

`api` 负责参数和输出；`service` 编排工作流并调用可替换的适配器；`repository`
只读取明确指定的本地普通文件。`ArtifactStore`
是产物仓库协议，不暴露底层存储模型；运行时允许注入其他 checkpointer。后续可替换
`ProjectAnalyzer`、`TestGenerator`、`TestExecutor` 和 `ArtifactStore`，真实接入仍需
单独确认输入契约、持久化和执行隔离。
