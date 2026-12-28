# 工具运行时工程说明

> 文中测试数量是各模块开发时的阶段记录。整仓构建、浏览器场景和补充专项测试见[版本验收记录](VERIFICATION.md)。

本仓独立实现咨询工具调度和专家纠错。文档与演示中的店铺、商品和问题均为合成数据。P04-01 至 P04-04 来自验收清单转引的第 5 页。预算数值、表结构、租约及离线检索规则是本项目的设计选择。

## 本地商品与知识管理

正式空库先通过 `./scripts/atlas.sh admin owner shop-a 管理员` 创建账号，不执行 `seed`。在「商品与知识」登记本店商品、编辑标题或启停状态，再录入问题和可直接引用的正文。管理员可先存草稿，核实后通过「修订」发布。选择「带入调试」会把问题和商品编码填入运行页，提交前仍可编辑。[页面操作示例](../README.md#从空库录入本店资料)。

### 管理接口

以下路径以 `/api/local/products` 为前缀。请求使用同源登录 Cookie，写请求按部署配置校验 Origin，店铺由身份绑定。仅知识来源为 `local` 的管理员可读写。服务身份、访客、顾问、运营及审核员均无目录管理权限。所有列表都支持 `offset` 从 0 开始和 `limit` 取 1 至 100，默认每页 30 条，响应含 `items` 和 `more`。

| 方法和相对路径 | 输入与结果 |
| --- | --- |
| GET 根路径 | 按编码返回当前店铺商品，含 `revision` 与 `enabled` |
| POST 根路径 | `{"product_id":"PACK-ORCHID","title":"兰花养护手册"}`，创建后为启用状态，修订号为 1 |
| PUT `/{product_id}` | `{"title":"兰花养护手册","enabled":false,"revision":1}`，停用并递增修订号。重新启用传最新修订号 |
| GET `/{product_id}/references` | 返回 `product` 及每条知识的当前版本，含未发布记录 |
| POST `/{product_id}/references` | `{"question":"兰花休眠期如何浇水？","text":"请查阅手册中的浇水对照表。","approved":true}`，响应含 `id`、`version`、审核状态、作者及时间 |
| PUT `/{product_id}/references/{id}` | 完整提交 `question`、`text`、`approved` 及当前 `version`，生成下一版。省略或关闭 `approved` 会立即撤下原来发布的版本 |
| GET `/{product_id}/references/{id}/history` | 以版本号倒序读取本店同一商品的修订记录。要恢复旧文案，核对历史内容后按当前版本重新提交 |

调试时向 `POST /api/runs` 提交 `{"session_id":"orchid-guide","product_id":"PACK-ORCHID","message":"兰花休眠期如何浇水？"}`，检查结果中的 `sources[].id` 和 `sources[].version`。更改知识后应发起新请求。相同请求编号及内容复用原运行，已结束的历史记录保留当时的引用快照，直至按保留策略清理。

- 商品编码最长 64 个字符，首位为英文字母或数字，其余还允许下划线和连字符。编码在本店唯一。商品名、问题和正文分别最多 120、400、1200 个字符。内容经 Unicode 规范化和控制符清理。出于联系方式、金额和注入防护，未带允许计量单位的阿拉伯数字、外部网址、报价、退款和交易承诺等内容会被拒绝。型号编号请放在商品编码字段。
- 未登录返回 401，非管理员返回 403，跨店或缺少资源返回 404。对端管理知识、重复登记、同商品重复问题或修订号过期返回 409。错误字段、伪造店铺、非法内容或问题没有可检索词返回 422。发生版本冲突时先重新载入页面，对照最新内容后再保存。
- `harness_local_products` 以店铺和编码为主键。`harness_references` 保存当前正文、版本和批准状态。`harness_reference_editions` 按知识编号与版本追加问题、正文、作者和审核状态。`harness_reference_terms` 只为当前已发布的问题建立词索引。版本条件在更新语句中检查，当前资料、历史、索引和操作审计同事务提交。审计记录标识与状态，不写原始正文。
- [本地目录实现](../app/harness_catalog.py)先按本店、商品和规范化问题精确查找，精确命中的未发布问题停止召回。否则归一同义词，取最多 80 个双字词，按匹配词数筛选前 30 条已发布候选，以 Dice 相似度至少 0.56 选取一条。该规则会受措辞影响，不能替代语义检索。样本的 `guide` 键另支持多工具组合问法，人工修订后按新问题匹配。
- 知识和素材均使用本地来源时，未登记或停用的商品不能提交新运行，演示编码 `TRAVEL-01` 也须登记。已启用但缺少知识的商品可发起咨询，交给其他工具或转人工。运行终态再次核对本地商品修订号、来源版本和批准状态，在途撤回会清空已失效的引用并转人工。回归见 [test_domain_catalog.py](../tests/test_domain_catalog.py)。

### 与演示视频的差异

`HARNESS_PROVIDER=offline` 控制模型决策方式。单仓样本中，图和视频只有文字索引与时间锚点。完整录屏还使用 `HARNESS_KNOWLEDGE=peer` 调用 P02 已审知识，使用 `HARNESS_ASSETS=peer` 调用 P08 的图片和视频。为 `ATLAS_PEERS_JSON` 分别配置本店 `atlas-conversations`、`atlas-assets` 的地址与独立令牌，对端各自绑定同一店铺的 `atlas-harness` 服务权限。请按[跨服务联调说明](https://github.com/along315/atlas-advisor/tree/f-261228-atlas-advisor/integration)和[本仓场景说明](../e2e/README.md)准备本店同一商品的已审核资料与可播放媒体。

两类数据源独立选择。只启用 P08 时仍可管理本地知识。启用 P02 后本地知识入口隐藏，管理员接口返回 409。对端检索和媒体读取都遵循各自授权，拒绝、超时或空结果均不会切到本地同名记录。本地商品状态无法授予或撤销 P02、P08 的访问权。

## 运行与复现

从仓库根目录按 [运维说明](OPERATIONS.md) 安装 Python 3.12 与 requirements-dev.txt，使用仅供本项目的空库。在隔离演示环境显式设置 `ATLAS_LLM_MODE=offline`、`ATLAS_SECURE_COOKIE=0`、`ATLAS_SEED_PASSWORD` 后运行 `python -m app.bootstrap --seed`。口令至少 12 位，通过秘密管理工具注入。仅本机 HTTP 演示允许关闭安全 Cookie。使用 `uvicorn app.main:app --host 127.0.0.1 --port 8614` 启动开发实例。独立部署见运维说明。业务层不增加第三方包，模型共享适配器来自仓内 app/llm.py。

登录 admin-a，先检查 `GET /api/runtime` 的各项模式。用下列正文调用 `POST /api/runs`。同一请求编号及内容会返回同一笔运行。再次提问须更换请求编号，继续会话可沿用会话标识。

```json
{
  "session_id": "synthetic-travel",
  "request_id": "guide-first",
  "product_id": "TRAVEL-01",
  "message": "里面有几份指南？能看看图和讲解视频吗？今天多少钱？"
}
```

1. 离线样本 A 店显示两份，B 店显示一份。知识和素材可并发。检查 `sources[].call_id` 与 `steps[].call_id` 的对应关系、素材锚点 125 秒和 `quote_requested`。本地媒体仅包含索引，启用 P08 后才提供需复核授权的真实媒体链接。P06 独立核定金额、生成报价并处理下单。
2. 把 `max_steps` 设为 1，另发一个请求，检查 `step_limit` 和唯一工单。去掉限制，询问“能代办签证吗？”。知识未命中后才检索专家建议，没有依据则转人工。在工单补录“请向目的地领事机构咨询。”和“说明咨询渠道”，批准后改问“帮忙办理签注吗？”。
3. 在示范上编辑第二版，再次自动归纳应保留人工内容。驳回或回退后复问，核对 `sources[].version`。涉及价格、优惠、退款及权限的建议在写入或激活时会被规则拒绝，当前已审核知识优先于经验。声明需要转接的建议保留工单。
4. 排查故障时按 `GET /api/runs?trace_id=...` 查运行、每个工具的开始偏移、耗时、参数摘要、结果码和来源版本，再由 `GET /api/audit` 对照领取、结单和审批。日志只含追踪标识、错误类型、计数、耗时和终态。运行详情不含原始模型输出、私有推理或密钥。外部 HTTP 服务接入时还需在代理和可观测系统禁用请求体与查询串记录。

## 调用与授权

```mermaid
sequenceDiagram
  participant U as 浏览器或P06
  participant H as P04运行时
  participant D as 运行数据库
  participant M as 模型提供方
  participant K as P02知识
  participant A as P08素材
  U->>H: 带身份的咨询请求
  H->>D: 幂等插入并领取
  H->>H: 本地及可配置的P01输入检查
  loop 预算和租约有效
    H->>M: 工具声明、脱敏问题和已确认观察
    M-->>H: 候选调用或结束
    H->>H: 校验调用标识、授权、参数及依赖
    par 已获准的独立查询
      H->>K: 当前店铺和商品
      H->>A: 当前店铺和商品
    end
    H->>D: 按调用标识保存本轮观察
  end
  H->>H: 按来源组装结果并检查输出
  H->>D: 复核领取权与本地版本，原子写终态及工单
  H-->>U: 有来源的答复、卡片请求或转人工
```

图中并发查询仅在模型同时选择两项时发生。每轮调度都可跳过未选工具。离线策略为多标签短语匹配结合观察分支，不能充当云端模型效果证明。模型可选择工具和终止，返回给客户的事实只从已验证来源投影。当前会话只复用前一轮同商品的意图，跨商品不沿用。访客只访问本人运行，客服、运营及审核员可查本店运行和工单，主管或管理员可审批。服务身份遵循 app/core.py 的请求白名单，P03 与 P06 仅可同步发起运行，禁止后台轮询和操作工单。身份、店铺不接受正文覆盖。

| 路径 | 行为与恢复 |
| --- | --- |
| GET /api/runtime、GET /api/runtime/ready | 模型、工具、预算和各依赖模式。后者按登录店铺检查配置缺口，缺失返回 503。就绪检查不探测远端网络或实际模型加载 |
| POST /api/runs、GET /api/runs、GET /api/runs/{id} | 默认同步。浏览器可传 background=true，先接收 queued，再轮询。重复请求键不同内容返回 409。查询支持 limit、offset、trace_id |
| POST /api/runs/{id}/cancel、POST /api/runs/{id}/resume | 本人或管理员可取消和接管。已结束的运行不能恢复。失去租约的执行者不能覆盖新状态 |
| GET /api/runs/{id}/media/{media_id} | 限制到该次可见运行已交付的 P08 来源。按店铺重新请求，支持单段 Range 及时间锚点，不透传原始认证信息 |
| GET /api/tickets、GET 或 POST /api/demonstrations | 工单可按 open、resolved 过滤。提交 question、answer、reason、product_id 及可选 ticket_id。工单关联与首版草稿同事务完成 |
| GET /api/demonstrations/{id}、POST /api/demonstrations/{id}/versions | 编辑传 revision 和 summary。省略 summary 时优先复用最新未驳回的人工修订，其次对参考答复分句去重。问题和原因保留供审核 |
| POST /api/demonstrations/{id}/review | 提交 revision、version、decision。approve、reject 只作用于草稿，rollback 仅切到其他曾批准版本，disable 仅停用当前版本。过期修订号返回 409 |
| DELETE /api/sessions/{session_id}、POST /api/retention?days=30 | 本人删除指定已结束会话正文，管理员清除本店到期正文。每批最多 500 条，直至 count=0。保留追踪关系、工具状态、工单、示范和必要审计，保留期由部署方定时触发 |

## 配置与工程取舍

- 提供方由 `HARNESS_PROVIDER` 选定，省略时读取 `ATLAS_LLM_MODE`，两者都缺省使用共享 CLI。集成测试强制离线。使用 cli、appkey 时与共享模式保持一致，以 `ATLAS_LLM_MODEL` 指定实际模型。CLI 需要已安装的 Ollama、隔离的 `OLLAMA_HOST` 和已下载的纯文本模型。AppKey 需 `ATLAS_LLM_BASE_URL` 与 `ATLAS_LLM_APPKEY`，共享模型配置由部署实例管理。
- ark 使用 `ARK_MODEL`、`ARK_KEYS_JSON` 按店铺取密钥，默认端点为 `https://ark.cn-beijing.volces.com/api/v3`，可设 `ARK_BASE_URL`。gateway 优先走已配置 `OPENAI_BASE_URL` 加 `OPENAI_KEYS_JSON`，否则走 P05 的 `/api/v1/chat/completions`，模型 `OPENAI_MODEL` 默认 atlas-auto。直连的单租户模式可设置 `HARNESS_SINGLE_SHOP` 和相应的 `ARK_API_KEY` 或 `OPENAI_API_KEY`。不可跨店复用未绑定的单密钥。
- `HARNESS_KNOWLEDGE`、`HARNESS_ASSETS`、`HARNESS_SAFETY` 可设 local 或 peer。配置 `ATLAS_PEERS_JSON` 中对应服务名后默认启用该对端，缺少本店绑定时拒绝就绪，不自动改用本地结果。P02 访问 `/api/knowledge/search`，P08 访问 `/api/search`，P01 访问 `/api/check` 的输入、输出阶段。每次工具执行前在本仓复核角色、参数、商品、依赖和预算。P01 没有通过本仓执行交易的入口。
- `HARNESS_MAX_STEPS` 默认 6，`HARNESS_MAX_CALLS` 为 10，`HARNESS_MAX_RETRIES` 为 1，`HARNESS_MAX_TOKENS` 为 24000，`HARNESS_TOOL_TIMEOUT_MS` 为 3000。CLI 的 `HARNESS_MODEL_TIMEOUT_MS` 和 `HARNESS_TIMEOUT_MS` 默认 60000 和 150000，其他模式为 6000 和 15000。耗时使用单调钟，恢复累计上次检查点记录的执行时间。模型和工具额度在派发前预扣，超限转人工。tokens 是请求序列化字节数与供应商计量取较大值后的累计预算占用。真正返回的逐轮计数单列在 usage[].provider_tokens，未提供为 null，不能换算实际账单。
- `harness_runs` 以店铺、发起人及请求编号做唯一约束，观察与来源以有界 JSON 快照保存。领取周期 35 秒，长等待约每 10 秒核验续租。排队 30 秒未被领取或旧租约已失效时详情显示 interrupted。重启后通过 resume 从已确认观察继续，保留已预扣额度。未确认的只读调用可能重新发起。模型账单是否产生需由供应商对账，外部推理超时不自动再投。单进程共享 16 个执行槽，HTTP 在途请求不能强制终止，取消仅禁止后续派发和迟到提交，运行中的线程在退出后归还槽位。
- `harness_tickets.run_id` 保证一轮最多一张工单。工单写入以终态事务为唯一副作用，报价只产生引用。审批由 `harness_demonstrations.revision` 串行仲裁。归纳内容保存在 `harness_versions`。仅生效问题建立 `harness_terms` 倒排词，同店商品内归一化同义词、按双字词交集选最多 30 条候选，Dice 相似度至少 0.60 才返回一条建议。重新审核、回退与停用在同一事务同步索引。运行结束再次核对 `harness_references` 和生效示范版本，已变化则丢弃正文并转人工。
- 新库按共享入口注册 ORM 表。业务表只在本仓管理，不与其他产品交叉导入。当前没有旧业务数据迁移基线，已有数据库的非兼容升级需独立迁移和回退验证。移除模型连接或单独切换 offline 只影响新运行，恢复沿用原非敏感配置快照。

## 公开实现研究

查阅 [OpenAI Agents SDK 的 tool_execution.py](https://github.com/openai/openai-agents-python/blob/main/src/agents/run_internal/tool_execution.py) 中的 `_fill_tool_task_slots`、`_drain_pending_tasks` 和 `_raise_failure_after_draining_siblings`，读取时文件对象摘要为 `ee1dadb307c3cce4e2ab7b5e1ae6bf951843000b`。该实现按可用槽位创建任务，先处理已完成任务，再结合失败级别决定取消和回收。项目为 [MIT 许可](https://github.com/openai/openai-agents-python/blob/main/LICENSE)。本仓独立实现同步 SQLAlchemy 与 Future 调度，显式校验整批调用标识，按标识归位，普通读取故障保留兄弟结果，权限拒绝直接终止。没有引入其代码或运行时依赖。

方舟请求映射依据[火山方舟函数调用文档](https://docs.volcengine.com/docs/ark/function-calling?lang=zh&redirect=1) 的 Chat Completions 协议。函数参数在适配边界解析，结果按 tool_call_id 回填。技术文档仅作接口参考，未复制官方示例。与 Responses API 的消息结构不混用。

## 验收证据和自审

| 编号 | 实现位置 | 可重放的验证与边界 |
| --- | --- | --- |
| P04-01 | app/harness_providers.py 的 LLMProvider、Message、Decision，app/harness_tools.py 的 Tool、REGISTRY、Observation | tests/test_domain_adapters.py 验证 ARK 和网关的真实请求映射、工具声明、观察回填、裁剪、配置缺失、无效结构、截断、拒绝和在途取消。上游采用内存 HTTP 模拟，AppKey 和 CLI 的常规测试替换传输层 |
| P04-02 | app/harness_loop.py 的 Runner.prepare、batch、collect 和 persist | tests/test_domain_loop.py 用同步事件强制素材先返回，检查调用 ID、来源及偏移。重复 ID、缺失 ID 和异常参数均不执行。知识、素材、报价联合请求验证读并发及报价串行。运行中撤销本地资料会在终态事务拦截 |
| P04-03 | Runner.guard、decide、drive 和 app/domain.py 的 cancel、resume | 同一测试文件注入未知工具后改用注册工具完成，注入素材超时和异常则保留知识。分别耗尽步数、工具数、令牌预算及时间。并发重放一笔运行与工单，取消后迟到读取无效，过期接管后旧令牌提交失败 |
| P04-04 | app/harness_experts.py 的 create_example、edit、review、find_experience | tests/test_domain.py 验证工单幂等、待审隔离、同义问题、人工优先、回退和停用。两个审核者提交相反决定时恰有一个成功，其余返回 409。另验证已审知识优先，无法以示范植入价格或退款指令 |

保持同样的测试数据后执行下列命令。常规测试由 tests/conftest.py 在临时目录创建 SQLite，清除外部连接设置和代理。真实 CPU 测试只接受明确指定的本机回环端口，需提前准备纯文本 qwen2.5:3b，不能连接付费模型。仅验证一个合成问题，不代表压测或质量指标。

```bash
pytest -q tests/test_domain*.py tests/test_acceptance.py
P04_TEST_OLLAMA_PORT=11544 pytest -q -s tests/test_domain_live.py
```

本地 CLI 在适配边界将标准消息投影为已裁剪的观察和可选动作，要求模型输出受约束的 JSON 动作数组。服务填入唯一受权商品并分配新调用标识，再经同一个注册表校验。没有观察时不能凭空生成业务答案，明确结束后仍需检查来源。外部 Chat Completions 保留原生调用号和工具回填协议。

真实推理早期尝试中，原生长声明配 60 秒单次上限发生超时，运行 147266 毫秒后转人工。将单次上限设为 150 秒后已选中知识工具，第二轮返回未通过结构校验，运行 201547 毫秒后转人工。改用动作数组后的首轮复测也在第二轮结构校验失败，运行 24981 毫秒。三次均按失败记录，没有生成未验证的答复。

尚缺真实 ARK、付费 AppKey、生产 PostgreSQL 并发及容器升级验证。跨仓 HTTP 测试在本仓以内存传输验证，完整多服务联调证据归独立验收管理。本地词典不能覆盖全部语言和隐私情形。远端来源在查询时校验，无法对远端撤回与本地终态做跨库原子提交。媒体代理使用共享同步 HTTP 客户端，会在内存缓冲单次响应，大文件上线前需设置传输限额并验证流式代理。进程故障后的未确认外部调用需按供应商记录对账。

进一步诊断时，模型成功查询知识后又请求了不相关的素材和报价，报价被权限规则拒绝，耗时 52688 毫秒后转人工。最终适配器按用户询价与素材意图裁剪候选，当只剩结束或转人工两种选择时，向模型提交真实观察并要求返回布尔充分性判断。常规测试 `test_cli_insufficient_observation` 验证了模型可对非空证据判为不足并继续转接。

**2026-12-28 本地真实复测通过一次。** 隔离 Ollama、CPU、qwen2.5:3b，单次模型上限 150 秒，整轮上限 320 秒。合成问题“远行服务包附几份使用指南？”产生两次模型决策，第一次选择 search_knowledge，工具耗时 2 毫秒。第二次认可观察，返回 A 店已审的两份指南，运行状态 completed。服务端记录总耗时 16451 毫秒，pytest 单例 16.88 秒。该次记录只支持这一个问题在该环境上通过，不能外推到其他问法、稳定性、吞吐量或商业模型。

同日最终常规命令 `pytest -q tests/test_domain*.py tests/test_acceptance.py` 共 56 条通过、1 条按设计跳过，耗时 33.47 秒。跳过的是上面单独执行的本地模型用例。pytest-asyncio 提示公共配置尚未显式设置默认 fixture 事件循环作用域，未改动共享测试配置。
