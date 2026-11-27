> 历史材料（截至 2026-11-21）。本版 V2 的 SQL、视频、Git 和实跑状态请以根目录 README、DELIVERY-MISSING.md 及 docs/v2-validation.json 为准。以下保留原验收口径，历史性能与浏览器数字不冒充本轮重测。

# BMAD 课程项目

当前项目为「课题组 GPU 预约与排队系统」。规划基线为 V1.0。4个史诗、24个故事现已验收关闭。最新实现/复审结束2026/11/21 18:15:17，4.5验收登记19:01:59；课程最终提交仍缺实验、真人演练、录屏、团队及Git材料。

## 环境

- BMAD Method 6.12.1，包含核心模块和 BMad Method 模块。
- Codex 技能入口位于 `.agents/skills/`。
- 当前用户配置为中文交流、中文文档及初学者解释。
- 规划产物放入 `_bmad-output/planning-artifacts/`。
- 实施产物放入 `_bmad-output/implementation-artifacts/`。

## 本地启动（全部已实现故事共用）

在 Windows PowerShell 中从仓库根目录开始。使用 Python 3.14.10、Node.js 24.22.3、npm 11.19.1 和 PostgreSQL 17.12。先检查 `python --version`、`node --version`、`npm --version`，并在 PostgreSQL 中执行 `SHOW server_version;`。

准备一个空的 PostgreSQL 开发库和有权在库中执行迁移的账号。下面的库名和用户名以 `gpu_story11_dev` 为例，按实际开发库设置。

如果尚未创建开发库，可用 PostgreSQL 管理员在 PowerShell 中执行以下命令。将 `createuser.exe` 和 `createdb.exe` 所在的 PostgreSQL `bin` 目录加入当前终端的 PATH 后再执行。

```powershell
createuser --host 127.0.0.1 --username postgres --pwprompt gpu_story11_dev
createdb --host 127.0.0.1 --username postgres --owner gpu_story11_dev gpu_story11_dev
```

```powershell
cd backend
python -m venv .venv
$gpuPython = ".\.venv\Scripts\python.exe"
& $gpuPython -m pip install --require-hashes -r requirements-bootstrap.lock
& $gpuPython -m pip install --require-hashes -r requirements.lock

$env:DJANGO_SECRET_KEY = & $gpuPython -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
$env:POSTGRES_HOST = "127.0.0.1"
$env:POSTGRES_PORT = "5432"
$env:POSTGRES_DB = "gpu_story11_dev"
$env:POSTGRES_USER = "gpu_story11_dev"
$env:POSTGRES_PASSWORD = [System.Net.NetworkCredential]::new("", (Read-Host "PostgreSQL 密码" -AsSecureString)).Password
& $gpuPython manage.py migrate
```

在该开发库中交互式预配三个验收账号。命令会隐藏密码输入，要求确认密码，并拒绝覆盖同名账号。

```powershell
& $gpuPython manage.py provision_account story11-member --role member
& $gpuPython manage.py provision_account story11-admin --role admin
& $gpuPython manage.py provision_account story11-dual --role member --role admin
& $gpuPython manage.py runserver 127.0.0.1:8000
```

故事 2.10 的原申请恢复随 Django Web 服务自动启动，`runserver`（WSGI）和 Uvicorn（ASGI）均适用。已保存且原处理进程消失的申请按原顺位恢复；提前预约从数据库恢复可访问时固定 30 秒窗口，重启不延长。页面的「原申请查询与重试」可核对丢响应或刷新后的请求，未找到原记录时可明确选择按原编号和原参数重新发送。当前预约和用卡仍以各自列表为准。

单独运行恢复扫描可使用 `python backend/manage.py scan_applications`，一次扫描使用 `--once`。真实进程验收脚本为 `backend/devices/verify_recovery_process.py`，必须指定新的 `POSTGRES_TEST_DB` 和保存输出的 `STORY210_EVIDENCE_DIR`，脚本在隔离库执行迁移、真实启动/杀死/重启 Web 进程并核对持久结果。浏览器测试 `frontend/tests/browser_recovery.py` 同样使用新的隔离测试库。浏览器测试使用可控业务时钟时，设置 `$env:APPLICATION_RECOVERY_AUTOSTART = "0"`，避免后台恢复干预测试夹具；正常启动时保留默认值 `1`。

