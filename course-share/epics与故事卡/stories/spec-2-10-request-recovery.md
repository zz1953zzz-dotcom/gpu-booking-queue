---
title: '故事 2.10 · 查询原请求与重试'
type: feature
created: '2026-11-18'
status: done
route: dispatch
baseline_commit: NO_VCS
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/planning-artifacts/project-context.md', '{project-root}/docs/api-contract.md']
---

## 开工检查

readiness（工程内 `_bmad-output/implementation-artifacts/readiness-2-10.md`） 为 PASS，2.1–2.9 done。用户授权条件齐备直接实施并独立审查，沿用当前无 HEAD 工作区，不暂存整个仓库。实际开工 2026/11/18 16:10:56（北京时间）；只读源码基线为临时测试目录的 closed29。

<frozen-after-approval>
## Intent

完成 FR-029、ADR-002/004/005 和 AC-2.10-01 至 10：组员/兼任账号按原编号查询或重试提前预约及立即使用，丢响应、刷新和重启后仍只有原业务结果。仅管理员不能提交；会话、CSRF、当前账号绑定及本人归属沿用已有规则。已有修改、取消、登记开始、释放和续用的确认规则保持；特别复核释放不重复生成匹配待办。

## Boundaries & Constraints

首次发送前保存 UUID 与本人原参数。同编号同参返回当前状态或持久原结果，不重新受理或分配顺位；异参 409 REQUEST_ID_ALREADY_USED，不返回原内容。终态先按原编号查找，再考虑新申请的时间校验；立即使用始终保留原接收时间和时段。后续修改/取消/释放/续用后，恢复仍显示原业务编号和原确认快照，并重新读取当前列表；联系人实时按当前可见性处理，不重放已撤回联系方式。

GET /api/applications/{uuid}/ 只读本人 scheduled/now：200 含 request_id、sequence、start_mode、status、original_payload、received_at、start_at、end_at、recovery_started_at、recovery_deadline、result（处理中为 null）。不存在或非本人统一 404 APPLICATION_NOT_FOUND。POST 同路径 /retry/ 校验 CSRF/账号，必须有本人原记录，同参终态按原 HTTP 200/409 返回原回执，处理中 202 APPLICATION_PENDING（message「处理中」、原编号/顺位/原时段）。原 POST /api/applications/ 同编号同参也返回该结果，异参拒绝。缓存原请求尚未落库时，页面明确说明未知/未找到，允许用户以缓存原参数原编号重新发送，不自动另造编号。

后端恢复且能访问数据库时自动识别已保存的孤儿提前预约，并固定持久恢复时刻与 30 秒截止。活跃请求不能因扫描启动误判孤儿，查询/重试/再次重启不重置已建立截止。按原顺位复检；满 30 秒（含边界）未确认则持久结案为「处理超时」。最终事务在锁等待及实际写入等待后再次检查截止、请求状态及处理代次，迟到不能新增预约。立即使用孤儿按原时段恢复最新复检，过期或交接不满足按既有规则拒绝，不借恢复重算开始。共享受理表中的孤儿修改请求不能永久堵住后续申请，保持其原版本/原参数校验与既有失败语义，不新增修改恢复 UI。

页面按当前账号展示未确认原请求及查询/重试入口，网络/CSRF 准备失败保留编号与输入。处理中不重复发送新申请；只有合法终态回执可清本笔缓存。多页、多卡、多个未知请求独立保存。身份未核对时隐藏旧数据，换号清旧页内容、忽略迟到响应，不跨账号展示或发送缓存。

## I/O & Edge-Case Matrix

| 场景 | 给定/当 | 则 |
| --- | --- | --- |
| AC01/10 | 预约提交成功丢响应，原号查询和重试 | 同预约 ID、原顺位和原时段，业务数 1 |
| AC02 | 立即 15:05–15:35 已确认，15:10 原号重试 | 仍 15:05–15:35，单笔用卡 |
| AC03/04 | 复检暂停，并发查询/同号重试后放行 | 放行前处理中；放行后只一笔生效 |
| AC05 | A 查询/显式重试 B 的编号 | 拒绝，无 B 原内容、无新业务 |
| AC06 | 两笔原顺位不同的重叠预约已保存，杀进程重启 | 恢复窗口内只先到者确认 |
| AC07/08 | 恢复满 30 秒，随后放行旧复检/写入等待 | 原号查到处理超时；预约 0；再重启截止不变 |
| AC09 | 旧申请超时，恢复后新受理的后到申请已保存 | 后到继续最新复检，只有后到预约生效 |
| 回执/缓存 | 丢响应、刷新、双页、断网、换号、无记录重发 | 原参数和编号保留，身份隔离，每笔只结案一次 |
</frozen-after-approval>

