# f-261228-atlas-harness · 工具运行时

记录一次咨询里模型选了什么工具、工具返回了哪些证据，以及何时需要停止重试或转人工。工具的执行权限和预算在服务端检查。

## 首次部署

使用 [Compose 脚本](../../docs/QUICKSTART.md) 时空库可自动建表。需要分离建表权限的正式环境可先由数据库管理员准备独立 PostgreSQL 17、vector 扩展和应用角色。再由目标表所有者在空库执行下列 SQL 文件。命令通过本机 libpq 的 PGHOST、PGDATABASE、PGUSER 和受限凭据文件选择目标。

```bash
psql -X -v ON_ERROR_STOP=1 -f versions/f-261228-atlas-harness/ddl.sql
python -m app.schema_check
```

运行检查前将 `DATABASE_URL` 设置为同一数据库的 SQLAlchemy 连接地址。核对成功后设置 `ATLAS_BOOTSTRAP_SCHEMA=0`。SQL 文件与自动建表二选一。脚本以事务执行，遇到已存在的表会停止，不能用于覆盖旧库。应用首次启动时第三方组件可另行维护自身的检查点结构。

## 业务初始化与升级

正式空库创建本店管理员后，可通过「商品与知识」登记商品、发布和撤下知识，并将问题带入调试。详见[本地商品与知识管理](../../docs/ENGINEERING.md#本地商品与知识管理)。独立演示只提供媒体索引，复现录屏中的知识、图片和可播放视频需按[跨服务联调说明](https://github.com/along315/atlas-advisor/tree/f-261228-atlas-advisor/integration)配置 P02、P08。

本次为首个独立版本，没有生产数据回填。测试样本通过 `app.bootstrap --seed` 在受控空库中生成。真实账号和口令不随脚本分发。保留原版本与业务卷，升级前运行备份并在新卷恢复验证。发生不兼容时停止写入，在隔离恢复实例上核对账号、店铺、角色、文件和未完成任务，确认后再切换流量。

[接口结构](../../docs/API.md) · [实测与限制](../../docs/VERIFICATION.md)
