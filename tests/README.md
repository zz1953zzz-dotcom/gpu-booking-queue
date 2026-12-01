# GPU 预约系统测试说明

要复跑，请先完整解压 `源码与测试.zip`，在 `GPU课程工程` 根目录操作。Windows 10/11 x64 需 Python 3.14、Node.js 24、PostgreSQL 17。首次运行联网获取依赖。若只做课堂展示，可直接打开 [38 秒测试与 UI 演示](../demo/测试与UI演示.mp4)。

| 根目录入口 | 范围与产物 |
|---|---|
| 00-verify-delivery.cmd | 核对源码、SQL、600 秒视频和状态文件 |
| 01-test.cmd | 前端构建、请求恢复、56 核心后端、真实 Chromium 页面检查 |
| 04-full-test.cmd | 546 项完整后端用例和本版浏览器回归 |
| 02-start-demo.cmd | 启动数据库、Web 和扫描任务，供组员在浏览器独立操作 |

每次自动测试使用独立临时库，失败返回非零退出码。查看 `.local/check-日期时间/result.json`、`backend.log` 与 `browser/run.json`。公开的测试证据来自测试账号和独立数据库。

## 可在课堂重放的核对

11 月 30 日 20:02:56–20:04:45 的快速复跑中，后端 56 项在 23.470 秒内通过，浏览器 95 个检查点通过。组员在 GPU-03 建立预约 #4，12 月 1 日 18:00–19:00 改为 19:00–20:00。管理员预览 19:10–19:30 的维护，受影响列表仍含 #4，服务端回执为只读预览。三个时段均为北京时间。[同轮结果](evidence/quick-20261130-200256/result.json) · [浏览器逐步断言与回执](evidence/quick-20261130-200256/browser/run.json)

## 完整复跑

12 月 1 日 23:33:41 至 12 月 2 日 00:01:27（北京时间），从发布的源码包解压后运行完整入口，546 项后端用例全部通过（1,534.021 秒），真实 Chromium 的 95 个检查点全部通过（53.448 秒）。前端构建和请求恢复检查通过，临时测试库已移除。 [总回执](evidence/course-quality/full/result.json) · [后端逐例日志](evidence/course-quality/full/backend.log) · [浏览器 95 个检查点](evidence/course-quality/full/browser/run.json)

## 非功能证据

完整工程内 `docs/requirements-evidence.md` 对应 30 条 FR 和全部 5 条 NFR。并发、权限、查询性能及通知可见时效保留原证据与测量日期。11 月 27 日另有前次完整后端记录，旧 299 项 Chromium 专项在历史报告中。最新快速检查、构建包校验和真人接手各有独立记录。

本次另在实际配置副本运行 10→12→10，三个新进程对应新分配的窗口分别为 600、720、600 秒。12 分钟时 41 分钟空档跳过、42 分钟可容纳 30 分钟申请，恢复后原始配置一致。[配置往返回执](evidence/submission-config/result.json) · [真人接手与使用者测量单](../docs/真人接手与使用者记录.md)


## 专项复现（工程根目录 PowerShell）

```powershell
.\backend\.venv\Scripts\python.exe .\tools\audit_coursework.py
.\backend\.venv\Scripts\python.exe .\tools\check_claim_config.py
.\backend\.venv\Scripts\python.exe .\tools\check_offline_demo.py
.\backend\.venv\Scripts\python.exe .\tools\check_offline_demo.py --caddy C:\Tools\Caddy\caddy.exe
```

先运行 `01-test.cmd` 准备已锁定的依赖。最后一行把路径替换为本机的 Caddy 2.11.9 Windows x64 可执行文件；工程中 `ops/Caddyfile` 将同源静态资源和 `/api/` 分别交给构建产物与 Uvicorn。官方压缩包校验值见 [下载核对](evidence/course-quality/caddy-release-checksums.json)，发布实测见 [回执](evidence/course-quality/offline-caddy.json)。首次依赖下载需联网。
