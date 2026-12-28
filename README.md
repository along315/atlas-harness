# 工具运行时

记录一次咨询里模型选了什么工具、工具返回了哪些证据，以及何时需要停止重试或转人工。工具的执行权限和预算在服务端检查。

[查看实机操作视频 · 23.0 秒](docs/media/walkthrough.mp4)　[五轮复审与复验](docs/RELEASE.md)　[快速启动](docs/QUICKSTART.md)　[接口清单](docs/API.md)　[工程实现](docs/ENGINEERING.md)　[验收记录](docs/VERIFICATION.md)

![工具运行时的操作工作台](docs/media/overview.png)

## 运行自己的实例

需要 Linux、Bash、Docker Engine 和 Compose 插件、Buildx、Python 3、OpenSSL、GNU coreutils 与 flock。公开仓库可以直接克隆。Docker 会构建前后端并准备 PostgreSQL，首次启用 CLI 时会下载本地模型。无需在宿主机安装 Node 或单独维护 PostgreSQL。

```bash
git clone https://github.com/along315/atlas-harness.git
cd atlas-harness
./scripts/atlas.sh up
./scripts/atlas.sh admin owner shop-a 管理员
./scripts/atlas.sh status
curl -fsS http://127.0.0.1:8614/health
```

打开 [本机工作台](http://127.0.0.1:8614/)，使用刚创建的账号和交互输入的口令登录。默认仅监听回环地址。远程部署需要 HTTPS 代理，按[正式部署与恢复](docs/QUICKSTART.md)初始化。

## 验证一条商品说明在发布和下架后是否生效

1. 管理员在「工具注册表」核对知识来源。本地模式进入「商品与知识」，登记 `GARDEN-PASS`（植物园通行证）。若启用了 P02，请在同店、同商品下发布资料，并核对服务间授权。
2. 本地选择「新增知识」，匹配问题填“植物园通行证如何激活？”，正文填“在植物园入口扫码激活。”。先保存草稿，核对后修订并勾选「已审核并发布此版本」再保存。
3. 用「带入调试」确认商品与问题，点击「开始运行」。在工具步骤看知识查询结果，在「来源引用」核对正文和版本。回到「商品与知识」选「修订」，取消发布后保存，在「版本记录」核对两次状态变化。
4. 在「运行调试」填回原问题和编码，清空会话编号再运行。若这是唯一的知识，离线规则会转人工，旧运行仍保留原引用。默认 CLI 自行选择工具，核对本次检索未再返回下架正文。播放媒体还需 P08 已发布素材。

[本地管理接口、审核和检索规则](docs/ENGINEERING.md#本地商品与知识管理) · [对端授权与故障处理](docs/ENGINEERING.md#调用与授权)

## 商品专家与经验归纳

示范可以交给模型归纳，形成可检查的商品级经验。发布、撤销、引用与运行轨迹按店铺和版本留证。

独立本地资料和跨仓工具要分别验收。第三方执行权限、实际延时及预算由部署方设置。

[业务复核](docs/BUSINESS_REVIEW.md) · [页面复核](docs/FRONTEND_REVIEW.md) · [部署与账号](docs/DEPLOYMENT_REVIEW.md) · [升级和回退](docs/UPGRADE.md) · [就绪检查](docs/READINESS.md)

下图来自本机 HTTPS 配置，使用独立空库创建管理员后登录。没有导入演练数据。部署时先用 `/health` 确认进程存活，再检查 `/ready` 和管理员接口 `/api/admin/readiness`。上游凭据及模型效果另行验收。

![工具运行时首次登录](docs/media/production.png)

## 复现视频中的案例

**完整录屏依赖 P02 和 P08。** 视频使用离线决策器，知识来自 P02，实际图片、可播放视频和时间定位来自 P08。仅在本仓初始化演示样本，可体验本地文字、媒体索引、报价请求和执行追踪。索引没有可播放文件。要复现录屏的真实媒体，请在各仓完成样本初始化后按[跨服务联调说明](https://github.com/along315/atlas-advisor/tree/f-261228-atlas-advisor/integration)和[本仓浏览器验收说明](e2e/README.md)配置逐店授权。

在另一份全新克隆的仓库目录里运行下面的命令。若本机已运行当前项目，先停止前一实例或在首次启动时加上 `--port 新端口`。样本只写入全新的本机验收库，不能导入已经创建管理员的实例。

```bash
./scripts/atlas.sh up --offline
./scripts/atlas.sh seed --prompt
./scripts/atlas.sh status
```

用 `admin-a` 和刚设置的样本口令登录。B 店账号为 `admin-b`，两店数据彼此隔离。以下操作使用合成样本，完整媒体验收需先完成上面的联调配置。

1. 确认顶部显示「离线模式」，在「运行调试」输入商品编码 `TRAVEL-01` 及组合问题，提交含指南、图片、讲解视频和报价的组合问题。
2. 查看运行结果与独立报价标记，在「执行瀑布」选择另一项工具，核对参数、执行方式和观察结果，再切换到「来源引用」，核实知识、图片、视频和报价引用四类证据。
3. 进入「运行记录」按本次运行编号定位，重新打开问题，展开「请求标识与模型」确认编号一致。

演示新增一次离线运行。报价由业务服务单独核验，不在演示中创建订单。

[打开或下载 MP4](docs/media/walkthrough.mp4) · [重跑浏览器场景](e2e/README.md)

![工具运行时的案例结果](docs/media/result.png)

## 技术栈与调用链

| 层次 | 实现 |
|---|---|
| 浏览器 | React 19、TypeScript、Vite、Node.js 22 构建，依赖见 [package-lock.json](web/package-lock.json) |
| 应用 | Python 3.12、FastAPI、SQLAlchemy、psycopg、httpx、Argon2，会话与页面同源 |
| 数据 | PostgreSQL 17、pgvector，独立数据库与文件卷。SQLite 用于隔离回归 |
| 专项依赖 | 工具 JSON Schema、并行只读调度、租约、运行检查点 |
| 模型 | Ollama CLI 默认使用 `qwen2.5:3b`，也支持兼容 Chat Completions 的 AppKey |
| 发布 | Docker 多阶段构建、非 root 运行、Compose 健康检查、GitHub Actions |

```mermaid
flowchart LR
    A["受限工具清单"] --> B["观察、并行读取与预算控制"] --> C["引用回放和专家纠错"]
    B --> D["本店业务记录与审计"]
```

HARNESS_PROVIDER 可切换 cli、appkey、gateway、ark 或 offline，缺省跟随文本模型设置。模型提出工具调用，执行器校验名称、参数、调用编号、租户和剩余预算。

模型参数存放在本机 `runtime.env`。使用 AppKey 时，先执行 `./scripts/atlas.sh init --mode appkey --model 模型名`，通过安全编辑器设置 `ATLAS_LLM_BASE_URL` 和 `ATLAS_LLM_APPKEY`，再执行 `./scripts/atlas.sh up`。已有实例直接编辑原配置。禁止提交密钥。详见[模型接入和失败语义](docs/MODELS.md)。

## 执行脚本

| 命令 | 作用 |
|---|---|
| `./scripts/verify-release.sh fresh` | 用正式配置从版本 SQL 建立独立空库，检查两店权限、会话与本仓业务 |
| `./scripts/verify-release.sh upgrade` | 通过 Git 历史恢复上版结构，带数据升级并执行相同检查 |
| `./scripts/atlas.sh account create editor shop-a operator 运营` | 交互创建独立岗位账号 |
| `./scripts/atlas.sh account revoke editor shop-a operator` | 撤销该账号已有会话 |
| `./scripts/atlas.sh config` | 校验配置，不输出完整密钥 |
| `./scripts/atlas.sh test` | 构建页面并在隔离容器中运行后端测试 |
| `./scripts/atlas.sh logs app` | 查看近期应用日志 |
| `./scripts/atlas.sh backup` | 短暂停止业务，备份数据库和文件卷 |
| `./scripts/atlas.sh restore 备份目录 restore-check` | 在新项目和空卷里恢复，不覆盖原实例 |
| `./scripts/atlas.sh down` | 停止本仓容器，保留数据卷 |

直接开发可先安装[系统依赖](docs/OPERATIONS.md)，再运行以下命令。前端构建结果由 FastAPI 托管。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
(cd web && npm ci && npm run build)
```

## 交付范围

录屏的决策器使用离线规则并实际调用已配置的本地服务。独立运行时可用证据取决于本店数据。第三方长连接、跨机故障和真实业务高并发仍须在目标环境验证。

- [产品目标与权限](docs/PRODUCT.md) · [分项验收设计](docs/DELIVERY.md) · [前端版本说明](web/docs/features/README.md)
- [后端版本与建库](versions/f-261228-atlas-harness/update.md) · [OpenAPI 文件](docs/openapi.json) · [运维手册](docs/OPERATIONS.md)
- 可选关联仓库　[智能体安全审计](https://github.com/along315/atlas-agentsafety) · [对话数据工坊](https://github.com/along315/atlas-conversations) · [模型治理网关](https://github.com/along315/atlas-gateway) · [多模态素材库](https://github.com/along315/atlas-assets)
- 实现参考　[openai-agents-python](https://github.com/openai/openai-agents-python)。具体采用范围和取舍见[工程说明](docs/ENGINEERING.md)。