## Code Map

- backend/devices/models.py、migrations/：扩展 ScheduledApplication 的活跃处理归属、持久恢复时刻/截止，不改原 JSON 快照及顺位。新增迁移仅在隔离库实测。
- backend/devices/reservations.py：record_intake、settle_once、settle_write_failure；复用原冲突/交接，受理需数据库协调，最终事务再查先序与活性。application.py、immediate.py 保留既有校验语义。
- 新 recovery.py/管理命令及 backend/config/asgi.py 等实际生命周期入口：数据库会话 advisory 锁判定处理者活性与代次，首个真实后端恢复 DB 的步骤建立恢复批次，周期扫描和独立超时处理。不能仅用 PID/进程内队列/定时假设判活；进程丢失归属后写入要被 fence。
- backend/devices/views.py、backend/config/urls.py：本人查询/显式重试；GET 无副作用，真实写入口复查当前资格。历史交接联系人沿 starts.public_reasons 的思路按当前资料脱敏。
- frontend/src/api.js、DeviceApplication.vue、DeviceSearch.vue、App.vue、新恢复面板：复用已有 gpu:scheduled/immediate-application 账号缓存、write 的 CSRF 和绑定；未确认申请跨页面恢复且显示原确认，不改现有用卡/预约真实状态。

## Tasks & Acceptance

- [x] 模型/迁移、数据库受理与最终顺位复查、生命周期恢复与超时 fence、API 完成矩阵；无自动新占用或释放。
- [x] 浏览器原请求查询/重试/原号重新发送，严格回执校验、当前身份保护及逐笔缓存清理。
- [x] 真实 PostgreSQL、Chromium 和独立 HTTP 子进程重启覆盖全部矩阵，保存原号、顺位、回执、库内记录和恢复时间线；复跑既有并发/截止/释放/续用。
- [x] bmad-build 验证与 bmad-code-review 独立审查修复完成，故事和冲刺先 review，实际完成待用户验收。

### Review Findings · 独立 Code Review（2026-11-18）

四路独立审查全部返回，无失败层。完整变更 24 个源文件、3062 行；逐条裁定后归并为 10 个修补项、0 个待决、0 个延期、3 个拒绝。用户已授权修复影响验收的问题，直接执行，不重复请求许可。修补前完整后端 237 项通过（313.593s），75 项既有 Chromium 全部通过（475.261s）；这些结果不替代下面新增场景。

- [x] [Review][Patch] 扫描派发异常后继续下一轮扫描（CR1、CR14）[backend/devices/recovery.py:285]。
- [x] [Review][Patch] 跨页结案事件在身份核对或同笔请求忙碌期间保留，身份确认后补核对（CR2、CR16）[frontend/src/ApplicationRecovery.vue:21]。
- [x] [Review][Patch] 查询/重试终态只有被当前身份和页面代次接纳后才清本笔缓存（CR3）[frontend/src/api.js:779]。
- [x] [Review][Patch] 立即使用恢复等待不能耗尽提前预约恢复的全部执行容量（CR4）[backend/devices/recovery.py:244]。
- [x] [Review][Patch] 恢复归属连接设置明确连接超时，失败释放容量并下轮重试（CR5）[backend/devices/recovery.py:52]。
- [x] [Review][Patch] 本地缓存读取失败或损坏明确提示，不能伪装成没有未确认申请（CR6）[frontend/src/api.js:750]。
- [x] [Review][Patch] 重试的确认、拒绝、处理中回执核对已查询的原顺位和原时段（CR7、CR15）[frontend/src/api.js:827]。
- [x] [Review][Patch] 真实独立扫描进程竞争同一孤儿的唯一结案证据（CR9）[backend/devices/test_recovery.py:838]。
- [x] [Review][Patch] 补旧迁移 owner=NULL 孤儿恢复测试（CR12）[backend/devices/test_recovery.py:539]。
- [x] [Review][Patch] 补浏览器处理超时终态查询和重试测试（CR13）[frontend/tests/browser_recovery.py:578]。

#### Rejected