故事 3.1 在立即使用拒绝的「查看等待选项」中提供本人明确确认登记，并在「我的等待」查看当前记录、查询或重试原等待请求。入队保存等待和回执，匹配/领取预留/通知已由3.2、3.3接入。服务端时钟异常时暂不登记，页面保留原编号，恢复后可原号重试。专项复跑使用新的 `POSTGRES_TEST_DB` 和 `STORY31_EVIDENCE_DIR`，执行 `python backend/manage.py test devices.test_waiting --noinput`；构建前端后执行 `python frontend/tests/browser_waiting.py`。浏览器测试同样设置 `APPLICATION_RECOVERY_AUTOSTART=0`。接口见 `docs/api-contract.md`，实测及联验待办见故事卡和 `integration-3-2-3-3.md`。

故事 3.2 的纯选择器按当前连续空档、原登记顺序和完整时长选择候选。3.3 将生产事件/补扫入口升级为真实原子发布：取得 GPU→相关账号→业务行完整锁集后重新取时复检，同时提交 `ClaimAllocation`、`ClaimHold`、`ClaimNotification` 和等待 `READY`。通知写入失败整笔回滚，原事件与原序保留；不同来源、响应丢失和进程重启查回同笔分配，不重置首次可见时间及截止。首次可见取最终发布时刻，完整预留为领取窗口加原使用时长；本人在「我的等待」自动看到 GPU、分配入口、原窗口及截止，3.3阶段的详情用于核对；3.4已提供真实领取并登记开始。

正常运行时保持 `python backend/manage.py scan_matching`，默认每秒补扫；单次运行 `python backend/manage.py scan_matching --once`。逐卡完整锁集非阻塞，遇忙整卡延期，不影响其他卡；通知/数据库失败保留原事件待重试。已发布来源永久重放原分配；通用新一轮忽略已失效预留，3.4共享结案服务处理领取到期、处理超时及已生效维护，3.5已接入真实取消页面及完整超时补扫。时钟早于登记等待、已确认释放/核实/恢复或发布事实时暂停该卡匹配及新立即使用，提前预约仍可提交。NFR005从实际最后障碍解除事实计到浏览器完整DOM，包含失败重试；未来预约取消不推迟原起点，5秒含等号，6秒或未生成不达标。

3.3专项使用独立的新 `POSTGRES_TEST_DB` 和 `STORY33_EVIDENCE_DIR`：`python backend/manage.py test devices.test_matching devices.test_claim_publication --noinput`；前端构建后运行 `python frontend/tests/browser_claim_publication.py`。原始业务表及浏览器服务端/单调时间线、截图见 `_bmad-output/implementation-artifacts/evidence/3-3/`。3.4领取及共享结案联验见下文；3.5真实取消页面已完成联验；4.3/4.4完整维护/核实写入现已联验并验收。

3.4本人从「我的等待」核对原分配并确认领取，实际确认时刻起算完整原时长。合法202显示「领取处理中」；结果未知时按原分配查回或重试，成功只登记一条用卡。原通知窗口和原领取回执保留，当前预计结束及释放在「我的用卡」操作。独立 `claim_processing_seconds` 默认30秒，领取和处理截止均不含等号；及时入站尚未保存也受有界保护。共享服务按首个确认结果处理取消、超时和实际生效维护，旧任务不改新分配。隔离新库设置 `STORY34_EVIDENCE_DIR`，运行 `python backend/manage.py test devices.test_claims devices.test_claim_migration --noinput`，构建前端后运行 `python frontend/tests/browser_claims.py`。服务竞争联验及原始表快照、Chromium截图、45轮锁等待证据见3.4故事卡；3.5真实取消页面已完成联验，完整维护入口继续留4.3。

3.2 专项复跑使用独立 `POSTGRES_TEST_DB`，可设置 `STORY32_EVIDENCE_DIR` 保存每例数据库业务快照：`python backend/manage.py test devices.test_matching --noinput -v 2`。构建前端后，另设新的隔离测试库、`STORY32_EVIDENCE_DIR` 及 `APPLICATION_RECOVERY_AUTOSTART=0`，执行 `python frontend/tests/browser_matching.py` 验证真实页面入队90/50→释放选50并发布唯一预留/通知→立即30因真实预留返回HOLD_OVERLAP，原释放事件沿原分配关联。共享配置仍为 `backend/config/course.toml` 的 `claim_window_minutes`（默认 10 分钟），包括 10→12→10 和恰好放下的边界用例。只在隔离测试库迁移及验证，不将测试命令指向现有业务库。

