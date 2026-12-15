# JohnRouter 的 Codex 自动审批模型池

本仓库 `review-pool-johnrouter-plugin` 包含审批池配置和可选的 `guardian-alias` 插件。插件独立构建、运行和发布，通过 JohnRouter HTTP 插件协议 v1 接入。仓库名统一采用 `<功能名>-johnrouter-plugin`，John 通过插件地址和清单识别插件。

**把 `codex-auto-review` 当作稳定的模型别名。** Codex 决定这次请求用于自动审批，John 挑选可用上游，选中的上游用自己的 `model_map` 指定实际模型。改模型或加账号只动 John 配置。

```text
普通会话 / 手动代码审查 ──→ 原模型路由
Codex 自动审批 ──→ codex-auto-review ──→ John 候选链
                                         ├── deepseek → deepseek-flash
                                         └── codex    → codex-auto-review
```

## 先配置路由

两个 TOML 片段二选一。示例采用默认的 `failover` 策略，假定已有名为 `codex` 的上游可接收 `codex-auto-review`。如果没有这个上游，从列表删除它，或换成另一个支持 Responses 的上游并为它配置自己的映射。

- 推荐 [group.toml](group.toml)。`["group:reviewers", "codex"]` 在配置加载时按上游名排序展开组内成员，再接上备用上游。添加成员只需给上游设置 `group = "reviewers"` 和各自的映射。删除最后一个成员时需同时删除空组引用，否则加载报错。
- [pool.toml](pool.toml) 直接指定 `["deepseek", "codex"]`，适合固定顺序，或上游已有其他分组的情况。John 每个上游只有一个 `group` 字段。

将别名路由合并到已有的 `[routes]`，保留普通会话的路由和 `default_upstreams`。复用 DeepSeek 上游时，在原有 `model_map` 增加一条映射，使用分组方案时再设置组名。不要重复声明 TOML 表或覆盖已有映射。新建上游时替换密钥占位符，密钥只放在 John。

示例的 `allowed_models` 只允许带该别名的模型请求。复用上游时保留原有权限。已启用白名单的客户端和候选上游都需允许 `codex-auto-review`。未限制模型的上游可继续保持原配置。

John 的路由按模型名匹配，直接请求这个别名也会进入池。候选只应包括获准接收审批材料、能执行同一审批协议的模型。不要把发现接口列出的全部模型自动加入。每个候选都可能收到审批上下文，例如命令、工作区路径、代码片段和用户指令。

## 怎样让 Codex 发出这个别名