- CR8 — low：全量处理中候选会随积压增长；当前课程规模及已有容量/前沿测试未出现可见损害。批次化会增加“首次恢复窗口”分批策略及跨批前沿复杂度，本轮保留观测，不新增调度策略。
- CR10 — false：README.md 第 53 行已说明自动恢复、独立 scan_applications 命令、真实进程与浏览器复跑方式；docs/api-contract.md 已记录两条新接口及恢复参数。审查的源代码差异过滤未包含文档，不代表缺失。
- CR11 — false：docs/api-contract.md 第 166 行明确按“单 Web 进程统一受理入口”的到达位置排序，project-context 的本机演示默认单应用进程。既有 intake_slot 固定该入口先后，数据库序号保存重启顺序；本故事没有承诺多个独立 Web 入口按未持久化 HTTP 墙钟排序。独立恢复扫描竞争仍需补 CR9。


10 个修补项均已完成并复跑；无剩余验收阻碍。定向独立复核 PASS，详见 审查记录（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/independent-review.json`）。

## Design Notes

无新产品决策；新增接口/迁移是本故事足迹，无部署或外部副作用。AC09 后到请求在恢复后才受理；同批旧请求若同时过期则都保持超时，不续窗口。明确的重试针对本人已有记录；无记录重发仍使用首次受理入口及原 UUID。工程上可用持久归属代次和独立 PostgreSQL 会话 advisory 锁，自动恢复与超时扫描不得被慢复检串行堵住，最终提交检查是最后防线。

## Verification

环境脚本在 TEMP/gpu-story210-8068b807bff540f7bf1cab4d70fa6013/env.ps1；每轮用独立 POSTGRES_TEST_DB。Python/PG/Chromium/Node 均已有锁定版本。源基线 closed29 与 capture_diff.py 可追溯变更。浏览器端口 431xx；真实重启保持同一 DJANGO_SECRET_KEY 和数据库以保留登录会话。

实施代理先跑专项、真实进程重启、Chromium、迁移一致性及构建，交回稳定树；主代理跑完整 accounts/devices 回归并协调独立审查，避免交回后遗失后台测试。证据复制到 evidence/2-10/，保留初态、响应、数据库快照、时间线、日志及源码摘要。不得以模拟函数重新导入代替真实进程重启。

## Implementation Notes

实施阶段补齐了持久处理归属、独立恢复时刻/超时回执和迟到写入检查。真实 Windows PostgreSQL INSERT 等待中杀应用进程，可能暂时保留数据库事务锁；独立超时回执供接口和顺位判断统一采用，记录可写后同步实体行。17 项最终专项涵盖累计 GPU/INSERT 等待及真实 HTTP 多笔并发，8 项 Chromium 涵盖逐表单 UUID、缓存隔离及恢复反馈；7 次真实后端启动验证跨重启原序、截止与实体行同步。

主代理全套 230 项通过（299.969s），初轮旧迁移夹具因未授予 member 被正确拒绝，已补合法角色并单独迁移验证。75 项旧 Chromium 初轮有 3 处失败：首次参数明确拒绝仍留恢复缓存、旧 CSRF 清缓存断言、存储提示文案。以下审查补正后复跑。

### Build 审查修补验证（2026-11-18）

无冻结范围或产品规则变更。恢复扫描先为全部已发现孤儿保存首次 fence，再按固定容量逐笔派发；在先重叠未结案的同卡请求不占 worker，独立空闲 GPU 可以继续。普通活跃请求不再套用恢复时限；只在确认租约丢失后，按当前数据库、数据库角色和随机归属事务标签清理该笔遗留 SQL。20 项专项通过，容量/派发异常/跨卡前沿 3 项再次通过；证据见 专项（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/review-backend-focused.log`） 与 前沿复测（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/review-frontier.log`）。

页面按确切编号保存已验证终态，原 POST 后到的失败不再覆盖；明确拒绝后的显式新申请换 UUID，原号重试仍返回旧拒绝。表单与恢复面板共用重叠、实时联系人、只读等待说明；跨页结案会重读当前取消/释放事实。立即拒绝须与外层原时段完整一致，首次且明确未受理的参数 400 只清本笔缓存，CSRF/未知/已受理重试继续保留。17 项恢复 Chromium 加 1 项无打开表单的跨页刷新通过，旧 3 个回归故障也逐项通过；见 恢复浏览器（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/review-browser-focused.log`）、无表单跨页（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/review-browser-noform.log`） 和 原故障复测（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/review-original-browser3.log`）。

