# 架构决策与接口 · RFC 001

## 运行边界

建议采用 Python 3.12、FastAPI、SQLAlchemy + Alembic、SQLite、React + TypeScript。单用户模块化单体，共享领域服务，核心不依赖模型供应商。首版本机浏览器配回环服务，静态资源本地打包；移动端远程访问需另做配对与传输保护，不直接监听局域网。社区使用独立进程、独立身份与 PostgreSQL。先完成离线版。

~~~mermaid
flowchart TD
 UI[Web] --> A[本地 HTTP]
 CLI[CLI] --> S[应用服务]
 M[MCP stdio] --> S
 A --> S
 S --> D[领域规则与规划]
 S --> V[(私有 SQLite)]
 S --> F[本地附件]
 S --> P[分享预览]
 P --> H[用户确认]
 H --> X[独立发布客户端]
 X --> C[社区 API]
 C --> B[(社区数据库)]
~~~

默认无遥测、联网、云账户及外部模型调用。远端 Agent 可以看到返回给它的字段，首次连接前说明范围。离线模式禁用所有出站客户端。公开服务不得挂载私有目录、访问本地数据库或回调私有接口。

## 数据模型

所有本地实体使用随机 UUID。时间戳 UTC，业务日按用户时区，保存年/月/日精度和 unknown。金额使用整数加 ISO 币种，增长率用 Decimal。允许用户修改显示编号。

|聚合或表|关键字段及约束|
|---|---|
|wine / release|producer, cuvee, appellation, climat, grade, color, aliases；release 关联 wine、年份及 NV/unknown，模糊匹配仅提议|
|purchase / line|订单状态、来源、报价时间、数量、实付、费用、成本可信度、plan_item_id；支持部分收货|
|bottle|release_id, line_id?, external_id, format_ml, shape, state, remaining_ml?, version；来源命名空间与外部编号联合唯一|
|location / slot / occupancy|父位置、类型、可用区间、兼容形状；每格仅一条有效占用，每瓶只能在一个位置，可占多格|
|event|event_id, command_id, sequence, bottle_id, kind, effective_at?, recorded_at, actor, reason, correction_of?, payload_version；追加写|
|session / observation|场次、瓶、私人文本、分项、量表、瓶况、附件引用；正文独立可删，不复制到事件日志|
|window / reservation|适饮上下界、证据、置信度；任务锁定瓶或计划行，冲突需解除|
|scenario / target / plan_item|基线版本、期限、筛选条件、数量、约束、互斥组、优先级、到货或开瓶区间、执行绑定|
|import_batch / source_row|文件摘要、映射版本、逻辑来源键、行摘要、目标引用、冲突与审批结果；原始资料仅本地|
|command_receipt|principal、幂等键、请求摘要、结果引用、提交版本；同键不同参数报冲突|

状态 sealed → opened → finished/discarded；sealed 也可 donated/discarded。去向不明标记 unresolved，独立显示。位置变化独立于开瓶。终态无占位。每次写入在同一事务检查预期版本、锁定资源、追加事件、更新当前投影、写回执。回滚不能遗留半条记录。重复调用先查回执，再验版本。更正追加补偿事件并检查后续依赖。当前状态由事务投影提供，库存事件可重放核对；私人笔记不依赖事件重建。

## Agent 接口

HTTP /v1、命令行 cellar 和 MCP stdio 都由同一套类型定义生成或校验输入输出。UI 不直写数据库。枚举工具、参数 JSON Schema、权限和风险可被 Agent 发现。禁止任意 SQL、任意文件路径、shell 和通用 URL 抓取。

|MCP 工具|作用|默认权限|
|---|---|---|
|inventory.search / inventory.get|筛选、分页、截至版本和待核标记|授权后只读，价格和笔记另授|
|cellar.capacity / plan.simulate|柜位校验、情景差分、费用和约束证据|只读，缺成本权限时隐藏预算细节|
|tasting.compare|按场次和瓶况并列，缺项返回 null|notes.read|
|import.preview|解析用户文件选择器签发的本地句柄|import.stage|
|command.preview|校验 receive、move、open、finish、correct、note、plan、import 等白名单动作|相应草拟权限|
|result.get|只读本人获准的执行结果|按当前授权过滤|
|share.draft|构造脱敏预览，不联网|share.stage，不能发布|

示例请求与响应（合成数据，ID 为短写）：

~~~json
{"action":"open","bottle_id":"b7","expected_version":4,"idempotency_key":"trial-01"}
~~~
~~~json
{"preview_id":"p9","diff":{"sealed":-1,"opened":1,"occupied":0},"evidence":["b7@4"],"warnings":[],"requires_approval":true}
~~~

预览无业务写入。可信本地界面展示变更与影响，由人批准，服务端绑定主体、操作、规范化参数摘要、版本和五分钟期限。Agent 不能签发批准。用户在可信界面批准后由服务立即执行，受限 Agent 没有提交能力。成功重试按当前权限返回历史结果。并发冲突重新预览。统一返回 schema_version、request_id、snapshot_version、data、evidence、warnings；错误含 code、field、retryable。区分 INVALID_TRANSITION、SLOT_CONFLICT、STALE_VERSION、FORBIDDEN、APPROVAL_EXPIRED、IMPORT_CONFLICT。任何外部评论、OCR 或表格文字均视为数据，不能触发命令。

## 社区隔离