演示预约登记开始、逾期和到期未释放提醒时，用另一个 PowerShell 窗口切到 `backend`，沿用上面同一开发库的连接配置，并保持扫描进程运行。进程启动时会补扫之前未处理的预约和提醒；执行一次补扫可在命令末尾加 `--once`。提醒不会自动释放设备或更改确认结束时间。管理员核实提醒默认在无受阻预约且未释放满 15 分钟后触发，可通过 `backend/config/course.toml` 的 `unreleased_admin_reminder_minutes` 调整。

```powershell
& .\.venv\Scripts\python.exe manage.py scan_reservation_starts
```

在另一个 PowerShell 窗口从仓库根目录启动前端。

```powershell
cd frontend
npm ci
npm run dev
```

打开 `http://127.0.0.1:5173/`。分别登录三个账号并刷新页面以核对组员、GPU 管理员和兼任角色，每次退出后切换账号。用未创建的用户名 `story11-missing` 验证登录被拒绝。接口和会话流程见 [API 契约](../docs/api-contract.md)。

## 复跑故事 1.1

后端复跑使用隔离的 PostgreSQL 测试实例或专用测试账号。新开的 PowerShell 窗口需要重新设置 `DJANGO_SECRET_KEY` 和 `POSTGRES_*`。下例为本次测试生成临时密钥。若在新窗口重启同一个开发服务，使用原开发密钥，避免已有会话随密钥变更而失效。测试账号需要创建和删除测试数据库的权限。`POSTGRES_TEST_DB` 指定一个由测试独占的库名，省略时 Django 使用 `test_` 加连接配置中的库名。

```powershell
cd backend
$gpuPython = ".\.venv\Scripts\python.exe"
$env:DJANGO_SECRET_KEY = & $gpuPython -c "from secrets import token_urlsafe; print(token_urlsafe(48))"
$env:POSTGRES_TEST_DB = "test_gpu_story11"
& $gpuPython manage.py test accounts -v 2
```

Django 在测试库内生成账号与哈希密码，核对 AC-1.1-01 至 AC-1.1-04、CSRF 校验和轮换、会话注销及数据库会话过期。测试结束时 Django 删除本次测试库。

从仓库根目录复跑前端安装和构建。

```powershell
cd frontend
npm ci
npm run build
```

如需自动复跑浏览器登录，保持前后端和隔离的开发库运行。在该库中预配启动步骤里的三个测试账号。在后端虚拟环境安装锁定的测试依赖和配套 Chromium，再运行浏览器脚本，按提示输入三个测试账号的密码。脚本会验证三类角色、会话失效提示、迟到的查询或退出响应、退出响应丢失，以及退出未送达时切回页面仍能看到重试提示。

```powershell
cd backend
$gpuPython = ".\.venv\Scripts\python.exe"
& $gpuPython -m pip install --require-hashes -r requirements.lock -r requirements-test.lock
& $gpuPython -m playwright install chromium
& $gpuPython ..\frontend\tests\browser_login.py
```

## 复跑故事 1.2

沿用故事 1.1 的隔离 PostgreSQL、环境变量和启动方式。从后端目录执行迁移，重启 Django 后用 `story11-admin` 登录。管理员可从已有服务器中选择或输入新名称，填写 GPU 标识。型号和总显存可先留空。

登记一张只有型号的卡，再以相同服务器和 GPU 标识提交不同资料，应看到「该服务器下的 GPU 已登记」并能打开原记录。补填时同时提交 24 GB 和另一个型号，应只保存显存并显示「型号没改，保留原值」。

```powershell
cd backend
$gpuPython = ".\.venv\Scripts\python.exe"
& $gpuPython manage.py migrate
& $gpuPython manage.py test accounts devices -v 2
```