7 次真实 Web 进程启动通过，包含真正 ASGI 的孤儿原序恢复、runserver 的截止/实际 INSERT 等待、再次杀进程后原截止不变与实体行同步；同库同角色的无关控制会话保持存活。见 进程日志（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/review-process.log`） 与 完整时间线（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/review-process/process-timeline.json`）。构建通过；完整后端与 75 项旧浏览器、后续独立审查由主代理执行。

修补映射：B1/E1 对应容量、派发异常与同卡前沿测试；B2 对应活跃请求等待越过缩短窗口及带无关会话控制的真实进程测试；B3 对应普通/恢复拒绝后的同参新 UUID 与旧号原拒绝；B4/E2 对应原响应仍等待时查询确认、随后原网络失败/原响应放行；B5/E3/B9/V1 对应预约取消、用卡释放及无打开表单的跨页 stale→current 断言；B6 对应共用重叠/撤回联系人/只读等待详情；B7/E4 对应立即拒绝原时段损坏回执；B10 对应真实 ASGI 孤儿原序恢复；R1–R3 对应三个旧浏览器故障的定点复测。原裁定表逐行保留。

### 独立审查最终验证（2026/11/18 17:54:45，北京时间）

四路审查的 10 个修补组全部处理，逐条裁定保留；后端边界复核及前端原时段/顺位探针独立复核 PASS，无未解决验收阻碍。NOW 与有截止的恢复使用各自有界容量，不增加立即使用处理期限。派发失败和连接失败可重试，首次恢复 fence 不重置。跨页结案集中按确切请求排队，身份待核对或请求忙碌时不丢失，合法终态经当前身份和页面代次接纳后才清本笔缓存。缓存损坏/不可读明确提示，原内容保留。旧版空 owner/0 代次恢复及双扫描竞争均已验。

| 最终验证 | 实测 | 原始证据 |
| --- | --- | --- |
| 完整 accounts/devices，含同卡 30 轮及截止/取消/释放/续用 | 243 项 PASS，319.425s | 后端（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/root-final-backend.log`） |
| 既有 Chromium 8 组 | 75 项 PASS，479.497s | 浏览器（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/root-final-browser75.log`） |
| 恢复 Chromium 全组 | 25 项 PASS，156.554s | 恢复（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/final-review-browser-full.log`） |
| 审查后端专项 | 7 项 PASS，16.810s（已包含在完整后端，不重复累计） | 专项（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/final-review-backend.log`） |
| 独立双扫描进程竞争 | 原编号/顺位/截止不变、代次仅升一次、单预约 | 初态/回执/库记录（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/root-final-concurrent/test_two_independent_scanner_processes_recover_one_orphan_once.json`） |
| 真后端重启 | 7 次启动 PASS，含 ASGI 接管、SQL 等待中终止、原截止/实体同步、无关会话存活 | 时间线（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/final-review-process/process-timeline.json`） |
| 严格回执探针 | 独立 18 例及实施方 9 个损坏例 PASS | 独立矩阵（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/independent-retry-probe.json`）、实施原始输出（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/final-review-validation.log`） |
| Django/迁移/构建 | 无问题、无未生成迁移、Vite 219ms PASS | 检查（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/root-final-django-check.log`）、迁移（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/root-final-migration-check.log`）、构建（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/final-review-build.log`） |

浏览器共 100 个不同场景通过，统计不将历次重复运行相加。69 个后端文件与 16 个前端/构建文件在最终回归前后 SHA256 一致。原始失败和测试脚本同步故障保留并按阶段标识，最终通过记录不覆盖它们。释放重放仍为同一释放结果和单匹配待办；查询只读、同号重试不新建预约或用卡。

实现和独立复核完成于 2026/11/18 17:54:45；故事保留 in-review、冲刺为 review，实际完成时间待用户验收后记录。当前无 HEAD，未暂存/提交其他故事；保存 reviewed-source.zip、reviewed-build.zip、逐文件摘要与 最终测试索引（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/final-verification.json`）。没有自动开始史诗 3。

## Spec Change Log

## Review Triage Log

### Build 三路审查

审查差异约 126KB，盲审下限 10。三路全部返回后逐条核对源码和调用链；修补不新增公共接口，交回原实施代理。重复项仍逐条保留裁定。

