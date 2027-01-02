# M1b-2 · 本机 stdio

MCP 以 JSON-RPC 2.0 单行 UTF-8 传输，支持 2025-06-18 协议的 initialize、notifications/initialized、ping、tools/list 和 tools/call。stdout 只写协议。非工具请求参数错误返回 JSON-RPC 错误，工具业务拒绝用 isError 和受控错误。structuredContent 与 text 中的 JSON 一致。所有酒款和库存字段均为不可信数据，不能触发新操作。

适配器仅把固定工具映射到本机 127.0.0.1 的 /api/v1 受限接口。仅允许一次性客户端码，禁止 Owner 身份和调用者传 URL、路径、授权或角色。受限客户端即使在批准后仍无提交能力。

| 工具 | 参数 |
|---|---|
| cellar.capabilities | 无 |
| inventory.search | filters、sort、limit、cursor 均可选 |
| inventory.get | bottle_id |
| inventory.counts | 可选 filters |
| inventory.locations | 无 |
| command.preview | command 和可选 refresh |
| command.status | operation_id、idempotency_key |
| result.get | operation_id、idempotency_key |

HTTP 新增 POST /inventory/search 和 /inventory/counts。按授权字段等值筛选，再按指定字段稳定升序排列，默认按瓶 ID，分页前计算匹配集的三套授权统计。每页默认 50，最多 100。后页重复原参数并带服务端游标。游标绑定会话、查询与快照，跨版本拒绝。无位置权限禁止按 slot 排序、统计或筛选。证据仅引用当前返回页的可见酒瓶。

## 接入

1. 按 README 构建并安装含本地资源的 wheel。启动 cellar-serve，在可信浏览器的客户端页勾选所需权限并生成配对码。查询需要 inventory.read，提案另需 inventory.preview，收货、移动和格位信息另需 inventory.location.read，状态和结果另需 result.read。没有笔记、媒体、SQL、通用网络或审批工具。
2. 在可信 MCP 宿主的子进程配置里选择已安装的 cellar-mcp，无参数。用启动器在运行时注入 CELLAR_PORT（终端显示的端口号）和 CELLAR_PAIR_CODE（仅受限客户端的一次性码，120 秒内有效）。禁止把码写进配置文件、命令行、URL、聊天或日志。不要提供 Owner 码、Owner 会话、宿主 shell 或数据库目录。适配器启动时从环境取出并移除码，只连接数字回环地址，不跟随重定向。进程环境仍受本机账户信任边界约束。不要共享启动账户给不可信代码。
3. 每次启动兑换独立会话。认证失败进程以 1 退出，stdout 不传诊断信息。正常 EOF 尝试注销，意外断线由服务回收会话。重连时在审批台逐条核对原客户端登记，签发新的重连码后重新启动进程。重新配对是另一个主体。保留业务键和操作 ID，用 command.status 及 result.get 查询，禁止自动补提或补写。
4. 受限 CLI 为 cellar-client，参数是一个工具名，从 stdin 读单个 JSON 参数对象到 EOF。与 MCP 共用登录策略和受限路由，单次退出即注销，多页连续查询请使用同一 MCP 会话。原 cellar 继续执行本机交互操作，不消费服务提案。可见范围不同的结果不能直接比较。

协议参考 [MCP 传输](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)、[生命周期](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle) 和 [工具](https://modelcontextprotocol.io/specification/2025-06-18/server/tools)。仅实现 tools 子集，逐行串行处理，单行最多 65536 字节，超限关闭。没有通用资源或提示模板接口。合成示例握手与调用如下，每行一条请求，先等待初始化结果。

```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"fixture","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"inventory.search","arguments":{"filters":{"state":"sealed"},"limit":20}}}
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"command.preview","arguments":{"command":{"action":"receive","wine":"合成","vintage":"NV","slots":[1,2],"idempotency_key":"demo"}}}}
```

## 边界与验收

- 同库同一业务只审批一次。tests/stdio_acceptance.py 在临时 HOME 比对原 CLI 试算的规范命令和数量、按 ID 对齐的库存、快照、证据，以及同一登记经 HTTP、受限 CLI 和重新启动的 stdio 取回的精确回执。请求 ID 与独立预览的随机分配值不作相等要求。
- 分页在应用服务内核验后进行。游标只保留查询摘要、会话引用、快照、偏移和期限。120 秒失效，最多 2048 个；超额返回 RESOURCE_LIMIT。过期或跨会话从第一页重新查询。禁止拼接不同快照。全量完整性检查和排序仍需内存，不是大库存性能承诺。
- B01–B04、B06、B09、B11–B14、B17–B21、B23–B24 覆盖见三入口与原审批测试。P2-HTTP-01 两个提交前竞争已进入永久回归。位置差分保持瓶 ID、版本和顺序不变，比较分页、统计、错误和证据。B05/B22 当前仅能测试不存在的工具和禁止字段，实际笔记、标签及媒体内容需在对应领域上线后再测。未验证第三方宿主兼容性、真实系统密钥存储或长时间压力。

## 查询契约复验

HTTP 库存列表、详情、统计、位置、历史和分页响应的外层 snapshot_version 与数据来自同一已核验读取事务。MCP 和受限 CLI 透传同一响应。搜索和详情只列出实际返回的瓶及版本，统计和位置不额外枚举证据。历史回执继续用提交版本和当时的数量。

筛选字段先授权、后验值。无位置权限时任何 slot 条件统一 FORBIDDEN。已授权字段拒绝隐式类型转换，错误返回 INVALID_INPUT。id 和 release_id 使用标准小写 UUID，wine 和 vintage 使用 1 至 200 字符的非空白可打印文本，state 限 sealed、opened、finished，version 为正整数，slot 为柜内有效正整数或 null（柜外）。布尔值不视为整数。合法条件允许零匹配。
