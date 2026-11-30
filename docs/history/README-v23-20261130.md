# 课题组 GPU 资源管理系统 V2.3

**最新交付：20261130-191758**。视频为本次重新录制，随包路径 [demo/10分钟系统演示.mp4](demo/10分钟系统演示.mp4)。对应源码、SQL、点击测试入口和过程文件均在本包；[交付更新记录](docs/latest-delivery-refresh.json)包含视频SHA256、录制来源及未变化源码核对。原有桌面视频保留。

管理记录版：登录后进入工作台，侧栏和页面标签切换独立功能页；预约、用卡、等待和设备用表格查询、筛选、分页，选择记录后办理。组员办理查询、预约、用卡和排队；管理员维护设备、预览维护影响、协调安排及处理故障。页面通过真实 Django API 读写 PostgreSQL，工作台统计来自当前账号的实际记录。

用户指定的UI UX Pro Max技能已安装并实际运行搜索；V2.2较保守的样式细调不足，本轮按数据密集后台方向重做结构与操作。技能已下载并导入本机Codex，见 [安装核对](docs/ui-ux-pro-max-installation.json)；后续界面修改遵循 [设计基准](design-system/gpu-campus-console-v23/MASTER.md)。

V2.3重做了实际页面结构：浅色导航、本人预约时间轴、管理员服务器分组台账、左筛选/右结果的设备查询、列表/卡片切换、表格排序与功能搜索。详情中的关键事实和办理操作分区。界面见 [工作台](docs/screenshots/workbench.png)、[设备查询](docs/screenshots/v23-search-list.png)、[结构化详情](docs/screenshots/v23-reservation-detail.png)。[设计基准](design-system/gpu-campus-console-v23/MASTER.md)记录了技能搜索的采用与否决范围。

**先看 [00-要求逐项验收.md](00-要求逐项验收.md)**：你提出的R01–R14分别对应实现、文件、操作和证据。

本轮（2026-11-30）实跑：**56项核心后端、95个浏览器检查点通过；SQL新库还原通过**。后端业务源码未变化，完整546项保留2026-11-27原实跑时间。V2.3正常速度600秒视频展示新工作台、日期/列表切换、功能搜索、查询视图、预约改期、排队释放领取、设备登记与维护预览。见 [本轮验证](docs/v23-validation.json)。

**先完整解压到较短路径（例如 `D:\GPU-System`），再双击下列入口。不要在 ZIP 预览内运行。**

| 点击入口 | 执行内容 |
|---|---|
| [00-verify-delivery.cmd](00-verify-delivery.cmd) | 不用安装项目依赖：核对必交文件、源码/SQL/视频哈希、状态副本和本版报告；功能测试另点01 |
| [01-test.cmd](01-test.cmd) | 快速验收：构建前端、请求恢复校验、后端核心测试、新版浏览器回归；最终显示 PASS / 非零失败退出码 |
| [02-start-demo.cmd](02-start-demo.cmd) | 启动数据库、后端、扫描任务、前端，自动打开系统页面 |
| [03-export-database.cmd](03-export-database.cmd) | 演示服务运行时导出 SQL，并在全新临时库验证恢复 |
| [04-full-test.cmd](04-full-test.cmd) | 完整546项后端再执行新版浏览器回归；本机完整后端约25分钟 |
| [10分钟系统演示.mp4](demo/10分钟系统演示.mp4) | 正常速度的实际页面操作，无解说、无字幕、无桌面或 Codex 界面 |

Markdown 阅读器若不支持直接启动 `.cmd`，在文件夹中双击同名文件即可。每次测试的详细日志和结果写入 `.local/check-日期时间/`，失败会返回非零退出码；不能只看窗口里某一行绿色文字。

## 首次启动

1. Windows 10/11 x64，安装 **Python 3.14、Node.js 24（含 npm）、PostgreSQL 17**，将 Python / Node 加入 PATH。默认 PostgreSQL 安装目录会自动识别。依赖按包内锁文件安装，首次运行需联网下载 Python/npm 依赖及 Chromium。
2. 双击 [02-start-demo.cmd](02-start-demo.cmd)。默认前端 `http://127.0.0.1:5173/`、后端 `http://127.0.0.1:8000/`，数据库使用空闲端口。启动窗口显示 READY 后打开浏览器。
3. 查看首次启动生成的 `.local/demo-accounts.json`：`demo-member` 和 `demo-waiter` 为组员，`demo-admin` 为管理员，密码在本机随机生成。
4. 初始演示数据：**3 个虚构账号、2 台服务器、6 张 GPU、3 条次日/后日预约**。再次启动保留本机数据。结束时在启动窗口按 Ctrl+C 关闭本次服务。

启动器使用项目 `.local/postgres-data` 内独立数据库实例，仅监听本机，不需要填写其他数据库密码。`01/04` 测试另建唯一测试库，测试结束删除该测试库，不清空持久演示库。

