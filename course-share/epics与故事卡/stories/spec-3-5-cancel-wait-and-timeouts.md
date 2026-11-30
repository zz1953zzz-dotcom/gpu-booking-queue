---
title: '3.5 取消等待与超时处理'
type: feature
created: '2026-11-19'
status: done
route: dispatch
baseline_commit: NO_HEAD
review_loop_iteration: 0
implementation_review_finished_at: "2026/11/19 19:34:45"
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-3-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/verification-3-5.md'
---

<frozen-after-approval reason="用户已授权条件齐直接实施、审查并修复">

## Intent

本人从四种占名额状态真实取消等待，明确区分两类超时；原操作和原分配结案唯一，迟到结果不影响后续。

## Boundaries & Constraints

会话、CSRF、当前member/兼任、本人归属。GPU→账号→本卡业务行锁内复检，首终态胜出；成功原子释放名额/有效hold，提交后按原序匹配。原加入回执、分配终态及通知不改。旧页不跨轮取消；未知保原编号按账号查回/重试。领取超时结束等待，新入队新顺序；处理超时原序回队保名额。及时未落库入站仍有界保护；维护结案优先，扫描非阻塞且隔离单卡失败。完整维护入口留史诗4。

## I/O & Edge-Case Matrix

| 给定 | 当 | 则 |
| --- | --- | --- |
| 四态本人等待 | 确认取消先成功 | CANCELLED、名额0、原hold0 |
| 原分配领取先确认 | 原取消到达 | 原use1，提示结束使用 |
| 15:10无有效领取 | 恰好截止补扫 | 领取超时、名额0、hold0 |
| 15:09:58有效收到 | 15:10:28未确认 | 处理超时、原序WAITING占1、hold0 |
| 后续新分配 | 旧取消/超时/复检迟到 | 原结果，新分配不变 |
| 原取消失响 | 重载查回/同号重试 | 同一结果，无重复释放/匹配 |

</frozen-after-approval>

## Code Map

- `backend/devices/claims.py`：复用_lock/_advance/_settle/close_allocation；补扫描异常隔离，不破坏入站及写后保护。
- `backend/devices/waiting.py`、`models.py`：补无有效分配取消及持久回执，原WaitRequest只读。
- `frontend/src/WaitPanel.vue`、`api.js`：沿身份代次、独立取消缓存及settled刷新，不混用领取缓存。

## Tasks & Acceptance

- [x] `backend/devices/models.py`及迁移：原取消请求/结果及唯一取消事实。
- [x] `backend/devices/wait_cancellations.py`、`claims.py`、`matching.py`：四态取消及两类超时/重启补扫。
- [x] `backend/devices/views.py`、`backend/config/urls.py`：本人提交/原查询，严格快照与幂等。
- [x] `frontend/src/WaitPanel.vue`、`api.js`：真实确认、未知恢复、两类超时反馈。
- [x] `docs/api-contract.md`：同步端点、字段、错误和结果。
- [x] `backend/devices/test_wait_cancellations.py`、`frontend/tests/browser_wait_cancellations.py`：22AC、真实HTTP45轮及全回归。

## Implementation Notes

根会话自审及准备：旧test_claim_migration硬编码升/恢复0020，新增0021后会遗留旧schema，已改捕获devices当前leaf再从0019升级/恢复，保留所有历史字段、未知时刻、GET/POST及零use原断言；独立PG专项1/1通过（2.599秒），最终整体再记录实际目标。已提醒实现者核对限定GPU锁of=self、AFFECTED完整账号/业务锁、第四类MatchHandoff来源的generic过滤、无有效预留取消不重置真实可交接时刻；均属原约束内实现自审。

## Spec Change Log

## Review Triage Log

### Build 独立审查（2026/11/19）

逐条先裁定，未合并遗漏；B 为 blind、E 为 edge、V 为 verification。

