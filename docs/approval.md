# M1a-2 本地服务契约

仅可信启动器持有 LocalService，Owner 由系统秘密解锁。配对先在可信端检查客户端 ID 和权限，再确认签发一次性票据。受限调用方仅可通过 Client.call 调用 list、history、preview、result。禁止传身份、批准、执行参数。result 必须携带原 key 和操作 ID。命令重试经过原摘要比对，request_id 仅追踪。

权限默认空集。查询需 inventory.read，历史另需 inventory.history.read 且仅本人。提案另需 inventory.preview，收货和移动需 inventory.location.read。结果另需 result.read。无位置权限时只允许按公开字段排序筛选，隐藏格位、占位及移动历史。服务未支持的权限拒绝签发。审批只由可信会话核对完整视图后一次执行。有效期、刷新、撤销、重启和回执遵循 ADR-01/02。

## 可信宿主用法

先用原 CLI 初始化合成库。受保护的本地 Python 启动器持有库路径 path（Path 对象）及专用控制终端 tty（可读写 TTY 流）。仅首次登记传 create=True。下例为接口调用顺序，只有实际部署的可信宿主才应访问系统秘密存储。自动验收使用测试替身与伪终端。

```python
from cellar.approval import LocalService
from cellar.domain import Command
from cellar.terminal import pair, review

host = LocalService(path, create=True)
try:
    owner = host.unlock()
    scopes = ["inventory.read", "inventory.preview", "inventory.location.read", "result.read"]
    ticket = pair(host, owner, scopes, tty)
    client = host.connect(host.exchange(ticket))
    cmd = Command("receive", "demo", wine="合成", vintage="NV", slots=(1, 2))
    op = client.call("preview", command=cmd)["operation_id"]
    review(host, owner, op, tty)
    result = client.call("result", key="demo", operation_id=op)
finally:
    host.close()
```

* 仅向受限适配器开放 Client.call 白名单。不要把 Python 解释器、对象引用、终端或酒窖文件交给外部 Agent。进程内接口无法隔离任意代码执行。没有监听端口或后台任务。专用终端展示转义后的完整 JSON，输入 approve_execute 才执行，reject 拒绝，其他输入取消。TTY 不能证明点击者的身份。
* 配对窗口 120 秒，Owner 和客户端会话各 900 秒。配对后凭据由可信宿主管理。macOS 用 Security.framework，Linux 需要已解锁的 Secret Service 和系统 secret-tool。仅支持本地单路径普通文件。默认后端不可用时停止。登记目录在库旁，后缀 .authority，目录权限 0700，登记文件 0600，含随机身份、权限代次、验证值与认证标签。禁止复制登记、分叉服务或共享系统账号给不可信执行者。
* 重启用 LocalService(path)，unlock 后用 registrations(owner) 列出登记，Owner 核对客户端、权限和代次后调用 confirm_registration(owner, entry) 确认该条登记，随后通过 reconnect(owner, client_id) 从系统存储重新认证。revise(owner, client_id, scopes) 调整权限，省略 scopes 永久撤销。旧会话和旧提案因代次不符失效。logout(owner) 注销该 Owner 会话。更新中断残留 updating 时停止，保留目录给 Owner 核验，禁止自动删除标记或重置登记。系统密钥清理由 Owner 管理。
* 提案 300 秒，单调时钟执行期限，UTC 时间戳用于展示。相同命令复用待审提案，显式 refresh=True 重新分配，拒绝、取消、失效或回滚后必须刷新并再次确认。断响应先带原键与 ID 查询。全局串行执行与恢复，撤权用独立顺序锁，最终检查持锁到提交。即使发现结果未知也先等待上一事务结束并验证回执。恢复或切库前关闭服务。停服后恢复原库副本不恢复待审授权。无法防御同账户对登记与数据库同时回滚。
* 仅保证固定 Owner 归属，审批时间、点击人和提案摘要没有作为独立审计证据持久化。详见 ADR-01。每次操作均全史核验，待审计划保留内存快照，适用于本地小规模测试。尚未做吞吐量或真实系统凭据后端认证。

## 验收定位

tests/test_approval.py 的 A01–04、A06–20、A24–26、A28–29 及附加测试覆盖受限入口、审批、同键并发、五表与抢锁、提交两侧进程终止、重认证、降权过滤和同快照换库。A05、A21–23、A27 沿用契约与封版差分。tests/compat_m0.sh 用当前 wheel 的服务追加一次审批操作并以封版包回读。真实传输、GUI 和跨入口验收留待后续授权。

### 撤权失败的重启边界

授权变更先在已独占的锁文件写入并同步未完成标记，再修改内存登记和原子替换文件。新登记及目录同步完成后才清除标记。重启若发现锁文件非空或存在 updating，拒绝加载。若连首次持久写入都不可用，仅能保证当前进程停止服务，不能确认撤权成功。Owner 须隔离旧登记并核验持久状态后再恢复。

即使没有故障标记，每次重启存量登记也默认暂停。Owner 核对 registrations 后，逐条调用 confirm_registration(owner, entry) 才能重新认证。不得自动批量确认。对撤权未确定的条目执行 revise 永久撤销。故障标记存在时普通启动拒绝，Owner 核验后可从可信宿主显式调用 LocalService(path, revoke_all_on_recovery=True)，在独占锁内验证原登记和系统秘密，永久撤销所有存量客户端并同步后才解除隔离。须重新配对，原客户端的结果不会转授。库存不变。

服务调用时清理过期对象。待审最多 64 项。已提交只查回执，拒绝、取消、过期及失败仅保留最小索引直到刷新或停服。最多保留 4096 个未提交业务键，满额拒绝新键。撤权清除会话并释放待审快照。
