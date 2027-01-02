# Private Cellar

An agent-native, local-first wine cellar manager. Offline inventory and local Web collection.

私人酒窖管理工具。记录每一瓶的去向，安排季度采购和长期陈年，在自己决定的范围内分享品鉴体验。当前支持单柜库存 CLI、本机 HTTP、MCP stdio 与 Web 收藏与私人品鉴，升级见下方 M1c-3。采购、导入与交流仍是设计。

## 从这里开始

|文档|内容|
|---|---|
|[产品需求](docs/requirements.md)|库存、适饮、比较品鉴、十年规划与交流机制|
|[架构设计](docs/architecture.md)|数据模型、事务、CLI / HTTP / MCP、授权与社区隔离|
|[迁移规范](docs/import.md)|从年度计划和季度实盘工作簿导入、去重与对账|
|[Codex 开发入口](AGENTS.md)|M0–M4 任务顺序、测试与交付标准|

## M0 安装与验收

使用 macOS 或 Linux、Python 3.9+（建议 3.12）、SQLite 3.24+。运行时只用标准库。首次准备构建和测试依赖需要包源，离线时可指定已备好的 wheel 目录。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pip install --no-index --no-build-isolation .
python -m pytest -q
cellar --help
```

以下在临时 HOME 下运行，退出子 shell 后恢复原环境。每次写入先核对终端预览，再输入 YES。单独使用 --preview 不创建业务记录，正式提交时重新生成预览和新瓶编号。命令的 JSON 输出在 stdout，提示在 stderr。管道输入不能批准。

```sh
(
  set -e
  export HOME="$(mktemp -d)"
  cellar init --capacity 2 --key demo-init
  cellar receive --wine 虚构星谷 --vintage NV --slots 1 2 --key demo-r --preview
  cellar receive --wine 虚构星谷 --vintage NV --slots 1 2 --key demo-r
  bottle=$(cellar list --json | python -c 'import json,sys; print(json.load(sys.stdin)["data"]["bottles"][0]["id"])')
  cellar open "$bottle" --expected-version 1 --key demo-o
  cellar move "$bottle" --expected-version 2 --to outside --key demo-m
  cellar finish "$bottle" --expected-version 3 --key demo-f
  cellar list --json
  cellar history --verify --json
)
```

每格一瓶，年份接受四位年份、NV 或默认 unknown。list 包含终态，held、sealed、occupied 分别统计持有、未开和占位，示例依次得到 (2,2,2)、(2,1,2)、(2,1,1)、(1,1,1)。移动到柜内使用 --to 1 等格号。每个新操作使用新键，重试原请求沿用原键和原参数，返回原回执。即使加 --preview，已提交的键也会返回 data.response_kind=replayed 和原 counts，committed_snapshot_version 是历史版本，current_snapshot_version 是当前版本。当前数量请查 list。STALE_VERSION 后重新查询并核对变更。history --verify 核对逐瓶投影、命令摘要、事件与历史回执，不提供防篡改保证。

锁等待超时返回 DATABASE_BUSY，可稍后原键重试。遇到 INVALID_RECEIPT、CORRUPT_STORAGE 或 REPLAY_MISMATCH 时请停止写入，保留库副本并检查。错误详情与本机审批范围见[本地契约](docs/architecture.md)。本轮沿用数据库版本 1，无需转换。

### 迁移与回退

在正常 HOME 下用 `cellar init --capacity 2 --key first-init` 创建 ~/.private-cellar/ 下的 cellar.sqlite3，首次迁移与初始回执原子提交。已有库请直接 list，不支持自动降级或覆盖。SQLite 未加密，依赖设备访问控制。回退前停止所有进程，将数据目录整体移到本地受保护位置保留，若有旧副本则恢复原目录，切回旧代码并重建虚拟环境。M0 之前没有数据库版本，无逆向迁移。不要把数据目录放进仓库。

### 离线测试与依赖

`python -m unittest discover -s tests -v` 与 pytest 运行同一套用例。核心 CI 检出后在独立 Linux 网络命名空间执行，无需下载测试依赖。打包任务先准备 Python 3.9 / 3.12 和锁定依赖，再断网运行 pytest、构建 wheel、全新安装，并用 tests/installed_cli.py 在仓库外做伪终端验证。测试和 CLI 子进程通过审计钩子阻断 socket 操作。批准替身只存在于测试代码。

requirements-dev.txt 锁定构建工具 setuptools（MIT）、wheel（MIT），测试工具 pytest、pluggy、iniconfig、exceptiongroup、tomli（MIT），版本解析 packaging（Apache-2.0 或 BSD-2-Clause）、语法高亮 Pygments（BSD-2-Clause）与类型兼容 typing_extensions（PSF-2.0）。

## 协作

欢迎通过 Issue 提交功能建议、导入格式和可复现问题，通过 PR 贡献实现。请使用虚构酒款与临时生成的数据。不要上传真实库存、私人品鉴、酒标原图、发票、日志或密钥。安全问题请勿在公开 Issue 中披露个人信息。

## License

[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE) · LicenseRef-MITNC-1.0 · Source-available

本项目使用 [MITNC-1.0 原版条款](https://github.com/the-shop/mitnc/blob/v1.1/versions/MITNC-1.0/LICENSE)，包含针对 Anthropic 等排除对象的限制。请在使用和再分发前阅读完整许可，尤其是第 2 节。本项目不采用标准 MIT 许可，也不属于 OSI 定义的开源软件。

许可适用于本仓库中的项目代码、文档及合成样例。个人酒窖数据库、私人笔记和用户社区内容不随仓库授权。

### 异常库处理

已有 v1 库无需迁移。预览、幂等重试和新写入都会先核验历史与投影。确认后在写事务内再次核验，即使快照编号未变化。发现异常时不返回旧回执，也不自动修复、重建或覆盖记录。普通 list 和 history 是未核验的诊断视图，请以 history --verify 的结果判断一致性。失败时停止写入，关闭进程后保留完整目录副本，单独检查已知健康的本地副本。M0 不提供自动恢复或防篡改保证。

## M1a-1 本地契约回归

仍使用 Schema v1，原命令不变。成功写命令及预览增加顶层 command_schema_version。错误中的 recovery_action 指示恢复动作，仅 retry_same_key 允许有限次原键重试。repreview 要求刷新并重新确认。旧 retryable 字段仍兼容。详见[架构决策](docs/architecture.md)。

在具有封版提交历史的完整 Git 工作区激活上述虚拟环境并安装锁定依赖后执行以下检查。差分脚本需要本地已有提交 8113b3eeeb157cf831d54448cb38793719de80a3。脚本从该提交提取 M0 包，在临时 HOME 生成合成库，离线构建并全新安装当前 wheel，验证全部旧命令、追加操作、旧程序回读及仓库外 PTY。不会查找现有酒窖。

```sh
python -m pytest -q
python -m unittest discover -s tests -v
bash tests/compat_m0.sh
```

本阶段没有跨进程审批、身份登记、HTTP、MCP 或 Web 功能。回退使用封版代码重建虚拟环境，现有合法 v1 库无需转换。

## M1a-2 本地审批与恢复

在已初始化的 v1 库上增加进程内可信宿主、专用终端审批与受限调用接口。见[接入、权限、故障恢复及验收定位](docs/approval.md)。原 CLI 仍独立运行。没有启动 HTTP、MCP 或 Web。

激活上述测试环境后运行 `python -m pytest -q tests/test_approval.py`，再运行上节三条全量命令。只使用临时合成库和模拟凭据存储。无需迁移。回退先关闭宿主，保留受保护的登记目录与系统密钥，使用 M1a-1 或 M0 重建虚拟环境。原 CLI 可读取库存，不能恢复服务授权。

M1a-2 复验修订后，每次重启均需 Owner 逐条确认存量授权。撤权失败时停止使用原服务，按[恢复说明](docs/approval.md)核验登记。回退旧版本前保持审批服务关闭，旧版不具备这项重启保护。

## M1b-1 本地审批台

已有 CLI 不需要 Node。需要浏览器审批时，在完整源码目录、已激活的虚拟环境中使用 Node 22 + npm，先构建本地资源再安装 Python 包。构建前准备依赖需要网络或本地缓存，运行时不需要联网。审批台只接受本机 IPv4 回环连接。

```sh
python -m pip install -r requirements-dev.txt
npm ci --prefix frontend --ignore-scripts --no-audit --no-fund
npm --prefix frontend run build
python -m pip install --no-build-isolation --no-deps .
cellar-serve --help
```

仅在本机专用账户下使用已初始化的 v1、v2 或 v3 合成库。首次建立系统登记用 `cellar-serve --register`，已有登记用 `cellar-serve`。访问终端显示的本机地址，在页面输入一次性码。切勿向 Agent 提供 Owner 码、终端或浏览器控制权。回车重发新码，输入 q 并回车停服。页面可配对、逐条复核存量客户端、批准、拒绝、撤权、核验及恢复执行记录。详见[本地 HTTP 接口和验收](docs/http.md)。

开发验收不需要创建系统登记。在上面的依赖准备完成后使用系统 Chrome 执行 `bash tests/http_offline.sh`。它会重建资源和干净 wheel，在临时目录仅用模拟凭据运行。原有 55 项禁止任何 socket，回环测试独立运行。回退时先停服，保留本机登记和系统密钥，使用 M1a-2 封版提交 2fd0176793a239293a913b36a445cf7c3babfa15 重建虚拟环境。无需数据库迁移。

## M1b-2 MCP stdio 与三入口对照

沿用 M1b-1 构建步骤，安装后提供 `cellar-mcp` 和 `cellar-client`。无需新增运行依赖。先启动本机服务，通过审批台签发受限客户端一次性码。按[接入说明、权限和示例](docs/mcp.md)配置独立的子进程环境。切勿把凭据写入配置、日志或命令行。仅允许查询和提案，审批仍在可信端完成。

原有禁网测试照常执行。另用 `bash tests/http_offline.sh` 在安装后的隔离环境验证 HTTP、真实 stdio 子进程、CLI 及浏览器。CI 仅启用回环。回退先停适配器与服务，按 M1b-1 封版提交 47bab70b0bae9b9a6e8bfb77194ae533e189ef6b 重新构建前端和虚拟环境，重启后按原流程复核登记。Schema v1 无迁移。

## M1c-1 Web 库存

沿用上方 M1b-1 构建、安装与登录步骤，更新已有安装时重新构建前端并重新安装 wheel。首页提供酒标墙、库存表格、柜位图和逐瓶操作。详见[操作、审批、验收与回退](docs/inventory.md)。

## M1c-3 私人品鉴、收藏与 Schema v3

前端按 M1b-1 步骤构建。用 `python -m pip install '.[media]'` 安装本机图片支持（Pillow 11.3.0，HPND，解码及生成缩略图）。CLI 基础能力仍只需标准库。新库 init 自动创建 v3。已有 v1、v2 可继续使用原库存入口，不自动升级。

先停止服务、MCP 和所有写入，保留原目录与登记。以下命令只在本机目标账户执行。upgrade 自动生成并核验同目录下的 cellar.before-v3.bak，已有文件不会被覆盖。也可指定新的备份文件名。

```sh
cellar-schema verify
cellar-schema upgrade
cellar-schema verify
cellar-serve
```

首次登记仍需 --register。管理收藏可编辑标签、手动及智能列表、柜外位置。逐瓶详情进入档案与酒标，单瓶和同款可分别管理正背标。批量操作前检查完整名单，列表全部成员可能包含已喝完和当前隐藏的瓶。

**回退会舍弃恢复点后的新增记录。** 先停服，使用 `cellar-schema backup preserved-v3.sqlite3` 保全 v3（含图片），再将原数据库及其 WAL、SHM、journal 如有一并移至独立保留目录。保持原登记和系统凭据不变。用本版 `cellar-schema restore ~/.private-cellar/cellar.before-v3.bak` 恢复到空目标，verify 核对版本及快照，再切回原备份对应的 M1c-1 或 M1c-2 封版程序执行 history --verify。禁止直接改版本号或覆盖现库。备份不是凭据备份，不能用于克隆登录身份。

[迁移决策](docs/adr/003-catalog.md) · [接口与验收](docs/catalog.md)


v3 在库存页打开「品鉴手记」。可先多选酒瓶，新建场次后逐条填写笔记、瓶况、偏好或专业字段，添加观察可复饮同一瓶或改选其他酒瓶。每条至少提供一个字段或照片。默认只记品鉴，需要同时开瓶或喝完时逐条选择，核对预览后确认。逐瓶时间线保留同场对照。异常瓶不计入喜好记录。编辑场次可移除观察或删除整场，已确认的库存事件保持不变。详见[品鉴契约](docs/tasting.md)。

合成库回归使用 `python -m pytest -q`、`bash tests/compat_m0.sh`（需完整 Git 历史）及 `bash tests/http_offline.sh`（先按 HTTP 说明准备锁定依赖、图片 wheel 和 Chrome）。
