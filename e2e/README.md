# 工具运行时浏览器回归

本仓脚本通过真实页面执行工具运行时的业务流程，按接口响应和页面结果断言，录制两张原生截图和一段无声视频。测试会写入当前隔离环境，不清理业务记录。

## 环境与样本

按 [运维手册](../docs/OPERATIONS.md) 在单独的临时数据库和文件目录初始化合成数据。使用已构建前端的本仓同源服务，默认地址为 `http://127.0.0.1:8614`。先确认 `/health` 返回 `service=atlas-harness` 与 `status=ok`。脚本不会启动、重置或迁移应用，也不会装入样本。

仅在此隔离环境将服务设置为 `ATLAS_ENV=test`、`ATLAS_LLM_MODE=offline`、`ATLAS_SECURE_COOKIE=0` 并把 `ATLAS_ORIGINS` 设为上述实际来源。正式环境保留 HTTPS 与安全 Cookie。浏览器只允许访问所选回环端口，后端依赖需要在服务端独立隔离。禁止将此流程指向生产库、真实订单或收费服务。

本场景复现跨仓联动。运行时的模型选择固定为 `HARNESS_PROVIDER=offline`，知识与媒体仍分别使用 P02 对话数据工坊和 P08 多模态素材库。配置 `HARNESS_KNOWLEDGE=peer`、`HARNESS_ASSETS=peer`。需要联动安全审计时再启用 `HARNESS_SAFETY=peer` 并启动 P01，独立隔离验收可使用 `HARNESS_SAFETY=local`。

在 P04 的 `ATLAS_PEERS_JSON` 中为 `atlas-conversations` 与 `atlas-assets` 配置 A 店隔离地址和不同的随机令牌。对端各自的 `ATLAS_SERVICES_JSON` 必须将对应令牌绑定到 `atlas-harness` 和 `shop-a`。P02 要有已审的 TRAVEL-01 指南，P08 要有同商品已发布的图文和 125 秒视频片段。浏览器通过本仓的媒体代理读实际内容。没有有效证据、引用或图像时，本用例会失败。

## 安装与运行

从仓库根目录执行。使用 Python 3.12 和独立虚拟环境。浏览器录制需要 Playwright 的浏览器组件，MP4 输出还需要系统 PATH 中的 `ffmpeg` 与 `ffprobe`，FFmpeg 需支持 libx264。媒体场景建议使用已安装的 Google Chrome，可通过 `CHROME_BIN` 指定浏览器可执行文件。首次安装依赖和浏览器时需要网络。

```bash
python3.12 -m venv e2e/.venv
source e2e/.venv/bin/activate
python -m pip install -r e2e/requirements.txt
python -m playwright install chromium
```

以下 Bash 命令在子 Shell 中读取独立的合成 A 店管理员账号与口令。输入内容不写入脚本或命令历史。确认标记表示已核对用户、数据源和服务端依赖。它不验证实际数据是否全部合成。

```bash
(
  read -r -p '合成验收账号 ' ATLAS_E2E_USER
  read -r -s -p '合成验收口令 ' ATLAS_E2E_PASSWORD
  printf '\n'
  export ATLAS_E2E_USER ATLAS_E2E_PASSWORD
  export ATLAS_E2E_CONFIRM=SYNTHETIC_ONLY
  python e2e/run.py --port 8614
)
```

只做断言与截图时，在最后一行命令末尾加 `--no-video`。修改端口时同步修改服务端允许的来源。不得开启 Python 优化模式，业务断言依赖正常的 assert 执行。可以用 `python e2e/run.py --help` 检查命令参数。

## 验收步骤

1. 确认顶部显示「离线模式」，在「运行调试」选择「多工具协作」，提交含指南、图片、讲解视频和报价的组合问题。
2. 查看运行结果与独立报价标记，在「执行瀑布」选择另一项工具，核对参数、执行方式和观察结果，再切换到「来源引用」，核实知识、图片、视频和报价引用四类证据。
3. 进入「运行记录」按本次运行编号定位，重新打开问题，展开「请求标识与模型」确认编号一致。

演示新增一次离线运行。报价由业务服务单独核验，不在演示中创建订单。

## 结果与故障排查

每次在 `e2e/artifacts/` 新建独立子目录。该目录已由本仓忽略，脚本不会覆盖 README 展示的正式素材。

| 文件 | 核对内容 |
| --- | --- |
| `overview.png`、`result.png` | 1440 × 940 的界面与结果截图，隐藏录制指针 |
| `walkthrough.mp4` | H.264 视频，跳过视频模式不会生成 |
| `report.json` | 运行时间、操作轨迹、API 路径和状态、控制台与页面错误，省略查询参数和请求体 |
| `failure.png` | 已进入页面后出现异常时尽力保存的排查截图 |

退出码 0 表示业务断言与素材检查通过。退出码 1 表示浏览器、接口、断言或录制失败，请核对报告。退出码 2 表示运行条件不完整，修正配置后再执行。切换预览主动取消图片或视频加载时，浏览器的取消事件单列在 `media_cancellations`。其他失败请求、HTTP 错误、页面异常或控制台错误均会使验收失败。

报告和截图只用于本地验收，分享前仍需人工核对画面及业务信息。若身份核验失败，请确认端口对应本仓、账号拥有合成 A 店管理员角色，并检查本地 Cookie 与来源配置。
