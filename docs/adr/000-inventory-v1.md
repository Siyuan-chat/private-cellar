# ADR-00 · 库存契约 v1（M1a-1 已采纳）

依据 M1 Planning Draft v1.1 §6、§23、§25 和 M0 8113b3eeeb157cf831d54448cb38793719de80a3。响应 schema_version、命令 command_schema_version、事件 payload_version、SQLite user_version 独立演进。本阶段均为 1。请求追踪 ID 不参与幂等。服务端上下文不接受命令体提供的身份或批准。M0 的命令与瓶对象继续作为内部领域类型，边界显式选字段。

* InventoryCommandV1 保留 action、idempotency_key、capacity、wine、vintage、slots、bottle_id、expected_version、destination。缺省 slots 是空元组，其他可选字段为 None。按原字段值执行 Python json.dumps(sort_keys=True)，保留默认空格、ASCII 转义、null 和数组顺序，再取 UTF-8 字节的 SHA-256 十六进制。不得做 Unicode 归一化或去空白。
* BottleProjectionV1 仅含 id、release_id、wine、vintage、slot、state、version。InventoryEventPayloadV1 初始化仅含 capacity，其余为上述逐瓶投影。InventoryReceiptResultV1 仅含 command_id、顺序不变的 bottles 和历史 counts（held、sealed、occupied）。核验按 JSON 值比较，拒绝未知持久字段。补充资料只进入独立视图。
* 当前 CLI 使用本机上下文和独立 QuerySpec。响应保留 M0 字段，写响应新增顶层 command_schema_version，错误追加 recovery_action。retryable 兼容旧语义，不能单独作为原样重试许可。仅 DATABASE_BUSY 可有限次原键重试，陈旧或过期须刷新提案并重新确认。完整性错误停止写入，不返回回执。
* 人为改变 command、event 或 receipt 的持久格式必须另立版本。基线黄金值与真实旧程序行为分别通过固定摘要、固定提交源码生成旧库及新 wheel 跨读验证。拒绝把新实现自行生成的预期值当作兼容证据。

不升级数据库。回退时停用新进程并切换回封版包。兼容验证覆盖封版程序回读新增历史。保留旧版拒绝未来版本的测试，未来支持 v2 时另测伪升级及旧程序拒绝新库。