| 来源 | 发现 | 裁定与证据 |
| --- | --- | --- |
| B1 | 批量先占全部 lease、再无界建线程 | medium / patch。scan_recovery 在启动任何 worker 前为全部孤儿保留连接；达到连接上限会异常退出且本批没有派发。限制并发、逐步派发，所有待恢复请求仍从首次发现起保留同一窗口，异常释放未派发连接。 |
| B2 | 普通活跃提交也被加 30 秒事务期限 | medium / patch。settle_once 在无 recovery_deadline 时仍使用恢复参数，原合法请求等锁稍长就写入失败。恢复期限只用于恢复请求；孤儿旧 SQL 的清理由明确失去租约的本人事务标记定位，不能把新业务时限强加给普通提交。 |
| B3 | 明确拒绝后同参数重提仍复用已结案编号 | medium / patch。正常拒绝未清 attemptId，下一次提交只会重放不可变旧拒绝。显式新申请需新编号，原号重试仍返回原拒绝；保留输入。 |
| B4 | 原 POST 仍等待时恢复回执被丢弃 | medium / patch。reconcile 依赖 lastAttempt 非空，确认先从查询返回时被忽略，后来的超时又覆盖成未知。按编号保留已验证终态，并阻止迟到的原响应改写。 |
| B5 | 另一页结案后本页当前列表不刷新 | medium / patch。storage 分支只 reconcile，不触发预约/用卡列表刷新。明确终态同时刷新相应当前业务列表。 |
| B6 | 恢复拒绝丢失重叠时段、交接联系人及等待选项 | medium / patch。恢复面板仅展示 message；reconcile 未走正常拒绝反馈解析。复用已有原因/交集/当前公开联系人的展示，等待入口仍只读，不入队。 |
| B7 | 立即申请拒绝的 requested_period 不核对外层原时段 | medium / patch。queryOriginalApplication 核对长度，但未核对其与 record 起止一致；反例已由独立 Node 探针证实会误清缓存。补完整一致性校验及损坏回执测试。 |
| B8 | 截止索引及历史 fence 清理策略 | low / reject。当前超时查询先限定 PROCESSING 申请，并通过原请求主键关联 fence，已结案行不进入处理循环；课程规模未证实有可见性能损害。历史恢复标记保留用于追溯，清理会增加持久终态迁移/保留策略复杂度，本次不增加。保留容量观察。 |
| B9 | 当前列表测试仅断言虚构字符串不存在 | medium / patch。该断言不能证明恢复触发刷新；增加不 reload 的前后真实记录及当前状态断言，删无效断言。 |
| B10 | ASGI 只测已确认回执，不测孤儿自动恢复 | medium / patch。真实进程脚本的 ASGI 启动确实只有终态，至少一轮原序孤儿恢复改用真实 ASGI，并保留 runserver 的超时/补扫证明。 |
| E1 | 连接耗尽导致批次无人派发 | medium / patch。与 B1 同根因，保留独立裁定，同修。 |
| E2 | 查询终态先到、原 POST 后失败时反馈又变未知 | medium / patch。与 B4 同根因，同修并测试响应交错。 |
| E3 | 跨页结案未刷新当前列表 | medium / patch。与 B5 同根因，同修并测试两个模式。 |
| E4 | 严格回执校验遗漏立即拒绝原时段 | medium / patch。与 B7 同根因，独立探针已证实，不把错误回执当作终态。 |
| V1 | 恢复结果未验证实际当前列表刷新 | medium / patch。缺口已独立验证，删除 App 的两个 revision 增量仍能通过原用例；按 B9 补 stale→current 的可观察断言。 |
| 主代理 R1 | 参数明确 400 拒绝后仍留下不可恢复的首次条目 | medium / patch。旧边界回归证明 481 分钟的首次请求没有服务端受理却被永久当未知。仅明确未受理的首次参数错误清本笔暂存，表单输入保留；未知/认证/CSRF、原号参数绑定冲突继续保留，不能丢失已受理记录。 |
| 主代理 R2 | 旧 CSRF 拒绝测试要求清缓存 | low / patch（测试）。2.10 新契约明确保留编号，更新为保留原编号、无受理写入，并能用该原号核对/重发的断言，不放宽 CSRF。 |
| 主代理 R3 | 存储失败旧提示文案不同 | low / patch（测试）。当前提示更明确且仍无 POST，更新精确文本断言并保留无写入验证。 |

### 独立 Code Review 逐条裁定

