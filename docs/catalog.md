# 本机收藏管理

使用 Schema v2。Owner GET /api/v1/owner/catalog 返回整库收藏快照，含规则求值后的实瓶 ID、资料和图片引用。GET owner/catalog/thumb/{id} 或 original/{id} 仅按有效引用访问。受限客户端一律拒绝，不开放 MCP 和 CLI 收藏读取。沿用 Origin、X-Cellar、Bearer 与 no-store。

POST owner/catalog/preview 提交 snapshot_version、revision、command。命令 action 可为 metadata、location、place、tag、list、members、delete、media。显式冻结 IDs，采用全库库存快照与全域资料版本双重校验，比单瓶检查更保守。返回操作 ID、摘要、影响瓶及版本。POST owner/catalog/approve 只提交 id、digest，绑定同一 Owner 会话，五分钟过期。取消用 reject。拒绝或重启不落库。重复批准按操作 ID 和摘要查最小回执。图片只在本机内存暂存，摘要覆盖内容。正文不写入事件或日志。

## 边界及验证

图片最大 4 MiB、1600 万像素，不接受动画。原始文件可能包含 EXIF。正文和缩略图在本机数据库中随备份保留，普通删除只释放最后引用。智能列表采用 1 至 20 条规则合取，标签条件可选任一、全部或不包含。无 SQL、脚本或递归列表。整库读取适用于私人规模。库存命令仍由原审批队列执行，具体位置操作由收藏确认页执行。资料变化会令未确认的旧库存提案失效。每个 Owner 会话只保留一份收藏草稿，关闭未确认页面不会提交，草稿被下一份替换或到期清除。操作 ID 可在最近十次变更核对。

在已安装锁定开发依赖的环境运行 python -m pytest -q 和 bash tests/compat_m0.sh。后者需要含封版 M0 的完整 Git 历史。先 npm ci --prefix frontend 和 python -m pip download --only-binary=:all: --no-deps --dest dist/media Pillow==11.3.0，再 bash tests/http_offline.sh。CI 构建后在仅回环网络验证安装包、三入口、分类、图片和 Chrome。M01–M12 由 test_schema.py 和 compat_m0.py/.sh 分担，C06–C12、C22–C27 见 catalog_check.py、catalog.cjs、inventory.cjs 与 browser.cjs。