浏览器复跑使用正在运行的隔离开发库及前后端，需预配 `story11-admin`、`story11-member` 和 `story11-dual`。安装故事 1.1 所列的 Playwright 依赖及 Chromium 后，从后端目录运行 `& $gpuPython ..\frontend\tests\browser_devices.py`。脚本会添加带唯一标识的测试设备，并验证组员权限、切换账号、身份查询失败后恢复、设备响应中断或不完整时的确认流程，以及键盘焦点。组员按显存查询的验收放在故事 1.3。

## 3.5 取消等待与超时复跑

本人在「我的等待」选择取消并再次确认；领取先确认则保留用卡，并通过「我的用卡」登记释放。原取消号与快照独立保存，丢响应后可查询原结果或同号同参数重试。旧分配的操作不会取消新资格。领取超时结束等待并释放名额；及时领取的处理超时保留原顺序及名额，可能随后再次分配。上述 3.3、3.4 记录中的真实取消待办已由 3.5 接上；完整维护、故障及核实写入口仍留史诗 4。

配置独立 PostgreSQL 和唯一 `POSTGRES_TEST_DB`，使用锁定的 Python 测试环境。设置 `STORY35_EVIDENCE_DIR` 为本次新证据目录，运行 `python backend/manage.py test devices.test_wait_cancellations --noinput -v 2`；正式构建前端后运行 `python frontend/tests/browser_wait_cancellations.py`。完整后端运行 `python backend/manage.py test accounts devices --noinput`。浏览器脚本自行创建隔离账号和测试库，不指向开发或业务库；证据目录须可写。

保持 `python backend/manage.py scan_matching` 运行，默认每秒扫描；`--once` 用于单次诊断。取消事实提交后即使即时匹配未执行，后续扫描仍沿原事件补做。单卡忙或结案失败延期，其余卡继续。测试、独立审查及同版源包见 [3.5 故事卡](../_bmad-output/implementation-artifacts/spec-3-5-cancel-wait-and-timeouts.md)，已验收 3.4 的 45 轮及性能证据保持原样。

## 4.1 计划维护影响预览复跑

管理员及兼任账号在「计划维护影响预览」选择 GPU，填写北京时间起止和原因，再点击「预览维护影响」。页面列出全部确认预约、当前用卡确认交集、有效领取预留、本卡原等待顺序及交接阻碍。可添加多条拟调整预约，核对服务器读取的原成员、设备、时段及版本和拟改草案。修改任意输入会撤下旧结果；失败保留可编辑草稿，换号清空。预览不保存、不生效，不阻止原预约、登记开始或领取。维护保存、逐人确认和生效由 4.2 实现。

使用锁定的 Python/Node 环境及隔离 PostgreSQL；每套测试指定全新且不同于 `POSTGRES_DB` 的 `POSTGRES_TEST_DB`。后端运行 `python backend/manage.py test devices.test_maintenance_preview --noinput`。在 `frontend` 执行 `npm run build`，返回项目根目录运行 `python frontend/tests/browser_maintenance_preview.py`。可设置 `STORY41_EVIDENCE_DIR` 保存专项 JSON；浏览器同时保存截图。完整回归仍运行 `python backend/manage.py test accounts devices --noinput` 及既有 Chromium 脚本。