1. 已收到 `model = "codex-auto-review"` 时，直接使用路由，无需插件。
2. 能管理 Codex 模型目录时，沿用 [Magpie 的做法](https://github.com/yetone/magpie/blob/main/internal/codexcat/codexcat.go)。在需要分流的**会话模型条目**上设置 `"auto_review_model_override": "codex-auto-review"`，保留条目其他字段。这是模型目录 JSON 字段。Codex 的 `review_model` 用于手动代码审查。John 的普通模型列表也不会自动配置该字段。
3. 无法管理目录且审批没有使用该别名时，可启用 [guardian-alias](src/main.rs)。这个可选的本地 HTTP 插件精确匹配 `POST /v1/responses` 和请求头 `x-openai-subagent: guardian`，返回 `{"action":"continue","model":"codex-auto-review"}`。普通请求、手动 `/review`、`/v1/responses/compact` 及已使用该别名的请求保持原样。缺少模型或模型名空白的 Guardian 请求返回 400。

审批仍由 Codex 发起并解释结果。插件不读取提示词做分类，不持有模型凭据，不发起推理，也不决定批准或拒绝。路由只处理上游可用性。审批拒绝是有效结果，不能触发换模型重审。

## 可选插件的运行方式

在插件仓库根目录用支持 Rust 2024 的工具链运行下列命令。NixOS 上可用 `nix-shell -p cargo rustc rustfmt clippy` 取得编译工具。编译和单元测试无需 JohnRouter 源码。

```sh
cargo fmt --check && cargo clippy --all-targets -- -D warnings
cargo test --locked
cargo run --locked
```

插件监听 `127.0.0.1:17831`，需和 John 共享网络命名空间。启动后合并 [plugin.toml](plugin.toml)。John 可通过 `GET /manifest` 检查插件。停用时先从 John 移除插件配置，再停止进程。

**使用成本和边界**

- 当前 John 会先将所有订阅该钩子的请求连同可解析的 JSON 正文发给插件。插件只反序列化方法、路径、子代理头和模型名。大请求仍有缓冲和传输开销。插件的 256 MiB 上限针对整个钩子消息。
- 示例选择 `fail_closed`，插件故障会让经过此钩子的普通请求也失败。能在客户端固定别名时优先用前两种方式。
- John 在插件改写后执行客户端模型白名单检查，日志的 `model` 也变为别名，`mapped_model` 记录实际改写目标。要求按原始模型授权或保留原始模型记录的场景应使用客户端直接指定别名的方案。子代理头只用于分流，不能作为授权依据。
- 原型仅覆盖该 HTTP 入口。它不处理 WebSocket，也不根据正文、关键词或缺失的请求头猜用途。

## 池的调度与失败语义

John 复用现有的候选过滤、冷却、并发、RPM、会话亲和及故障转移。全局策略和亲和可能影响顺序。不要为了这个池改变其他业务的全局策略。

| 情况 | John 的行为 |
| --- | --- |
| 首选正常 | 仅改写顶层模型，透传输入、工具、结构化输出要求及响应流 |
| 模型返回 `{"outcome":"deny"}` 并正常完成 | 原样返回，不请求其他候选 |
| 首选禁用或并发已满 | 有空闲候选时交给它 |
| 首选返回 429 或 5xx | 对可重放请求按现有规则尝试下一候选，从原请求独立映射 |
| 普通 400、413、415、422 | 原样返回，不跨候选重试 |
| 精确路由的候选全部禁用 | 返回 503，不走默认对话上游 |
| 两个候选分别返回 503、502 | 在未提前发送响应头的测试中返回最后的 502 |
| 已输出部分 SSE 后断流 | 保留已发内容，记为上游错误，不再发起第二次审批 |

路由匹配失败才可能走默认链，务必保留精确路由。可用管理接口 `POST /_admin/route-test` 提交 `{"model":"codex-auto-review"}`，检查 `matched_rule` 和各候选的 `mapped_model`、`status`。该模拟不调用插件或供应商。

## 何时才需要改 John

目前同一别名在同一上游只能映射到一个模型。多个账号各用一个实际模型，现有分组足够。如果需要同一账号下的 Flash 和 Pro 同时入池，建议让路由候选可携带目标模型，按（上游、模型）去重，账号并发和 RPM 继续共享，模型限流按实际模型隔离。届时也应让路由模拟与真实请求共用相同解析结果。当前原型没有引入这层结构。

## 验证范围

核对了 Codex CLI `0.177.3` 的模型选择、HTTP 请求头和审批输出格式。独立插件通过格式、Clippy 和单元测试。JohnRouter `v26.45.7`（`f75f613`）的隔离副本通过 20 个相关回归测试，涵盖模型映射、调度、插件和 SSE 故障转移。

固定列表与分组各通过 11 个本地模拟场景，共 22 个，覆盖固定别名、仅备用可用、流中断、明确拒绝、429、400、全部禁用、全部故障、插件分流、普通会话和手动审查。同时检查了白名单、日志、路由模拟和插件清单。

可以用 [smoke.py](smoke.py) 单独复测组内切换。在 Unix 上从本目录执行 `python3 smoke.py /path/to/john-router`，传入编译好的 John 二进制文件。脚本使用 Python 标准库、原始示例 [group.toml](group.toml)、临时配置和本地随机端口，自行启停测试实例，无需运行插件或准备密钥。

这个测试让模拟的 Flash 返回 429，确认 John 将同一别名映射到第二个上游的 Pro。冷却期间下一次审批直接使用 Pro，普通会话仍走原路由。热重载移除 Pro 后，下一次审批走备用上游。

[DeepSeek 官方文档](https://api-docs.deepseek.com/guides/responses_api/) 声明支持 Responses 和 SSE，且有无状态等兼容性限制。John 的普通 Bearer 上游保留请求路径 `/v1/responses`。测试未连接真实 DeepSeek，生产接入前仍需用合成材料确认目标服务的路径、工具、结构化输出和审批质量。只提供 Chat Completions 的上游需要单独的协议适配。

参考 [Magpie 分组](https://github.com/yetone/magpie#routing-groups)、[Magpie 审批模型讨论](https://github.com/yetone/magpie/issues/938)、[Codex 模型选择](https://github.com/openai/codex/blob/rust-v0.177.3/codex-rs/ext/guardian-reviewer/src/model.rs) 和 [DeepSeek 的 Codex 配置](https://api-docs.deepseek.com/quick_start/agent_integrations/codex/)。