| ID | verdict | 证据与处置 |
| --- | --- | --- |
| B01 | medium | matching.scan_matching 的设备发现缺 WaitCancellation；无其他来源且回调未创建 handoff 时不能恢复。patch：发现持久取消事实并测回调退出。 |
| B02 | high | _advance 用旧时刻查询后，_settle 用新 now 写 CANCELLED，查询跨处理截止可错误释放名额。patch：实际取消裁决前核对原持久截止及已取事实，跨界按超时。 |
| B03 | medium | cancelStates 赋值表达式返回原对象，局部 state 后续写绕过 Vue 代理，错误及按钮恢复依赖下次轮询。patch：通过代理再读取并测暂停轮询时反馈。 |
| B04 | medium | 已处理超时后取消 WAITING，旧 allocation.outcome 保留，页面仍声称当前保名额。patch：明确历史事实及当前状态，不改原分配。 |
| B05 | medium | 既有 matching 对完成事件和历史行逐秒重读，新领取预扫描也需完整锁集；历史增长成本真实但沿既有调度设计，600次查卡本轮通过。defer：单独基于大历史规模测扫描预算，不能本轮贸然减少锁集。 |
| B06 | low | 损坏缓存保留原内容并提示核对，但不能从损坏内容直接恢复；要求另加 key-only 查询面属罕见损坏恢复扩展，正常未知查回已有覆盖。reject：复杂度超过直接纠正，保留原内容规则已满足。 |
| B07 | medium | 新取消来源缺回调前退出/通知失败专项，现有重启测试仅释放/预约取消。patch：新增取消来源失败与新连接扫描恢复断言。 |
| B08 | medium | 现有真实 busy 回归已覆盖账号/业务锁，但新 AFFECTED 账号集合缺直接锁争用断言。patch：补真实连接锁阻挡并核对整卡延期/另一卡继续。 |
| B09 | medium | 同号同目标并发已测，跨 GPU 同账号同号目标绑定未直接测。patch：补真实并发仅一回执、一实际取消和另一笔改参拒绝。 |
| B10 | medium | 新取消页面已有旧 POST 迟到，缺原结果 GET 迟到和 CSRF 拒绝的独立回归。patch：补身份代次/隐藏/缓存保留浏览器断言。 |
| E01 | high | 同 B02，独立 edge 核对实际裁决时钟跨 processing_deadline 的差异。patch：与 B02 共根。 |
| V01 | medium | 同 B01/B07，verification 找到唯一取消来源重启恢复遗漏；归 Other findings，根会话已读 discovery/_rematch 及测试确认。patch：与 B01 共根。 |

归组：B01/B07/V01；B02/E01；B03；B04；B08；B09；B10。B05 延后，B06 拒绝。无意图或产品规则待决。追加根会话发现：原 maintenance 用例实际只建 FAULT，需保留故障并显式测 MAINTENANCE；真实进程探针已覆盖 MAINTENANCE。历史身份重核浏览器失败也需定点辨明并保留原强断言。

## Design Notes

### Code Review 逐条裁定（2026/11/19）

四层均完成：blind 10条、edge 返回合法空JSON数组、verification 1条、acceptance 无违规；未失败或跳层。以下先逐条裁定再归组。

| ID | verdict | 证据与处置 |
| --- | --- | --- |
| C01 | medium | 取消结案只调用 refreshList；listInFlight 时直接返回，旧 read/listRun 仍有效，晚到旧快照可显示已取消等待为占名额。patch：结案使旧读取失效，完成后保证新读，测旧快照迟到。 |
| C02 | medium | 合法400/404/409编号复用拒绝被包装为泛化未知，不能看到明确拒绝原因。patch：显示可识别拒绝原因但保留原号，不把拒绝伪装为业务成功或删除原证据。 |
| C03 | false | “取消时间早于visible_at必为损坏”不成立：已确认3.3回拨政策只暂停新分配/立即，取消未被禁止；真实后端可在回拨时取消并释放名额，强加时间下界会拒绝合法原回执。原身份/目标/结果一致性继续校验，不引入未定取消禁令。 |
| C04 | low | 再次明确取消可创建新UUID，但唯一取消事实、GPU/账号锁及原分配终态保证不重复释放或跨轮；正常恢复已有原查询/同号重试。自动复用“同wait”还可能错误沿旧allocation，复杂保护收益小。reject，不改新旧分配隔离。 |
| C05 | medium | 确认区出现后仍停留原触发按钮，关闭后无显式焦点回落，键盘操作绕行。patch：打开聚焦确认，保留/完成回到稳定可用控件并加键盘回归。 |
| C06 | low | carried B06：损坏缓存保留及提示符合既有恢复规则，key-only恢复需新增解析和交互，罕见情形不值得扩展。reject，同证据同位置不重复修补。 |
| C07 | low | 原结果区仅显示message，持久decided_at已存在。patch：直接展示原裁决时间，历史null显示待确认，便于查回核对；不更改原时刻。 |
| C08 | low | 终态提示保留到组件卸载是真实会话内累积，但原缓存已清理，不占名额或重发请求；当前等待历史也保留。专设dismiss/上限增加分支，偶发长期不卸载成本低。reject。 |
| C09 | medium | carried B05：历史事件逐秒重读已有调度设计，单卡锁集完整性不能贸然优化。defer，沿已登记大历史扫描成本待办，不重复改同项。 |
| C10 | medium | 新clock分支处理SQL期间维护/故障起止，仅处理截止有跨界专项；代码正确也需防回归。patch：起点/终点参数化，核对终态/名额/hold/取消事实。 |
| V02 | medium | verification 独立确认 C10 的回归缺口，按已验证gap采信并归同组补测试。 |

