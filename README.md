# 课题组 GPU 预约与排队系统

基于 BMAD 方法与 Codex 辅助开发的课题组 GPU 预约、排队及用卡管理系统，应用版本 **V2.3**。

系统面向一个课题组的学生、老师及 GPU 管理员，提供 GPU 查询、提前预约、立即使用、排队领取、续用、释放、设备维护和异常协调。查询依据系统登记信息；不提供实时剩余显存监测，也不直接中止、暂停或迁移服务器上的训练任务。

**查看材料：[离线材料导航](docs/材料导航.html) · [提交阅读说明](docs/提交阅读说明.md) · [当前提交状态](docs/当前提交状态.md)**

本 README 根据原提交说明整理，更新日期为 **2026-12-11**。目录以当前仓库根目录为起点；完整提交 ZIP 解压后，同一层目录名为“正式提交版”。

## 一、我们与 BMAD 智能体的交互过程

### 1. 从课题问题明确需求

小组先提出课题组用卡协调问题，再通过多轮问答逐项确认角色与权限、找卡条件、预约范围、等待顺序及异常处理。智能体给出建议和假设例子，小组作出选择或修改后，再写入产品简报及 PRD。课程设计决定与尚未验证的实际使用效果分别记录。

对应材料：[产品简报](_bmad-output/planning-artifacts/product-brief.md)、[PRD](_bmad-output/planning-artifacts/PRD.md)、[关键会话摘录](docs/AI关键会话摘录.md)。

### 2. 比较方案并确认架构与工程约定

在已确认需求上讨论模块化单体、事务与并发顺序、持久化截止时间、原请求恢复和权限校验。架构文档保留 **5 条 ADR**及被否决的备选与理由；项目上下文记录技术栈、版本和 **10 条工程约定**。

两项代表取舍：

- **DEC-004**：第一版采用登记的单卡总显存筛选，排除实时剩余显存查询。
- **DEC-027**：将原 Django 模板方案修改为前后端分离网页，前端负责交互，后端负责权限及业务判断。

对应材料：[架构设计](_bmad-output/planning-artifacts/architecture.md)、[项目上下文](_bmad-output/planning-artifacts/project-context.md)、[决策日志](decision-log.md)。日志中的代表测试证明范围有限，不据此断言方案成本更低或长期效果更好。

### 3. 拆分故事、实施、评审与验证

将业务拆成 **4 个史诗、24 张业务故事、338 条验收条件**，按故事交办、实现、评审、修补和验证，并在冲刺表记录状态。故事正文中的阶段性 `review` 或“待验收”保留历史语境，当前完成状态结合末尾关闭记录和冲刺表核对。

对应材料：[史诗与故事](_bmad-output/planning-artifacts/epics.md)、[冲刺状态表](_bmad-output/implementation-artifacts/sprint-status.yaml)、[验收断言索引](docs/验收断言索引.md)、[需求到证据索引](docs/requirements-evidence.md)。

### 4. 使用 BMAD 角色核对交付材料

后续交付修订记录了 Mary（分析师）、Amelia（开发）、John（产品经理）、Winston（架构师）的实际交办、公开回复和核对结果：梳理决定来源、修正脚本、统一当前状态，并交叉审查材料。

[BMAD 角色协作过程](docs/BMAD修订过程/README.md)与[最终封装修订过程](docs/最终封装修订/README.md)记录本轮加载技能、任务交办、反馈、修改及验证。实施读取 `bmad-build`；角色编排与具体路径按过程实录阅读。公开回复摘录不等同完整对话，也不把后来补录的材料冒充早期原始会话。

### 5. 保留人的决定及自动化执行边界

当前[决策日志](decision-log.md)共 **84 条**：43 条接受、3 条否决、12 条实质修改、26 条实施选择或授权执行记录。原 DEC-001～063 不改号，找回的 21 条从 DEC-064 起追加。3 条否决包含排除备选，不一概称为推翻智能体推荐。

主要开发、测试和交付借助 Codex 推进；决定来源、人员贡献与代理执行分别说明。[AI 使用说明](docs/AI使用说明.docx)和[小组贡献记录](docs/小组贡献记录.md)提供进一步依据。实验 A 的代理试次已有实现和共同评审，不能据此确认真人操作已经完成。

## 二、十项必交材料在哪里

十项指十类交付内容，不是只能保留十个文件。课程文档和证据直接展开；源码、测试代码与 SQL 放在“源码与数据库.zip”中。

