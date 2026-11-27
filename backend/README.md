# 后端

Django / DRF + PostgreSQL 17。`accounts/` 提供数据库会话、角色及 CSRF；`devices/` 包含设备、申请、预约、用卡、等待、领取、维护协调、故障与释放核实；`devices/migrations/` 为数据库迁移。接口契约见 `../docs/api-contract.md`。

本版前端重构继续使用已有接口，不用前端状态代替服务端事实。管理命令 `scan_matching`、`scan_reservation_starts` 配合请求恢复扫描维持交接与截止处理，根目录启动器会一并启动。

推荐从根目录 `02-start-demo.cmd` 启动，或执行 `04-full-test.cmd` 在全新测试库运行 `manage.py test accounts devices --noinput -v 2`。单独运行须按 `.env.example` 配置 Django 密钥和 PostgreSQL，测试必须使用独立测试库；无需接入学校现有数据库。

SQL 结构与演示快照在 `../database/`。Python 依赖使用本目录的 `requirements*.lock` 安装，不随源码交付 `.venv/`。