归组：C01、C02、C05、C07、C10/V02各一项patch；C09沿既有defer，C03/C04/C06/C08拒绝。无需产品决策，用户已授权自动修补。

### Review Findings

最终修补复核：edge与verification均未发现新问题。加入最后的WAITING执行优先级后，edge追加F01：“高ID结案失败会排在低ID匹配成功前，破坏保留的GPU顺序”。verdict `false`：已对照优先级修改前后源码，两版均先返回按GPU排序的领取结案诊断，再返回按GPU排序的匹配结果；新分桶恢复的正是匹配阶段原ID顺序，未改变阶段先后。PRD/接口没有要求把两个阶段合成全局ID序列，查卡列表的排序亦不受影响。无需改变已保留的诊断顺序。最终四层审查及修补复核无未解决的验收阻断项。

根会话追加 R03（high、patch）：原3.4默认1秒真实扫描的45轮在新实现下复现失败，未改原测试。外置诊断显示第38卡附近整轮4.793/4.760秒，加1秒休眠超过5秒后继窗口；处理仍在推进且无异常，发布恰在断言后提交。新领取预扫描重复完整锁定未到截止、无实际issue的活跃卡是本轮可避免成本。按“有实际到期/生效问题或AFFECTED需恢复才取完整锁集”的内部查询过滤修复；选中后完整锁序和锁后当前时刻复检不变，及时未落库入站仍保护。保留原5秒与默认间隔，未放宽验收。B05/C09中本轮新预扫描放大部分据此转为修复；大量已完成匹配事件的既有成本仍独立留待优化。

- [x] [Review][Patch] R03：非到期且无当前issue的活跃卡免重复领取预扫描，原45轮及截止保护回归。

- [x] [Review][Patch] 取消结案撤销旧列表读取并保证刷新（C01）。
- [x] [Review][Patch] 明确接口拒绝提示且保留原请求（C02）。
- [x] [Review][Patch] 取消确认的键盘焦点（C05）。
- [x] [Review][Patch] 原取消裁决时间展示（C07）。
- [x] [Review][Patch] SQL期间维护/故障起止的取消回归（C10/V02）。
- [x] [Review][Defer] 大历史调度成本（C09）— 与Build B05同源，见deferred-work.md。

Rejected：C03 false（回拨下取消合法，不能新增时间禁令）；C04 low（业务幂等已保证，跨allocation自动复用反有风险）；C06 low（损坏内容保留，扩展恢复入口复杂）；C08 low（会话内反馈积累不产生业务写入，复杂度不相称）。

技术选择见附录。新隔离库迁移；NO_HEAD沿已验收3.4源包，不暂存其他故事。无产品待决。3.5完成先review待用户验收，不提前关闭史诗3或启动史诗4。

## Verification

完整accounts/devices、Chromium旧流程及新取消；真实HTTP独立连接/同步起跑/Lock等待三分支各15轮，核对原回执/用卡/hold/名额/顺序/后继。CLI扫描漏启/重启及维护旧任务，Django/迁移/构建检查，同版源包和证据归档。

实际开工2026/11/19 17:56:49（北京时间）。规格粗估1052 tokens；用户已授权条件齐直接实施及审查修补，无中间审批或待决。PG和工具约定见附录，根会话持有环境及最终整体验证。

## 最终实施、审查与实测记录

实际开工2026/11/19 17:56:49；实施、独立审查修补及最终验证完成 2026/11/19 19:34:45（北京时间）。故事 in-review、冲刺 review，迭代完成栏待用户验收；用户关闭时按本记录回填。史诗3仍进行中，不提前关闭。