| 序号 | 讲义要求的材料 | 文件在哪里 |
| --- | --- | --- |
| 1 | 产品简报 | [_bmad-output/planning-artifacts/product-brief.md](_bmad-output/planning-artifacts/product-brief.md) |
| 2 | PRD 需求文档 | [_bmad-output/planning-artifacts/PRD.md](_bmad-output/planning-artifacts/PRD.md) |
| 3 | 架构设计及 ADR | [_bmad-output/planning-artifacts/architecture.md](_bmad-output/planning-artifacts/architecture.md) |
| 4 | 史诗与用户故事 | 史诗：[_bmad-output/planning-artifacts/epics.md](_bmad-output/planning-artifacts/epics.md)；24 张业务故事卡：`_bmad-output/implementation-artifacts/spec-[1-4]-*.md`，逐项入口见[故事完成状态复核](docs/故事完成状态复核.md)；逐条验收：[docs/验收断言索引.md](docs/验收断言索引.md) |
| 5 | 项目上下文 | [_bmad-output/planning-artifacts/project-context.md](_bmad-output/planning-artifacts/project-context.md) |
| 6 | 冲刺状态表 | [_bmad-output/implementation-artifacts/sprint-status.yaml](_bmad-output/implementation-artifacts/sprint-status.yaml)；排期补充：[_bmad-output/planning-artifacts/iteration-plan.md](_bmad-output/planning-artifacts/iteration-plan.md) |
| 7 | 源码与测试 | [源码与数据库.zip](源码与数据库.zip)：包内 `backend/`、`frontend/`、`tests/` 为源码和测试代码，`database/` 为 SQL；已执行的测试证据直接展开在 `tests/evidence/`；追溯见 [docs/requirements-evidence.md](docs/requirements-evidence.md) |
| 8 | 人机决策日志 | [decision-log.md](decision-log.md)（当前目录） |
| 9 | 项目复盘与课程实验分析 | [retrospective.md](retrospective.md)（当前目录）；变更分析与实验配套记录：[docs/course-experiments.md](docs/course-experiments.md) |
| 10 | README 与 10 分钟演示录屏 | 本 README；Word 说明：[readMe.docx](readMe.docx)；完整视频：[10分钟系统演示.mp4](10分钟系统演示.mp4)（当前目录） |

配套入口：

- [材料导航](docs/材料导航.html)：十类材料、原业务故事和两段视频的集中入口。
- [测试与 UI 补充短片](docs/演示记录/测试与UI演示.mp4)：38 秒，与根目录主片分别保留。
- [验收范围说明](docs/验收范围说明.md)：区分功能实现、自动化检查与真人目标。
- [包内最终校验回执](docs/最终交付校验.json)：独立解压、清单、源码包及 Git 恢复检查。

## 三、最终文件结构

```text
项目根目录（提交 ZIP 中为“正式提交版/”）
├─ README.md                         本说明、十项材料索引及运行方法
├─ readMe.docx                       原 Word 版交互过程与文件结构说明
├─ decision-log.md                   人机决策日志
├─ retrospective.md                  项目复盘、度量和课程实验分析
├─ _bmad-output/
│  ├─ planning-artifacts/            简报、PRD、架构、史诗、上下文、迭代计划
│  └─ implementation-artifacts/      故事、补充任务、冲刺表、评审及证据
│     └─ process/                    Git bundle 与恢复说明
├─ docs/
│  ├─ 材料导航.html                   离线材料入口
│  ├─ 当前提交状态.md                 当前要求和完成范围
│  ├─ 提交阅读说明.md                 主体、历史及模拟材料阅读方法
│  ├─ BMAD修订过程/                  角色交办、回复与核对记录
│  ├─ 最终封装修订/                  封装修订及追溯记录
│  └─ 演示记录/测试与UI演示.mp4       补充短片
├─ tests/                            已执行测试证据与复跑说明
├─ 源码与数据库.zip                  前后端、SQL、测试代码及运行工具
└─ 10分钟系统演示.mp4                 600 秒演示主片
```

源码包解压到项目根目录后增加以下目录；其中 `tests/` 与已有证据目录合并，保留原文件：

```text
backend/       Django 后端、数据库迁移及锁定依赖
frontend/      Vue 前端、静态资源和构建配置
database/      SQL、恢复说明和导出验证记录
tests/         测试代码；执行证据保留在 tests/evidence/
tools/         启动、测试、SQL 导出和交付校验工具
ops/           同源发布配置及环境模板
```

原 24 张业务故事与补充封装任务分别统计；补充任务不计入 24 张业务故事。

## 四、查看与运行

### 只查看文档和视频

先解压完整提交包，再打开 `docs/材料导航.html`。不需要解压源码包或启动系统，即可阅读已展开的文档和播放视频。GitHub 中也可直接按本 README 的链接打开材料。

### 运行或复跑

1. 将根目录“源码与数据库.zip”解压到项目根目录，保持包内相对路径。
2. 按依赖说明准备运行环境和锁定依赖。首次准备 Python 包、前端依赖及 Chromium 需要联网；依赖、虚拟环境和本地 BMAD 安装不包含在源码包内。
3. 进入 `tools/`，先运行 `00-verify-delivery.cmd` 校验，再选择对应入口。

| 入口（均位于 tools/） | 用途 |
| --- | --- |
| `00-verify-delivery.cmd` | 校验交付文件 |
| `02-start-demo.cmd` | 启动系统，显示 READY 后按提示打开浏览器 |
| `01-test.cmd` | 前端构建、请求恢复、后端快速回归及真实浏览器检查 |
| `04-full-test.cmd` | 完整后端及浏览器回归 |
| `03-export-database.cmd` | 导出和核对 SQL |
| `05-独立接手.cmd` | 可选配置回归工具；原计时不作为当前 NFR-004 门槛 |