预览使用顶层 PostgreSQL `REPEATABLE READ READ ONLY` 事务；在外层事务内调用明确返回503，部署保持 `ATOMIC_REQUESTS=False`。没有新增迁移、扫描、匹配或通知入口。接口字段、错误及半开时段规则见 [API 契约](../docs/api-contract.md#41-只读计划维护影响预览)。

## 最终交付入口（2026/11/21）

- [交付检查与缺口](../docs/final-delivery-audit.md)：按课程PPT29、31–39页核对，功能完成与课程提交齐全分开记录。
- [30FR/5NFR证据表](../docs/requirements-evidence.md)：逐条实际测试ID、日志、故事和ADR；NFR004真人部分未通过验收。
- [24故事与4史诗关闭记录](../_bmad-output/implementation-artifacts/all-stories-closeout.json)、[冲刺状态](../_bmad-output/implementation-artifacts/sprint-status.yaml)、[实际日期](../_bmad-output/planning-artifacts/iteration-plan.md)。计划日期仍待团队确认。
- [产品简报](../_bmad-output/planning-artifacts/product-brief.md)、[PRD](../_bmad-output/planning-artifacts/PRD.md)、[架构/5条ADR](../_bmad-output/planning-artifacts/architecture.md)、[史诗故事](../_bmad-output/planning-artifacts/epics.md)、[十条工程约定](../_bmad-output/planning-artifacts/project-context.md)、[接口契约](../docs/api-contract.md)。
- 根目录[决策日志](../decision-log.md)含原33条及验证追踪；[复盘初稿](../retrospective.md)明确未测指标；[实验采集清单](../docs/course-experiments.md)、[录屏提纲](../demo/README.md)。
- 当前功能版本以[4.5最终验证](../_bmad-output/implementation-artifacts/evidence/4-5/final-verification.json)中的源码/构建ZIP SHA识别，源码231文件、构建3文件。旧证据只读保留。当前Git main无HEAD/无提交/无远程，不能用SHA包冒充Git过程历史。

最终同版546个不同后端测试、299项Chromium和11项跨故事联验通过；首轮失败和复跑见故事卡，不省略首轮压测1次无响应及迁移断言修正。测试不是评审机断网或真人演练的替代。4.5两项P3仍在[待办](../_bmad-output/implementation-artifacts/deferred-work.md)。

## AI使用声明与团队分工

本项目使用Codex桌面宿主与BMAD Method 6.12.1，辅助规划、架构、拆分、实施、独立审查、测试及文档；用户逐故事决定规则和验收。当前聊天可确认GPT-6系列身份，精确部署版本及各历史阶段模型尚待从会话导出核对，不用当前身份反推历史。关键决策/审查/验收会话导出或截图尚需归档。小组成员姓名、学号、3–4人分工和Git贡献尚未提供，见[信息缺口](../docs/team-and-ai.md)。不将AI代理分工当成人类小组贡献。

## 当前模块与复跑

全部预约/立即使用/改期换卡/取消/开始/预计结束/释放/续用/提醒/原号恢复、入队/匹配/通知/领取/超时取消、维护预览/协调/故障恢复/释放核实/管理员改排改序已实现。以下早期章节说明对应命令，当前支持范围以本段和接口契约为准。

在上面的已配置隔离PostgreSQL环境中，后端从根目录执行`python backend/manage.py test accounts devices --noinput`。必须指定本次独占的`POSTGRES_TEST_DB`及允许建删测试库的测试账号；完整测试包含真实时间边界，推荐顺序运行，避免并发浏览器/压测污染时限。浏览器先正式构建、安装requirements-test.lock和Chromium，然后按各脚本入口执行；每套独立库，原始结果输出至对应STORY*_EVIDENCE_DIR。最新完整驱动、环境及逐请求证据也保存在4.5证据目录；驱动需要按文档替换本机依赖路径和新的隔离实例，不能直接重用已停止的16457实例。

正常服务保留`APPLICATION_RECOVERY_AUTOSTART=1`；可控时钟的自动化测试设0。持续`scan_reservation_starts`、`scan_matching`按上文启动，Web恢复循环还补扫维护、故障、核实与协调超时。维护手动一次补扫命令是`python backend/manage.py scan_maintenance`（无--once参数），不得误以为这是常驻扫描命令。

### 已有数据装载入口及限制

`backend/devices/seed_risk_load.py`会拒绝非`gpu_story14_`前缀或非空库。准备一个**新的空白隔离库**，将现有POSTGRES_*连接指向它并迁移，再从backend执行：

```powershell
python -m devices.seed_risk_load --database $env:POSTGRES_DB --output ..\fixture.json
```

交互输入临时测试密码。生成30账号、4服务器、16GPU、600预约、400用卡、20等待及风险案例；使用生成的fixture.json中账号/查询条件。该工具已在自动化环境验证，但夹具含相对当前时钟的有效窗口，不是完整可反复重置的课程演示种子；没有实现一键重置开发库，不清空现有数据。稳定课程演示数据/重置和评审机冷启动流程仍列缺口G4。设备可由管理员在页面登记，三类账号按启动章节预配。

## 4.3–4.5及联验结果

[4.3故事](../_bmad-output/implementation-artifacts/spec-4-3-fault-maintenance-recovery.md)、[4.4故事](../_bmad-output/implementation-artifacts/spec-4-4-release-verification.md)、[4.5故事](../_bmad-output/implementation-artifacts/spec-4-5-arrangement-coordination.md)均done。维护/核实真实写入不再是未来范围；[联验清单](../_bmad-output/implementation-artifacts/integration-3-2-3-3.md)及[核实接续](../_bmad-output/implementation-artifacts/integration-4-4.md)已同步完成项，仅真人接手保留未做。目标评审机的正式同源静态/API部署、离线依赖准备和断网清缓存实测未有完成证据；下面Vite代理启动用于本地开发，不宣称已完成离线正式发布。

## 4.2 维护协调复跑

管理员在「计划维护协调」保存挂起方案，选择真实原预约编号和拟改前后；本人从「本人的维护调整确认」核对当前版全部本人调整，同意、不同意或撤回。管理员查看当前版逐人进度后再执行「最新复检并整批生效」。改版必须重新确认，挂起不占用时段；有新冲突只反馈实际交集，不改任何原安排。管理改排沿普通申请7天/1–480分钟及原最低显存；维护自身不套申请上限。涉及管理员本人调整且有其他管理员时须转交，单管理员也不能越过成员确认。

后端迁移新增0022，仅在配置正确的开发/演示库按既有migrate步骤升级；隔离验收另指定全新POSTGRES_TEST_DB。专项执行 `python backend/manage.py test devices.test_maintenance devices.test_maintenance_migration --noinput`；构建后分别执行 `python frontend/tests/browser_maintenance.py` 和 `python frontend/tests/browser_maintenance_codereview.py`。设置STORY42_EVIDENCE_DIR保存专项回执、表快照与浏览器截图。

正常Web服务的application recovery循环已同时补扫挂起到点及激活超时；单次补扫执行 `python backend/manage.py scan_maintenance`。挂起到点只记录“重新确认可执行时段”，不启动维护。维护实际生效后的查询/预约/队列/领取沿已有ACTIVE DeviceIssue判据；完整故障及恢复入口现已由4.3实现并验收。写入响应丢失先保留原编号核对，页面不把未知结果当失败后重建。接口及版本/顺位/角色约定见docs/api-contract.md，16AC与复跑证据见4.2故事卡。


## 交付ZIP与配置示例

解压后进入顶层`gpu-reservation-course-delivery`目录，先看[缺项清单](../DELIVERY-MISSING.md)。包内包含源码、测试、BMAD文档和原证据；排除了`.git`、依赖目录、缓存、本地数据库及个人环境配置。原始证据中的测试账号名、业务夹具、已过期的测试会话标识和源码中的合成测试密码用于复现，不是可登录的真实组员密码；真实密码和本机密钥不应随包传播。

[.env.example](../.env.example)只列字段，Django不会自动加载它；也可在完成虚拟环境及依赖安装后，从根目录执行`. .\config.example.ps1`，按提示输入本机数据库信息，脚本不创建数据库、不保存密码。密码不得填回示例提交。新终端要重新配置环境；服务重启时保持同一运行密钥，避免会话意外失效。课程业务参数在`backend/config/course.toml`，配置往返用隔离副本验证，不改已确认记录的原截止。

`PACKAGE-MANIFEST.json`与`PACKAGE-VERIFICATION.json`是ZIP内的交付文件清单和检查说明，桌面另有同名ZIP的`.verify.json`最终解压验证回执。`docs/final-delivery-audit.md`和`DELIVERY-MISSING.md`标明缺失材料；这些不是已完成的提交声明。GitHub上传应从解压目录开始核对，不上传密码、测试数据库或本机依赖；按真实作者和当前时间提交，不能补造过去的多人贡献。当前没有远程仓库或Git历史。


导出证据说明：打包检查发现旧`evidence/2-8/implementation.json`中包含测试用Django密钥，工作区原证据未改；可分享ZIP的对应副本将该字段替换为脱敏标记。包内`PACKAGE-REDACTIONS.json`给出原SHA与导出SHA，原证据清单仍保留以便追溯；校验导出副本时按脱敏记录识别这一项有意差异，不能宣称它仍等于原哈希。其他业务数据和测试结论不变。原始实验/演示材料没有补造，现有提纲、占位说明和原课程PPT一并提供。