| 验证 | 实测结果与原始证据 |
| --- | --- |
| 完整后端 | 386/386，424.114秒；最终日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/root-confirmed-backend.log`）。含原入站/写锁截止竞态、迁移、越权和回执。 |
| Chromium | 最终构建 RPnVtbYM：147历史 + 25取消 + 6通知/身份，合计178/178。另有原时刻推进及身份拦截2项复查。旧WAITING/READY列表迟到、失响重载查询/同号重试、CSRF及换号隐藏、损坏回执/缓存、无资料取消和键盘焦点均过。 |
| 22 AC | 逐项映射（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/ac-mapping.md`），维护为实际MAINTENANCE，FAULT独立保留。四态名额0/hold0；领取到期CLOSED与处理超时原序WAITING占1区分；原通知、加入、确认及后续分配不改。 |
| 真实HTTP45轮 | 领取先、取消先、PROCESSING后取消先各15；独立cookie/CSRF、独立PG PID、同步起跑及真实Lock等待。重复用卡和不一致均0，原hold/名额0，后继原序一致。原始表与时序（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/root-confirmed-cancellations/test_cons02_real_http_forty_five_rounds_observe_independent_pg_lock_wait.json`）。 |
| 原3.4服务45轮回归 | 原测试源码、default1秒和5秒断言均未改，120.746秒通过；取消返回到后继可见最大4.730246秒。原失败及两次计时、修补后完整时序保留于review-fixes。 |
| 扫描及恢复 | 真实进程（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/root-approved-scanner/scanner-process-result.json`）锁住一卡仍处理其他卡，解锁下一轮补扫，两次新进程重启及迟到任务不改原结果、不新增use。取消回调未建handoff退出、通知失败/新连接补做、跨GPU同号绑定及完整AFFECTED锁集争用均过。 |
| 2.8完整联验 | 真实TCP链路（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/root-approved-extension-chain.json`）：续用60分钟保留初始结束；50/30主动入队；实际释放后41分钟空档跳过50，30取得唯一预留/通知并领取完整30分钟。原续用及重复释放回执不变，1/1（15.265秒）。 |
| NFR-005 | 3.309345秒≤5；真实default1秒循环、首次通知失败重试、释放前已在途旧快照与持续2秒GET，直到GPU/入口/截止完整DOM。时间线（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/root-approved-browser-publication`）。 |
| NFR-003 | 10账号×3轮×20次=600；P95 1742.4/1625.3/1464.9毫秒，每轮≤2000，失败/超时/抽样不一致0。逐请求数据（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/root-approved-nfr003/browser-load.json`）。 |
| 同版与环境 | Python3.14.10、Django5.2.19、PG17.12、Chromium159.0.8154.6、Vue3.5.45、Vite8.3.8、Node24.22.3/npm11.19.1；Windows11/18逻辑核，物理内存未采集。NFR003为本机WSGI验收环境，不替代课程目标机/真人60分钟接手。构建复跑成功且哈希一致，check与迁移检查通过。 |

四层独立Code Review完成；所有影响验收的问题已修复并复跑，无待拍板项。后续仅保留大历史已完成事件的扫描成本优化，不减少完整锁集；本轮新增预扫描放大与新候选排后问题已修复，5秒及default1秒从未放宽。3.5及2.8联验待办已勾选，史诗4实际维护/故障/核实入口及NFR004真人演练仍保留。

测试迭代的失败均留档：整卡busy重复诊断、旧迁移固定leaf、缺证据目录环境、旧身份轮询截获及Route重复处理夹具错误、历史卡扫描超过5秒。2.8外置探针第一次因LiveServer缺STATIC_URL而500，补静态路径后真实链路通过；未改产品接口。最终通过记录与失败原日志分开，不将失败计作通过。

Git无HEAD，未暂存/提交全部历史；基线为已验收3.4源包161文件及SHA256 28afc3af36c7271bceca29e6ac48edc0ef60237192bc01f43d0af528c22ed93f。最终源包（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/reviewed-source.zip`）、构建（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/reviewed-build.zip`）、验证清单（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/final-verification.json`）及校验和（工程内 `_bmad-output/implementation-artifacts/evidence/3-5/checksums.json`）同版保存。3.3原910项、3.4原1071项及验收记录校验不变。只关闭本轮16357隔离实例，PID/二进制/data路径/端口均验证；清理9个本轮遗留测试库，未触碰其他服务。

## 用户验收关闭

2026/11/19 19:42:37（北京时间）用户确认3.5通过，故事与冲刺done，实际完成按原记录2026/11/19 19:34:45回填。386后端、178 Chromium、真实HTTP45轮、通知3.309345秒及600次查询原始证据不改；历史扫描成本保留deferred-work.md。