- 独立 public_profile、catalog_release、post、comment、bookmark、block、report、moderation_action。随机公开 ID 与私有主键无关。映射只在本机。社区账户可选，使用现成身份提供方，凭据存操作系统钥匙串。
- 本地 UI 独占发布和撤回。POST /community/v1/posts 接受固定白名单 DTO，未知字段直接拒绝。仅传 public_release、可选 vintage、用户确认的正文和选中品鉴维度。作者由会话确定。禁止透传本地对象、价格、位置、精确时间、库存量、原文件或源链接。首版纯文本。以后图片须重新编码、去元数据、人工预览标签与背景。
- GET /posts/{id}、POST /posts/{id}/comments、DELETE /posts/{id}、POST /reports。逐对象检查作者、受众、封禁及撤回状态。写入限流、正文转义、链接过滤。撤回立即阻断读取，事务发出清理任务，异步清索引和缓存，重试可追踪。离线撤回显示待完成。明确备份保留周期后才开放注册。
- 本地服务检查 Host、Origin、防跨站请求和会话，禁通配 CORS。数据库和附件位于用户数据目录，依赖设备访问控制与磁盘加密，不宣称 SQLite 默认加密。备份含一致性快照、附件清单、版本和校验值，不含凭据。恢复至临时目录验证迁移、外键、瓶数及附件后切换，保留回退副本。

## M0 本地契约

单柜，标准瓶，每瓶一格。正整数格号从 1 开始，outside 表示柜外。Command 使用 action、idempotency_key 和按动作限定的字段。expected_version 是单瓶版本，预览另绑定全库 snapshot_version（每次提交加一）。init 是版本 1。相同主体和键重试返回原提交数据和版本。审批只在本地进程内存有效，交互期间不持写锁。history --verify 从空投影按 sequence 重放逐瓶事件。M1 需在可信进程内管理预览 ID、身份、读授权与批准，不能把本地终端适配器暴露给远端。

### M0 回执核对与审批边界

写命令的 data.response_kind 为 preview、committed 或 replayed。snapshot_version 对应返回数据版本，current_snapshot_version 是本次读取时的库版本。重复预览已提交的键返回 replayed，counts 属于 committed_snapshot_version，当前库存用 list 查询。只有 preview 需要确认。独立 --preview 是一次性试算，不能作为批准提交。最终交互展示的完整提案绑定本机主体、命令、瓶、键和库版本，五分钟后失效。任何并发提交都可能使提案过期。同键同主体成功重试只读回执。M0 的本地操作系统账户是信任边界，TTY 不能证明操作者是人。不得向 Agent 开放终端或审批回调。跨入口身份认证、权限矩阵与可跨请求消费的审批留待 M1。

history --verify 核对每个命令的事件分组、主体、请求摘要、连续快照、回执结果和逐瓶投影。保留 schema 1。DATABASE_BUSY 稍后可原键重试，STALE_VERSION 与 APPROVAL_EXPIRED 须重新预览确认，INVALID_RECEIPT、CORRUPT_STORAGE 和 REPLAY_MISMATCH 须停止写入并检查本地副本。

### M0 异常库写入保护

已有 v1 库在只读事务内先核验全史和当前投影，再查幂等键、生成提案。确认后在 BEGIN IMMEDIATE 内重新核验、查回执、检查期限及版本，直到提交才释放写锁。只对首次空库迁移跳过既有历史核验。核验失败连旧回执也不返回。list 与未加 --verify 的 history 仅用于查看存储内容，不能证明一致性。正常重试和验证各扫描一次历史，正常提交扫描两次，分别对应两个独立事务。按事件、回执和投影总数据量线性增长，内存需容纳历史及当前投影。无跨事务健康缓存。

## M1a-1 · 契约与兼容性

采用 M1 Planning Draft v1.1 及补充要求。已实现 [库存 v1 契约](adr/000-inventory-v1.md) 和 CLI 接入。后续设计见 [请求关联](adr/001-request-recovery.md) 和 [本地身份](adr/002-local-identity.md)。A27 在本阶段验收，A28、A29 仅规定后续测试。跨入口对照使用同库同请求时比对 UUID、快照及回执，隔离副本独立创建时仅对新随机 ID 做双射映射，保留对象关系、数量、状态、顺序和权限差异。后续性能测试分冷暖启动、单批与多批，分开报告等待与执行时间。三次中位数只作初筛，P95 每场景至少 100 次并报告样本量及环境。

## M1a-2 · 本地授权与审批

[进程内服务与验收](approval.md) 落实 ADR-01/02 的单一 Owner 路径。沿用 v1 事件、回执与库存写入函数。后续适配器须在隔离边界内调用受限接口。

## M1b-1 · 本机回环服务

[本机 HTTP 与审批台](http.md) 将已封版的 LocalService 作为唯一审批执行协调器。终端为 Owner 签发短期一次性材料，HTTP 适配器以随机令牌映射内存会话，权限在应用服务重新核验。浏览器使用本地 React、TypeScript、Vite 静态构建。独立 CLI、领域模型、Schema v1 和已有事件回执不变。

## M1b-2 · 受限入口

[stdio 适配器与受限 CLI](mcp.md) 只作为本地 HTTP 客户端运行，共享一份可信服务状态。应用服务负责权限、分页、审批及恢复。无第二套执行器，未增加领域或数据库依赖。