已记录的环境：Windows、Python **3.14.10**、Node.js **24.22.3**、npm **11.19.1**、PostgreSQL **17.12**。具体依赖由包内锁文件固定。PostgreSQL 程序优先安装到英文目录；演示账号及随机密码由启动入口在本机生成。

[测试范围与复跑](tests/README.md) · [需求到证据索引](docs/requirements-evidence.md)

SQL 恢复说明位于源码包内的 `database/README.md`，解压源码后查看。源码解压后的封装核对命令和前置条件另见[提交阅读说明](docs/提交阅读说明.md)。

## 五、已有测试与当前完成状态

### 已记录的测试结果

2026-12-02 的本机实测：**56 项后端快速测试通过，耗时 14.115 秒；95 个浏览器检查通过，耗时 51.335 秒**。覆盖真实预约、改期、冲突入队、释放、领取、设备登记和维护预览；改参 10→12→10 分钟、空档边界、六账号查卡及管理员维护演练另有记录。

[原始结果](tests/evidence/live-recheck-20261202/summary.json) · [浏览器操作与截图](tests/evidence/live-recheck-20261202/quick/browser/run.json) · [测试短片](docs/演示记录/测试与UI演示.mp4)

上述是历史实跑结果，本次 README 整理没有重跑业务测试。后续封装检查、原业务回归和代理演练按各自日期、版本及范围阅读，不混为一次测试。

### 当前状态

| 项目 | 当前口径 |
| --- | --- |
| 业务故事 | 4 个史诗、24 张业务故事已完成，338 条验收条件保留；原计划未记录不表示故事未完成。 |
| 实际起止 | 24 行沿用既有来源；原计划日期标为“未记录”，不倒填、不据此推断延期。 |
| NFR-004 | DEC-062 已将其调整为可维护性与运行复现，不再附加未参与开发者、60 分钟或另一台机器条件。 |
| 实验 A | 代理代执行两组及共同评审已完成；同一真人操作条件仍未执行。 |
| 实验 B | 按用户转达的教师通知，本次不列为必做或缺交；既有自主工程变更作为可选材料。 |
| SM-01 / SM-02 | 六账号查卡与维护自动化演练有证据；真人参与者仍为 0，不能记为真人目标通过。 |

[故事完成复核](docs/故事完成状态复核.md)、[当前提交状态](docs/当前提交状态.md)及[验收范围](docs/验收范围说明.md)说明来源和适用范围。两份 Word、旧日志、失败与模拟材料按原日期保留；旧“实验 B 暂缓”等文字以当前状态页为准。

离线导航的自主工程变更已完成，保存了真实需求、事前分析、估算、批准、实施及验证：[变更方案](_bmad-output/planning-artifacts/sprint-change-proposal-2026-12-07-material-navigation.md) · [补充任务](_bmad-output/implementation-artifacts/delivery-nav-01.md) · [课程实验说明](docs/course-experiments.md)。

[实验 A 操作单](docs/acceptance-records/experiment-a-20261207/README.md)与[代理执行报告](docs/acceptance-records/experiment-a-20261207/代理执行报告.md)分别保存准备步骤和已发生结果。

## 六、小组分工与 AI 使用

| 成员 | 负责方向 |
| --- | --- |
| 林建华 | 组长，统筹及产品场景 |
| 谢智贤 | 需求管理及预约流程 |
| 董虹妙 | 系统架构及排队规则 |
| 陈禹任 | 系统集成、测试及交付 |

以上为小组登记的负责方向。原规划署名、提交和证据见[小组贡献记录](docs/小组贡献记录.md)。成员说明主要开发、测试与交付借助 Codex 推进；不根据署名推断个人独立编写全部代码或实际工时。

使用 Codex 与 BMAD Method **6.12.1**。已有会话证据涉及 `gpt-6-astra`、`gpt-6.1-sol`、`gpt-6.2-astra`，界面阶段使用 `frontend-design` 和 UI UX Pro Max。具体调用、版本和证据边界见[关键会话摘录](docs/AI关键会话摘录.md)、[AI 使用说明](docs/AI使用说明.docx)与[BMAD 修订过程](docs/BMAD修订过程/README.md)。

## 七、Git 历史与交付核对

`_bmad-output/implementation-artifacts/process/gpu-system-v2.bundle` 保存可恢复的提交及分支，恢复方法以[过程目录说明](_bmad-output/implementation-artifacts/process/README.md)为准。它保留原作者和日期，不将后建历史倒填为早期状态流转。

```powershell
git clone --config core.longpaths=true --config core.autocrlf=false .\_bmad-output\implementation-artifacts\process\gpu-system-v2.bundle GPU-Git
git -C GPU-Git log --all --oneline
```

源码包内的 `tools/MANIFEST.json` 记录文件清单和哈希，包装产物的循环引用排除项按清单说明阅读。[包内最终校验](docs/最终交付校验.json)记录独立解压、源码包及 Git 恢复核对；不等同真人验收或本轮重跑全部业务测试。
