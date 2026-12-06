# 课题组 GPU 预约与排队系统

本目录为 2026-12-02 整理的小组课程提交版，应用版本 V2.3。小组确认本轮采用自动化验收交付。执行方式和课程签收条件见 [验收范围](docs/验收范围说明.md)。

## 十项必交材料在哪里

以下路径均以当前“正式提交版”文件夹为起点。十项是十类交付内容；文档直接展开，源码与 SQL 放在“源码与数据库.zip”中。

| 序号 | 讲义要求的材料 | 文件在哪里 |
| --- | --- | --- |
| 1 | 产品简报 | [_bmad-output/planning-artifacts/product-brief.md](_bmad-output/planning-artifacts/product-brief.md) |
| 2 | PRD 需求文档 | [_bmad-output/planning-artifacts/PRD.md](_bmad-output/planning-artifacts/PRD.md) |
| 3 | 架构设计及 ADR | [_bmad-output/planning-artifacts/architecture.md](_bmad-output/planning-artifacts/architecture.md) |
| 4 | 史诗与用户故事 | 史诗：[_bmad-output/planning-artifacts/epics.md](_bmad-output/planning-artifacts/epics.md)；24 张故事卡：`_bmad-output/implementation-artifacts/spec-*.md`；逐条验收：[docs/验收断言索引.md](docs/验收断言索引.md) |
| 5 | 项目上下文 | [_bmad-output/planning-artifacts/project-context.md](_bmad-output/planning-artifacts/project-context.md) |
| 6 | 冲刺状态表 | [_bmad-output/implementation-artifacts/sprint-status.yaml](_bmad-output/implementation-artifacts/sprint-status.yaml)；排期补充：[_bmad-output/planning-artifacts/iteration-plan.md](_bmad-output/planning-artifacts/iteration-plan.md) |
| 7 | 源码与测试 | [源码与数据库.zip](源码与数据库.zip)：包内 `backend/`、`frontend/`、`tests/` 为源码和测试代码，`database/` 为 SQL；已执行的测试证据直接展开在 `tests/evidence/`；追溯见 [docs/requirements-evidence.md](docs/requirements-evidence.md) |
| 8 | 人机决策日志 | [decision-log.md](decision-log.md)（当前目录） |
| 9 | 项目复盘与课程实验分析 | [retrospective.md](retrospective.md)（当前目录）；实验配套记录：[docs/course-experiments.md](docs/course-experiments.md) |
| 10 | README 与 10 分钟演示录屏 | 本 README；Word 说明：[readMe.docx](readMe.docx)；完整视频：[10分钟系统演示.mp4](10分钟系统演示.mp4)（当前目录） |

### 其他配套材料

- **成员分工**：[docs/小组贡献记录.md](docs/小组贡献记录.md)。
- **AI 使用声明与交互记录**：[docs/AI使用说明.docx](docs/AI使用说明.docx)、[docs/AI关键会话摘录.md](docs/AI关键会话摘录.md)。
- **测试与 UI 短视频**：[docs/演示记录/测试与UI演示.mp4](docs/演示记录/测试与UI演示.mp4)，与根目录的十分钟视频分别保留。
- **Git 提交过程**：`_bmad-output/implementation-artifacts/process/` 内的 bundle 和记录。
- **实际验收范围**：[docs/验收范围说明.md](docs/验收范围说明.md)。本表用于定位材料，不代表未执行的验收已经通过。

需要查看代码和 SQL 时，再把“源码与数据库.zip”解压到当前目录；阅读以上课程文档和播放视频无需解压源码包。

## 目录布局（按讲义 BMAD 约定）

```text
正式提交版/
├─ readMe.docx                 BMAD 交互过程和最终文件结构
├─ README.md                   十项材料位置与查看方式
├─ decision-log.md             人机决策日志
├─ retrospective.md            复盘、度量与课程实验
├─ _bmad-output/
│  ├─ planning-artifacts/      简报、PRD、架构、史诗、上下文、迭代计划
│  └─ implementation-artifacts/ 故事、冲刺表、评审、证据和 Git 历史
├─ docs/                       分工、AI 说明、契约和验收索引
├─ tests/                      已执行测试的证据与复跑说明
├─ 源码与数据库.zip             前后端、SQL、测试代码、tools 和 ops
└─ 10分钟系统演示.mp4
```

十项材料位置见文首索引。课程文档与过程材料保持展开，源码包按相对目录保存。

## 查看与运行

文档和视频可直接查看。需要源码或 SQL 时，将“源码与数据库.zip”解压到当前正式提交版目录，保持包内目录结构；测试日志已在 tests/evidence/ 展开。需要复跑时再进入解压后的 tools 文件夹，先双击 00-verify-delivery.cmd 校验文件，再按用途选择入口；下表均为 tools 内的文件。

| 入口 | 用途 |
| --- | --- |
| 02-start-demo.cmd | 启动系统，显示 READY 后按提示打开浏览器 |
| 01-test.cmd | 前端构建、请求恢复、后端快速回归和真实浏览器检查 |
| 04-full-test.cmd | 完整后端及浏览器回归 |
| 03-export-database.cmd | 导出和核对 SQL |
| 05-独立接手.cmd | 现场接手记录与配置验证 |

环境为 Windows，Python 3.14.10、Node.js 24.22.3、npm 11.19.1、PostgreSQL 17.12，依赖由锁文件固定。首次准备依赖和 Chromium 需要联网。PostgreSQL 程序优先安装到英文目录，中文项目目录已在本轮重试中实际启动并通过测试。演示账号及随机密码由启动入口在本机生成。

[测试范围与复跑](tests/README.md) · [需求到证据索引](docs/requirements-evidence.md) · [数据库恢复说明](database/README.md)

## 本轮实测

2026-12-02，56 项后端快速测试通过，耗时 14.115 秒；95 个浏览器检查通过，耗时 51.335 秒。真实办理预约、改期、冲突入队、释放、领取、设备登记和维护预览。改参 10→12→10 分钟及空档边界、六账号查卡和管理员维护演练通过。

[原始结果](tests/evidence/live-recheck-20261202/summary.json) · [界面操作与截图](tests/evidence/live-recheck-20261202/quick/browser/run.json) · [38 秒测试演示](docs/演示记录/测试与UI演示.mp4)

## 分工与 AI 使用

组长林建华负责统筹与产品场景；谢智贤负责需求和预约流程；董虹妙负责架构及排队规则；陈禹任负责集成、测试与交付。原规划提交与本轮分工见 [小组贡献记录](docs/小组贡献记录.md)。主要开发、测试和交付由陈禹任借助 Codex 推进。

使用 Codex 和 BMAD Method 6.12.1。已有会话证据涉及 gpt-6-astra、gpt-6.1-sol、gpt-6.2-astra，界面使用 frontend-design 与 UI UX Pro Max。实际会话及版本依据见 [AI 会话摘录](docs/AI关键会话摘录.md) 和 [AI 使用说明](docs/AI使用说明.docx)。

## Git 与提交版本

_bmad-output/implementation-artifacts/process/gpu-system-v2.bundle 保存可还原的 main、原小组规划及模拟变更分支。本次整理新增的目录清单和文档位置由 tools/MANIFEST.json 记录，保留原 Git 作者和时间。

```powershell

git clone --config core.longpaths=true --config core.autocrlf=false .\_bmad-output\implementation-artifacts\process\gpu-system-v2.bundle GPU-Git

git -C GPU-Git log --all --oneline

```

本轮范围和执行条件见 [验收范围说明](docs/验收范围说明.md)，现场表见 docs/acceptance-records/。
