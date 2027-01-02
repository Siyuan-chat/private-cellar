# 本机收藏管理

使用 Schema v2。Owner GET /api/v1/owner/catalog 返回整库收藏快照，含规则求值后的实瓶 ID、资料和图片引用。GET owner/catalog/thumb/{id} 或 original/{id} 仅按有效引用访问。受限客户端一律拒绝，不开放 MCP 和 CLI 收藏读取。沿用 Origin、X-Cellar、Bearer 与 no-store。

POST owner/catalog/preview 提交 snapshot_version、revision、command。命令 action 可为 metadata、location、place、tag、list、members、delete、media。显式冻结 IDs，采用全库库存快照与全域资料版本双重校验，比单瓶检查更保守。返回操作 ID、摘要、影响瓶及版本。POST owner/catalog/approve 只提交 id、digest，绑定同一 Owner 会话，五分钟过期。取消用 reject。拒绝或重启不落库。重复批准按操作 ID 和摘要查最小回执。图片只在本机内存暂存，摘要覆盖内容。正文不写入事件或日志。

## 边界及验证

图片最大 4 MiB、1600 万像素，不接受动画。原始文件可能包含 EXIF。正文和缩略图在本机数据库中随备份保留，普通删除只释放最后引用。智能列表采用 1 至 20 条规则合取，标签条件可选任一、全部或不包含。无 SQL、脚本或递归列表。整库读取适用于私人规模。库存命令仍由原审批队列执行，具体位置操作由收藏确认页执行。资料变化会令未确认的旧库存提案失效。每个 Owner 会话只保留一份收藏草稿，关闭未确认页面不会提交，草稿被下一份替换或到期清除。操作 ID 可在最近十次变更核对。

在已安装锁定开发依赖的环境运行 python -m pytest -q 和 bash tests/compat_m0.sh。后者需要含封版 M0 的完整 Git 历史。先 npm ci --prefix frontend 和 python -m pip download --only-binary=:all: --no-deps --dest dist/media Pillow==11.3.0，再 bash tests/http_offline.sh。CI 构建后在仅回环网络验证安装包、三入口、分类、图片和 Chrome。M01–M12 由 test_schema.py 和 compat_m0.py/.sh 分担，C06–C12、C22–C27 见 catalog_check.py、catalog.cjs、inventory.cjs 与 browser.cjs。

## v2 完整性复核

受保护操作在读取历史回执前核对库存重放、收藏操作序列与域版本、库存快照、外键、规则值及引用、手动排序、柜外位置和媒体归属。收藏变更在提交前再次核验。完整核验、备份、恢复和收藏页还要解码原图和 JPEG 缩略图，检查原图摘要与 MIME、缩略图尺寸。直接读取图片时检查对应资产。无图片的库不需要 Pillow。含图片时缺少解码依赖会报告 MEDIA_VALIDATION_UNAVAILABLE，不签发完整核验成功。发现损坏报 CORRUPT_STORAGE，停止写入，保留原库，使用已验证的健康副本恢复。不会静默重建缩略图。

这些检查不保证防御协调篡改，不鉴别同尺寸、可解码但画面不同的缩略图。完整检查的成本随历史及图片数量增加。普通 CLI list 仍是诊断视图。

## 审批和副本发布故障

收藏批准在同一个写事务内先完整校验现有媒体，再查历史回执或执行变更。写入后、提交前再次完整核验。损坏原图或缩略图时，重复批准、删除最后引用及替换均会被拒绝，不提供自动修复。

备份、恢复和升级前备份均只发布到空目标。创建硬链接前失败不会发布副本。链接成功后若临时文件清理或目录同步失败，命令非零退出并报告 PUBLICATION_UNCONFIRMED。目标可能已经可见，断电持久性未确认。为避免误删被其他进程替换的文件，程序不会撤销目标、覆盖或自动重试。升级在此处停止，源库仍为 v1。

保持服务和写入停止，保留源库及目标。恢复目标可用 cellar-schema verify 核验。备份可在隔离的空 HOME 中用 cellar-schema restore 指定备份，再执行 cellar-schema verify，与原库版本和快照核对。内容可读不能证明此前目录同步成功。排除存储故障后使用新路径重新备份；再次恢复前须单独保全原目标及其辅助文件。