| ID / 来源 | 发现 | 裁定与证据 |
| --- | --- | --- |
| CR1 / blind | Thread.start RuntimeError 终止唯一后台扫描 | medium / patch。recovery_loop 只捕获数据库异常，线程启动异常确能退出 while；_started 仍为真，后续不恢复。 |
| CR2 / blind | sessionPending 时丢 storage 结案事件 | medium / patch。两个监听器先 return，事件包含的已删除缓存无法再次枚举；相同身份核对后需补查，换号丢弃。 |
| CR3 / blind | API 先清缓存，页面代次核验后丢弃回执 | medium / patch。query/retry 在返回组件前 removeItem；请求中切换可见性会递增 epoch，合法回执被丢却已无缓存。 |
| CR4 / blind | 四个 NOW 等锁 worker 耗尽容量，独立预约只等到超时 | medium / patch。NOW 没有恢复处理期限，四个不同 GPU 的锁等待可长驻全部 slot；其他 GPU 的预约无法执行。隔离有截止与无截止恢复容量，不给 NOW 新增业务期限。 |
| CR5 / blind | OwnerLease 无连接期限，单扫描可挂在建连接 | medium / patch。独立 psycopg.connect 沿用未设置 connect_timeout 的参数；增加有界连接尝试并测试异常后容量归还。 |
| CR6 / blind | 缓存读取故障/损坏显示暂无未确认申请 | medium / patch。savedApplications 捕获全部异常返回 [] 或跳过条目；页面误报没有原请求，应提示不可核对并保留存储。 |
| CR7 / blind | 立即重试未核对已知原时段 | medium / patch。retry 仅按 data 校验，其立即参数无 start_at；已查询 record 未传入，异时段同长度回执被当终态清缓存。 |
| CR8 / blind | 全量扫描候选和 advisory 锁内存规模无界 | low / rejected。真实规模内未出现性能故障；非直接修正且会引入恢复批次策略，保留观察。 |
| CR9 / blind | 未测独立扫描进程同时接管 | medium / patch（验证）。独立 HTTP 后端测试关闭 autostart，现有进程脚本先后启动，尚不能证明两个扫描竞争只生成一个业务。 |
| CR10 / blind | README/接口文档缺更新 | false / rejected。README 53、docs/api-contract 原请求查询与重试章节已有实际启动/接口/配置说明。 |
| CR11 / blind | 多 Web 进程未按原始 HTTP 到达墙钟排队 | false / rejected。现有统一单 Web 进程入口按 intake_slot 排序，持久顺位在后续复检和重启保留；该发现假设了不属于当前运行约定的多个受理入口。 |
| CR12 / verification-gap | 旧版 owner=NULL/generation=0 孤儿无迁移恢复测试 | medium / patch（预验证）。测试搜索证明原孤儿均经 record_intake 写入新 owner；补 0013→最新版 PROCESSING 记录的真实迁移恢复断言。 |
| CR13 / verification-gap | 浏览器未测处理超时终态查询和重试 | medium / patch（预验证）。后端覆盖但前端 allowed-reason 分支无对应回归；补只清确切编号、打开表单结案反馈。 |
| CR14 / edge | 扫描线程启动异常使恢复停止 | medium / patch。与 CR1 同根因，独立报告保留；补循环真实第二轮执行断言。 |
| CR15 / acceptance | 查询后重试接受平移的立即确认时段 | medium / patch。独立 Node 探针 15:05–15:35 原记录被 15:10–15:40 回执替换并清缓存，违反原时段约束；同 CR7。 |
| CR16 / root | 忙碌中的查询丢跨页删除事件 | medium / patch。act 在 busy 时直接返回；storage 删除后条目消失，旧 PROCESSING 回执无法触发当前列表更新。与 CR2 同属跨页事件未排队，补无打开表单场景。 |

## 用户验收与关闭

2026/11/18 17:59:34（北京时间）用户在本聊天确认通过并授权关闭。故事及冲刺为 `done`；实际开工 **2026/11/18 16:10:56**，实际完成取最后实现/独立复核/回归完成记录 **2026/11/18 17:54:45**。此前 review 与待验收说明为过程记录，最终状态以本节为准。243 项后端、100 项 Chromium 和 7 次真实后端启动的原始证据与源码/产物归档保持不变，验收元数据另见 acceptance.json（工程内 `_bmad-output/implementation-artifacts/evidence/2-10/acceptance.json`）。
