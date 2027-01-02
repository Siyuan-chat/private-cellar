# M1b-1 本地接口契约

仅监听 127.0.0.1，固定校验 Host。静态资源以外的所有请求都使用 /api/v1 前缀和 X-Cellar: 1。浏览器 Origin 必须精确匹配，浏览器写入及 Owner 调用必需同源。受限原生客户端不发 Origin。拒绝跨源预检，不使用 Cookie。POST 仅接受 UTF-8 JSON 对象，最多 64 KiB，禁止重复键。成功响应有 request_id、schema_version、data，失败有受控 error。禁止传角色和路径。

* POST /session/owner 用可信终端一次性 code 换取 Owner Bearer。POST /session/client 用 Owner 单独签发的一次性 code 换取受限 Bearer。令牌不进 URL、日志或浏览器持久存储。POST /logout 退出。
* GET /health 只说明进程存活。GET /capabilities、/inventory、/inventory/{id}、/inventory/counts、/locations、/history 遵循当前权限。POST /proposals 提交 command 对象和可选 refresh。GET /proposals/{id}、/operations/{id}、/operations/{id}/result 用 X-Cellar-Key 传原幂等键的 UTF-8 百分号编码。
* Owner 专用 GET /owner/approvals、/owner/approvals/{id}、/owner/clients、/owner/results。POST /owner/approvals/{id}/approve-execute 或 /reject 提交 proposal_digest，必须对应服务端原提案。POST /owner/clients 签发配对码，/owner/clients/{id}/connect 复核指定登记后签发重连码，/owner/clients/{id}/revoke 撤权，/owner/storage/verify 核验库存。没有受限提交入口。

## 运行与恢复

* 本机终端启动方式见 README。使用系统钥匙串或 Secret Service，权限和故障边界沿用 [ADR-02](adr/002-local-identity.md)。启动码只直接写入控制终端，120 秒有效且仅可兑换一次。每次启动随机分配端口，可用 --port 指定本机端口。禁止转发或代理。静态页面不含会话材料。
* Owner 使用审批台的客户端页选择最小权限后生成配对码。只通过受保护的本地通道交付给对应客户端。受限程序以 {"code":"…"} 向 /api/v1/session/client 发起 POST。成功后将 data.token 仅留在内存，请求头使用 Authorization: Bearer 加空格及该令牌。重启后由 Owner 核对客户端 ID、代次及范围后签发重连码。重新配对不会继承旧回执。不要将码或令牌写入脚本、命令行、日志、URL 或浏览器存储。
* 两种会话各 900 秒。关闭页面不注销，使用退出按钮或停服。刷新页面须重新获取终端码。Owner 和受限客户端均需 X-Cellar 请求头，浏览器 POST 需精确 Origin，Owner GET 允许浏览器以同源 Sec-Fetch-Site 代替缺失的 Origin。跨站页面不能靠隐藏表单提交审批。无 CORS 放行，禁止 iframe，禁缓存，用户文本按文本节点渲染。仅可信宿主能访问登记和本机终端，不能抵御同账户恶意代码、扩展或受控浏览器。
* 示例请求体为 `{"command":{"action":"receive","idempotency_key":"demo","wine":"合成","vintage":"NV","slots":[1,2]}}`。提案需 inventory.read、inventory.preview，收货和移动还需 inventory.location.read。查询状态与结果需要 result.read、inventory.read 和相同身份。授权范围见[审批契约](approval.md)。原 GET 接口查询完整快照，拒绝 URL 查询参数。M1b-2 增加[受控筛选与分页](mcp.md)。健康接口只返回运行状态及 verified=false，Owner 单独核验。返回的历史数量对应提交版本。
* Owner 在待审批页刷新，核对请求人、客户端、实际酒瓶、版本、格位、数量及倒计时。页面以服务端的完整视图为准，点击只发送原摘要，服务再次取回原提案核对并执行。冲突或过期须重新提案。断响应后先到执行记录按操作 ID 核对。受限客户端携带原 ID 和业务键查结果。找不到、无权和错配均不提供私人结果。重启未提交提案失效，不自动重试。异常时按 [ADR-01](adr/001-request-recovery.md) 处置。
* 本阶段限小规模单用户使用。静态资源固定白名单，HTTP 每连接一次请求、5 秒套接字超时、24 个并发处理槽位。无请求日志。标准库 HTTP 实现仅用于回环环境。尚未开放局域网和社区服务。

## 工具与验收

Python 服务仅用标准库。frontend/package-lock.json 固定 React 与 React DOM（MIT，页面组件）、TypeScript（Apache-2.0，类型检查）、React 类型声明（MIT）、Vite（MIT，打包）、Prettier（MIT，格式化）和 playwright-core（Apache-2.0，浏览器测试）。React 相关许可随 wheel 打包。构建目录 cellar/web 由 Vite 生成，不入 Git。仅安装 Python 源码而未构建前端时，审批台报 UI_NOT_BUILT，独立 CLI 仍可用。

CI 单独启动仅 lo 可用的 Linux 网络命名空间，降权后运行 tests/http_offline.sh。tests/launcher.py 在临时 HOME 和伪终端运行已安装入口，替换系统存储。tests/loopback.py 覆盖 B07、B08、B10、B15、B16、角色伪造、位置权限边界、退出、健康状态、重复审批及重启。tests/browser.py 与 browser.cjs 使用临时 Chrome 配置，验证 390 和 1200 像素布局、恶意文本、过期、拒绝、提交后丢弃浏览器响应、历史恢复、冲突、核验及退出。真实系统凭据后端未实测。完整分页、差分和三入口对照留给后续工作包。
