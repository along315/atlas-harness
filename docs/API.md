# HTTP 接口索引

以下列表从应用路由生成。参数、请求结构和响应类型请导入 [OpenAPI 文档](openapi.json)。接口按会话授权，未登录返回 401，无操作权限时返回 403。浏览器修改请求须来自允许的来源，凭据不要放入 URL。

| 方法 | 路径 | 处理说明 |
|---|---|---|
| GET | `/health` | 无参数，检查数据库连通性后返回状态字典，数据库异常使探针失败 |
| POST | `/api/auth/login` | 校验 Login、Request 来源和 Session，给 Response 设置 Cookie，返回身份字典，失败抛 401 或 429 |
| POST | `/api/auth/logout` | 从 Request 读取令牌，在 Session 和 Response 同时撤销，返回状态字典，数据库异常回滚 |
| GET | `/api/auth/me` | 返回 Actor 身份字典，身份缺失由依赖抛 401 |
| GET | `/api/audit` | 按 Actor 店铺从 Session 分页读取审计，整数 limit 和 offset 限制范围，可选追踪串筛选；返回字典，越权或参数无效抛 HTTPException |
| GET | `/ready` | 接收 Request，仅返回包含 ready 布尔值的 JSONResponse，未就绪为 503，无预期异常 |
| GET | `/api/admin/readiness` | 按 Request 与已认证管理员 me（Actor）实时核验本店，返回字典，未登录或越权由依赖抛 HTTPException |
| GET | `/api/tickets` | 按可选状态字符串、整数页长及偏移、Session 与 Actor 返回本店工单字典，越权抛 403 |
| GET | `/api/demonstrations` | 以整数页长及偏移、Session 和 Actor 查询本店示范，返回分页字典，越权抛 403 |
| POST | `/api/demonstrations` | 以 ExampleInput、Session 和 Actor 创建示范并关联工单，返回详情字典，冲突或违规抛 409、422 |
| GET | `/api/demonstrations/{demo_id}` | 按示范标识字符串、Session 和 Actor 返回完整版本字典，不可见抛 404 |
| POST | `/api/demonstrations/{demo_id}/versions` | 按字符串标识、Edit、Session 和 Actor 追加草稿，返回详情字典，版本冲突或违规抛 409、422 |
| POST | `/api/demonstrations/{demo_id}/review` | 按标识字符串、Review、Session 和主管 Actor 审批或回退，返回详情字典，非法状态抛 409、422 |
| GET | `/api/local/products` | 用 session（Session）分页返回 me（Actor）本店商品 dict，offset 和 limit 为整数偏移及页长，数据库异常向上传递 |
| POST | `/api/local/products` | 将 data（ProductInput）登记到 me（Actor）的店铺，session 为 Session，返回商品 dict，危险内容或重复编号抛 422、409 |
| PUT | `/api/local/products/{product_id}` | 以 product_id（str）和 data（ProductChange）更新 me（Actor）本店商品，session 为 Session，返回 dict，越权、冲突或内容错误抛 404、409、422 |
| GET | `/api/local/products/{product_id}/references` | 以 product_id（str）、session（Session）和 me（Actor）分页查询当前版本，offset、limit 为整数，返回 dict，商品不可见抛 404 |
| POST | `/api/local/products/{product_id}/references` | 使用 product_id（str）、data（KnowledgeInput）、session（Session）及 me（Actor）新增问题，返回 dict，错误抛 404、409 或 422 |
| PUT | `/api/local/products/{product_id}/references/{reference_id}` | 按 product_id 及 reference_id（字符串）修订知识，data 为 KnowledgeChange，session 为 Session，me 为 Actor，返回 dict，错误抛 404、409 或 422 |
| GET | `/api/local/products/{product_id}/references/{reference_id}/history` | 按商品与知识字符串、Session 及 Actor 查本店历史，offset 与 limit 为整数，返回版本列表 dict，不可见抛 404 |
| GET | `/api/playbooks/{product_id}` | 按商品字符串、Session、Actor、整数偏移及页长取得总纲字典，不可见抛 403 或 404 |
| POST | `/api/playbooks/{product_id}/versions` | 按商品字符串、Draft、Session 和 Actor 保存人工或自动草案，返回总纲字典，来源、版本或模型异常抛 HTTPException |
| POST | `/api/playbooks/{product_id}/review` | 按商品字符串、Review、Session 及主管 Actor 审批、回退或停用，返回总纲字典，权限或状态冲突抛 HTTPException |
| GET | `/api/runtime` | 按当前 Actor 与 Session 返回适配模式、预算和本店演练能力的字典，错误配置抛 503 |
| GET | `/api/runtime/ready` | 依据当前 Actor 检查必需适配器的店铺绑定，返回配置就绪字典，缺少依赖抛 503 |
| GET | `/api/runs` | 按整数页长和偏移、可选追踪串、Session 及 Actor 返回本店运行列表字典，数据库错误向上传递 |
| POST | `/api/runs` | 以 RunInput、后台任务容器、Session 和 Actor 开始运行，返回快照字典，冲突或超额抛 409、422 |
| GET | `/api/runs/{run_id}` | 按字符串标识、Session 和 Actor 返回运行详情字典，越权或不存在抛 404 |
| POST | `/api/runs/{run_id}/cancel` | 用字符串标识、Session 及 Actor 撤回运行，返回当前快照字典，越权抛 404，终态冲突抛 409 |
| POST | `/api/runs/{run_id}/resume` | 按字符串标识、Session 与 Actor 接管超时或中断任务，返回详情字典，失权或冲突抛 404、409 |
| GET | `/api/runs/{run_id}/media/{media_id}` | 按运行、媒体标识字符串、可选字节范围、Session 和 Actor 返回媒体 Response，拒绝抛 404、416、502 |
| DELETE | `/api/sessions/{session_id}` | 按会话标识字符串、Session 与 Actor 删除本人已结束会话正文，返回数量字典，运行中抛 409 |
| POST | `/api/retention` | 按整数保留天数、Session 和管理员 Actor 批量清理本店过期记录，返回数量字典，越权抛 403 |