这台电脑已有的本次 Python 3.14 / Node 24 / PostgreSQL 17 工具缓存会自动识别；转发到其他电脑时仍需先安装上面的依赖。不会把缓存或虚拟环境打入源码 ZIP。Windows 中文目录的启动、数据库路径校验与测试另做了搬迁验证。

若依赖安装在自定义位置，在 PowerShell 设置 `GPU_PYTHON`、`GPU_NODE`、`GPU_NPM`、`GPU_PG_CTL` 为对应可执行文件路径，再执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\launch.ps1 -Mode start
# -Mode test / full / export 对应另外三个入口
```

8000/5173 端口被占用时，先关闭占用服务，或使用：

```powershell
python .\tools\course.py start --backend-port 8800 --frontend-port 5180
```

## 源码、数据库和交付文档

| 位置 | 内容 |
|---|---|
| [frontend/](frontend/) | Vue 3 前端：登录、固定侧栏、工作台、15 个角色可见模块；Vite 通过 `/api` 代理访问后端 |
| [backend/](backend/) | Django / DRF 后端：认证、权限、业务服务、迁移、真实 PostgreSQL 测试 |
| [database/](database/README.md) | `schema.sql` 结构、`gpu_reservation_demo.sql` 演示数据快照、恢复验证报告 |
| [tests/](tests/README.md) | 新版端到端测试与录制入口；实际浏览器请求，无业务 API 模拟 |
| [tools/](tools/) | 本机服务、独立数据库、测试、SQL 导出脚本 |
| [decision-log.md](decision-log.md) | 原 33 条决策及本次系统重构决策，标明被否决方案和理由 |
| [iteration-plan.md](iteration-plan.md) / [sprint-status.yaml](sprint-status.yaml) | 原 24 个故事和本次 V2 重构迭代、测试及交付状态 |
| [retrospective.md](retrospective.md) | 前后对比、实测度量、实验 A/B 的现有结论及缺口、后续行动 |
| [docs/v23-validation.json](docs/v23-validation.json) | 本版实跑结论，日志和截图见 `tests/evidence/` |
| [process/](process/README.md) | 本轮实际 Git 提交记录与可恢复的 Git bundle；历史材料来源说明 |

前端、后端和数据库目录分别交付；开发启动仍由一个脚本协同启动，便于同学运行。数据库 SQL 是课程提交快照，正常启动使用迁移和动态演示数据，无需先手动导入。源码与依赖环境分离，不转发 `.venv/`、`node_modules/`、`.local/` 或本机随机密码。

## 系统页面和演示流程

组员：工作台 → 设备查询与申请 → 我的预约 → 我的用卡 → 排队与领取 → 消息中心 → 安排协调 → 维护调整确认 → 原申请恢复 → 账号信息。

管理员：工作台 → 设备查询 → 设备台账 → 维护影响预览 → 维护计划 → 故障与恢复 → 释放核实 → 安排协调 → 消息中心 → 账号信息。管理员功能同时受后端权限校验约束。

演示依次操作：登录与工作台、设备查询、提前预约和改期、立即使用、另一组员冲突排队、原使用者释放、等待者领取和释放、管理员登记 GPU、维护影响预览及管理模块。视频里的操作发生在独立虚构演示数据库内。章节时间见 [demo/README.md](demo/README.md)。

本系统登记预约、占用及交接事实，不执行服务器上的训练任务、不采集实时剩余显存、不提供校级学籍/成绩管理。GPU 调度规则沿用课程已实现范围。

## 测试口径与过程材料

快速入口运行 `accounts`、`devices.test_application`、`devices.test_search`、`devices.test_maintenance_preview` 后端核心分支，以及 `tests/system_e2e.py`。浏览器覆盖角色导航/直达保护、页面标签、草稿和筛选保留、状态/关键词筛选、分页、按记录办理、手机表格、预约改期、冲突排队、释放领取、设备登记后补填和维护预览。完整入口把后端范围扩展到 `accounts devices` 的 546 项。

旧 `frontend/tests/browser_*.py` 是原版页面的历史专项脚本，部分定位依赖原单页布局；本版主入口不声称这些旧 299 项浏览器专项全部重跑。NFR 性能/通知旧测量的证据口径及本版重跑范围见 [tests/README.md](tests/README.md)。

本版包含V2.0、V2.1、V2.2和V2.3的真实本地 Git 多次提交，可通过 bundle 恢复。这是本轮 AI 辅助实现过程，不代表原 24 故事完整开发历史或组员个人贡献。成员姓名学号、实际分工、真人接手测量和课程实验 A/B 原始对照仍须团队补齐，详见 [DELIVERY-MISSING.md](DELIVERY-MISSING.md)。

AI 使用声明：Codex 辅助 UI 重构、脚本、自动测试、文档及网页操作录制，使用 frontend-design 及用户指定的 [UI UX Pro Max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) 技能指导布局与本轮美化；不把自动操作写成真人实验或小组成员贡献。原业务规则和历史证据保留来源日期。
