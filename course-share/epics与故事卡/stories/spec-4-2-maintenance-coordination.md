---
title: '4.2 计划维护协调与生效'
type: feature
created: '2026-11-20'
status: done
route: dispatch
baseline_commit: NO_HEAD
review_loop_iteration: 0
implementation_started_at: '2026/11/20 22:29:11'
implementation_review_finished_at: '2026/11/21 00:55:33'
acceptance_status: accepted
actual_completed_at: '2026/11/21 00:55:33'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-4-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/verification-4-2.md'
---

<frozen-after-approval reason="用户三组规则已确认，授权继续实施审查">

## Intent

管理员保存并协调维护方案；每次内容改动保留新版，各成员确认当前版，最新复检通过才原子改排并生效维护。

## Boundaries & Constraints

挂起独立存储，不改原预约/用卡/预留/顺序，不参与查卡、申请或空档。版本保留真实原预约ID、所有者、原版本、前后内容及原因，旧确认不能授权新版。未回复待确认、不同意争议。最终GPU→账号→业务行统一锁序，锁内验证身份、当前版本、所需逐人确认、管理员回避及最新全部安排。合法整批改排排除本批原预约，仍检查拟改之间及其他真实占用；通过才同事务改预约并创建ACTIVE维护及生效结果。冲突含具体半开交集并继续挂起，失败保住全部原安排。到拟开始仍未解决不得启动，提示重新确认可执行时段；补扫幂等，旧版检查不覆盖新版。不代办释放或清除预留；4.3故障/恢复、4.5普通改排及调整等待顺序仍留后续。


已确认：整批激活在各相关GPU共用统一入口受理顺位，等在先重叠申请结案后复检，不能抢锁优先。管理改排沿用7天（本次生效请求收到起算）、1–480分钟及原最低显存；显存缺失先补填且纳入版本；维护自身不限申请窗口/时长。仅实际改期/换卡所有者去重逐人确认，use/hold须真实解除，纯等待保序暂停不需确认。生效前本人可同版修改/撤回意见，保留历史、以版本和意见序号防旧页覆盖；同生效串行，生效后拒改。

## I/O & Edge-Case Matrix

| 给定/操作 | 预期 |
| --- | --- |
| 预约、用卡、有效预留各自与16–18相交后保存 | 三例均挂起，原记录完整 |
| 挂起维护下新预约/队列匹配 | 只用已生效安排，正常申请及15:30–18:30空档不受拟维护影响 |
| 两人缺任一确认、不同意、旧版回复或改版 | 当前版待确认/争议，原安排不变；旧版不能授权 |
| 原17–19拟18–20，确认齐且复检通过 | 原ID改排和16–18维护一起生效 |
| 协调中新增19–20预约 | 反馈19–20交集；双方原记录不改 |
| 用卡已实际释放/预留已解除，其他条件齐 | 最新复检后可生效，不伪造释放 |
| 到16点仍未解决、迟到生效/旧扫描 | 保持挂起且0维护启动，重新协调未来时段 |

</frozen-after-approval>

## Code Map

- `backend/devices/maintenance_preview.py`仅复用validate/period；compute为顶层只读，不能嵌入激活事务。
- `reservations.py`的lock_devices/reservation_minimum/confirm_change与availability共享判据；不能逐条冒充本人调用修改API导致部分提交。
- `models.py`新增方案/不可变版本/调整快照/逐人意见及到点反馈；挂起绝不写DeviceIssue，成功才写ACTIVE。
- `frontend/src/App.vue`、MaintenancePreview/api身份与草稿失效模式；独立管理员方案页和本人确认入口。

## Tasks & Acceptance

- [x] `backend/devices/models.py`及迁移：保留历史版本和意见、唯一生效关联与到点反馈。
- [x] `backend/devices/maintenance.py`、views/urls：保存、改版、本人意见、最终原子激活和挂起到点补扫，复用共享业务操作。
- [x] `frontend/src/MaintenancePlans.vue`、MaintenanceConfirmations.vue、App/api：当前版核对、逐人进度和失败保表单，成员仅看本人调整。
- [x] `docs/api-contract.md`：已批准规则发布正式契约。
- [x] 后端真实PG和Chromium：16AC、旧版确认、两人意见与并发新预约/跨卡；失败全回滚。

## Implementation Notes

4.1已验收done，实际完成2026/11/19 21:21:58，原702项证据不改。三组规则已获用户确认；实际开工2026/11/20 22:29:11。隔离PG16427/story42_control，临时目录由TEMP/gpu-story42-current.txt读取，env.ps1提供$py/$pg；使用$lab42变量防env链覆盖$lab。实现代理只跑本条真实PG/Chromium专项，root负责全回归/性能/审查/同版归档及停止实例。每套全新POSTGRES_TEST_DB，证据写当前lab/implementation-*，不写旧lab。root拥有PG，代理不得停。

## Spec Change Log

## Review Triage Log

三层均已报告，先逐项核实判定，随后才分组：

| ID | 来源 | verdict | route | 发现 | 证据及处置 |
| --- | --- | --- | --- | --- | --- |
| B01 | blind | high | patch | 身份重核中断写入后未保留未知状态 | watch→invalidate增加generation，旧写catch直接返回，pendingWrite虽在但uncertain仍false；同账号核实后可显示旧结果并另写。保留原编号，核实后先重查原写入。 |
| B02 | blind | high | patch | 按错端口形状接受保存列表响应 | maintenanceRequest将{plans:[]}在任意端口认作valid；open(reply)无current抛TypeError，清原pending写并可能导致组件渲染失败。按端口验envelope。 |
| B03 | blind | medium | patch | 确认必需字段/本人意见缺失仍被接受 | after.min_memory_gb未验，decisions可空；成员按钮find返回undefined导致异常，且可能在缺显存信息下同意。仅接受完整正显存和恰一条本人意见。 |
| B04 | blind | high | patch | 生效回执未绑定原编号及版本 | 只验code/正issue和version；根会话真实另一方案回执已复现当前目标库issue=null但页面已生效。验证原request_id和expected_version。 |
| B05 | blind | medium | patch | 丢响应重查未更新列表 | retryUnconfirmed调用open不更新plans；当前详情v2但列表仍v1，点旧项恢复旧快照。重查结果同步列表。 |
| B06 | blind | medium | patch | 刷新列表不刷新选中方案 | load只改plans；当前选中意见和版本仍旧，列表与详情矛盾。同步权威选中元数据，保留编辑草稿，版本变更要求显式核对。 |
| B07 | blind | low | patch | 统一503副句对提交未知过强 | save/decision提交后read_plan仍可DB异常，不能把所有错误当写回滚；统一使用尚未确认/重查中性反馈，前端对写入503保留未知状态。 |
| B08 | blind | medium | patch | 新编号重复生效缺回执envelope | plan.issue_id已存在分支直接存plan.activation_result，该值生成时没有request_id/sequence/received_at；文档成功字段缺失。补当前请求元数据，业务仍仅一笔。 |
| B09 | blind | medium | patch | 持久化冲突重开后具体交集不显示 | selected.feedback只有f.message，conflicts虽已持久保存但重开不能查看；复用现有冲突渲染，不额外激活才能读取。 |
| B10 | blind | low | rejected | 历史列表无分页且逐方案读事务 | N+1确存在，但当前16GPU课程规模未证实页面超时；新增分页/限制或大规模预取缓存非直接纠正，不自行改全量列表契约。大历史规模性能边界作为非验收障碍保留本行，既有历史扫描待办不关闭。 |
| E01 | edge | medium | patch | 意见数组/对象触发未捕获TypeError | value not in set遇不可hash JSON值抛TypeError；handled只捕ValueError/DBError，不捕此异常。先类型判定并400。 |
| E02 | edge | high | patch | DTO数组null项引发未分类异常 | isMaintenancePlan的row/d无null保护，异常成为普通TypeError并清pendingWrite；规范化为RESPONSE_UNREADABLE保留原写回执。 |
| E03 | edge | medium | patch | 已生效新请求缺少原请求字段 | 独立核实同B08，分类前独立留行；同一早返回漏envelope根因，分组只修一次。 |
| V01 | verification | medium | patch | 拟开始前的处理超时未覆盖 | 验证层已核查：现有到点与迟到插入只走START_PASSED，未测deadline已到但维护尚未来临；补真实PG持久timeout和同号重放、不改原安排。 |
| R01 | root-browser | high | patch | 另一真实方案回执被当作当前成功 | root-response-binding-before.json/PNG/log：目标2、其他1，target_issue_id=null，page_claims_target_active=true；诊断故意替换回执而不执行目标激活，证明未校验归属，不是DB并发生效问题。 |

| R02 | root-postgres | high | patch | 管理员换卡漏查本人第三张卡有效预留 | root-owner-hold-before.json/log：原A17–19拟B16–18，本人C15–16:30有效hold却ACTIVE且原预约已变B/version2；ClaimHold仅筛target，补同普通复检target或owner判据及具体交集、原记录不变回归。 |

16条：15修补行、1低影响拒绝；仅B04/R01和B08/E03按相同根因合并，13组局部代码/验证纠正，无公共接口新增、无新产品状态、无意图缺口；frozen不改。

## Design Notes

仅一个目标：可执行的维护协调闭环。新增表/迁移仅在隔离PG验证，不修改现有开发数据；无HEAD沿4.1已验收源包做差异，不暂存全部历史。维护额外通知属PRD后续事项，本条提供本人确认列表，不冒用绑定DeviceUse的Notification。

## Verification

逐项映射见verification-4-2.md。真实PG事务并发、角色/CSRF/账号切换、17–19→18–20及19–20新增冲突、同版/旧版、锁等待跨开始、原子回滚与重启补扫；最终正式构建、相关历史回归、独立build审查和bmad-code-review。完成先review，用户验收后done。


实施首轮已完成。根会话读取19文件2175行差异及增量；矩阵映射：save_is_pending对应三类保存，pending_does_not_block对应挂起申请/空档，versions_and_history及two_members对应逐人/旧版，atomic_success与new_conflict对应生效/新冲突，use_requires_real_release对应真实释放/解除，due_scan对应到点不启动。全部覆盖方法已在root-build-specialty.log运行通过：29协调+1迁移+原30轮HTTP=31项PASS205.756秒。Chromium6项最终PASS65.027秒，旧版、草稿保留、已提交丢响应同编号重放及意见变更/撤回均覆盖。新增后端28组合及2个单项早期成功另留原日志，不混计。root继续build三层审查、显式code-review及最终全回归/性能。

## Independent Code Review

显式bmad-code-review四层均完成，无失败层；acceptance-auditor未发现16AC/冻结约束偏离。其余逐项核实判级在先、同根因分组在后：

| ID | 来源 | verdict | route | 发现与核实 |
| --- | --- | --- | --- | --- |
| C01 | blind-hunter | high | patch | 维护反馈未验即渲染：admin feedback:[null]通过isMaintenancePlan而模板f.checked_at/f.message直接解引用，异常中断渲染；验证全部实际消费的反馈及交集字段。 |
| C02 | blind-hunter | high | patch | 刷新丢失未确认写入编号：pendingWrite/saveReceipt仅组件变量，已提交保存丢响应后reload全部丢失，允许新UUID再次新建；按已核实账号保存恢复未结案编号和原参，新写前先恢复，切号不泄漏。 |
| C03 | blind-hunter | high | patch | 版本未前进的旧保存回执被接受：versions端点只校验plan.id，current.version仍expected_version会open并清草稿/编号；成功保存的当前版必须超过expected。 |
| C04 | blind-hunter | medium | patch | 旧意见回执被当成功：decision端点仅验基本plan，当前同版revision仍提交前值也清pending；同版须revision严格前进，否则unknown并明确刷新。 |
| C05 | blind-hunter | medium | patch | 管理员缺确认集合仍显示无需确认：admin decisions空/缺失行仍通过数组校验，模板称无需改排确认，实际requires_confirmation owners非空；验证去重owner集合及状态。 |
| C06 | blind-hunter | high | patch | 损坏错误回执清除原请求：request对HTTP409{}造无code/message的ApiError，组件当已知失败清pending；维护错误白名单/状态及schema失败须RESPONSE_UNREADABLE，保留原编号。 |
| C07 | blind-hunter | medium | patch | 确认列表资格与详情快照竞态：confirmations在RR外取ids，改版移除成员后read_plan抛404令其他有效方案整页不可见；资格及数据读同一提交快照或安全略过已不相关项。 |
| C08 | blind-hunter | low | patch | 已结案到点反馈仍永久重扫：scan_due每0.25秒重新锁全部过期挂起旧版，即便已存在唯一DUE；新扫描查询直接排除已DUE版，既有历史优化待办不关闭。 |
| C09 | blind-hunter | medium | patch | 扫描超时缺方案持久反馈：expired attempt仅写result，不像正常失败写MaintenanceFeedback，重开方案看不到结案失败；在该终态事务一次保存反馈、重复扫不重复。 |
| C10 | blind-hunter | high | patch | 维护受理可无限持有全局入口锁：receive_activation持211锁逐条查原预约及写entry/attempt，未设DB语句/事务界限；现有真实双后端回归已证实另一请求阻塞211，全GPU同门限可被放大。按既有30秒剩余额度界定受理事务，超时保持unknown且无业务写；批量取原预约。 |
| C11 | blind-hunter | medium | patch | 只改原因静默截掉原微秒时间：local用Date加8小时toISOString.slice(0,19)，content再转beijingStart，打开后保存原因会截原microseconds并改变拟时段；时间未编辑时沿用原始ISO值，补fractional真实回归。 |
| CE01 | edge-case-hunter | medium | patch | 管理员确认集合缺漏被接受：独立证实同C05：requires_confirmation=true而decisions=[]校验通过。 |
| CE02 | edge-case-hunter | high | patch | 版本保存旧回执被接受：独立Node探针同C03：当前版未超过expected仍accepted清草稿。 |
| CE03 | edge-case-hunter | high | patch | 反馈空项导致渲染异常：独立Node探针同C01：feedback:[null]校验true、模板会解引用。 |
| CV01 | verification-gap | medium | patch | 未覆盖生产自动维护扫描循环：verification预验证：全部维护测试直接调用scan_due，原recovery_loop测试只断言普通申请；删除loop里的scan_due仍全过。补有界真实loop，DUE和过期receipt终态及原安排不变。 |
| R03 | root-regression | medium | patch | 旧双后端测试同步点落在统一入口之后：root-backend-attempt01-intake-barrier.log真实失败：持210时一请求等210、另一等211，旧断言要求两者都等210；将屏障同步到211统一入口，两独立后端都已达DB、仅一申请一预约和同号原结果断言完整保留。 |

| R04 | root-regression | high | patch | 普通不同目标换卡被共同原卡错误串行：root-intake-source-fifo-before.json及attempt02完整日志：原预约101、目标175/176，入口16/17和app75/76均处理中；旧source_switch测试暂停首笔待第二笔确认，新增泛source相交使第二笔永远等首笔，首笔异常孤儿后假时钟不前进。2.4原规则是普通修改按目标卡排队；保留source periods供维护双向顺位，普通→普通只比目标device和实际申请半开时段。旧测试断言不改，补直接PG守卫。 |

| R05 | root-regression | maybe-false（medium未验证） | defer | 既有历史扫描预算观察续留：attempt04原45轮在并行全回归中等待下一位5秒后无allocation，根独立同45轮/原5秒断言PASS105.822秒；claims/matching/availability及原45断言均与已验收4.1字节一致。扫描新卡须经过旧受阻卡/历史tail是已知3.5优化待办，本次尚无失败新卡逐卡耗时轨迹，不能证明4.2引入生产SLA回归；需记录callback MATCH_BUSY、实际扫描卡序/耗时及首次可见时刻才能核定。保留原deadline和完整锁集，不用独立成功JSON覆盖失败尝试。 |

18行：17修补行、1既有未验证观察续留；C01/CE03、C03/CE02、C05/CE01分别同根因合并，共14组；无待产品拍板项；1条既有历史扫描观察续留，无拒绝。用户已授权修复影响验收问题，直接执行，无重复许可。

### Review Findings

- [x] [Review][Patch] C01 维护反馈未验即渲染
- [x] [Review][Patch] C02 刷新丢失未确认写入编号
- [x] [Review][Patch] C03 版本未前进的旧保存回执被接受
- [x] [Review][Patch] C04 旧意见回执被当成功
- [x] [Review][Patch] C05 管理员缺确认集合仍显示无需确认
- [x] [Review][Patch] C06 损坏错误回执清除原请求
- [x] [Review][Patch] C07 确认列表资格与详情快照竞态
- [x] [Review][Patch] C08 已结案到点反馈仍永久重扫
- [x] [Review][Patch] C09 扫描超时缺方案持久反馈
- [x] [Review][Patch] C10 维护受理可无限持有全局入口锁
- [x] [Review][Patch] C11 只改原因静默截掉原微秒时间
- [x] [Review][Patch] CE01 管理员确认集合缺漏被接受
- [x] [Review][Patch] CE02 版本保存旧回执被接受
- [x] [Review][Patch] CE03 反馈空项导致渲染异常
- [x] [Review][Patch] CV01 未覆盖生产自动维护扫描循环
- [x] [Review][Patch] R03 旧双后端测试同步点落在统一入口之后

Rejected：无。

- [x] [Review][Patch] R04 普通不同目标换卡被共同原卡错误串行；保留2.4目标卡顺序与维护整批相关卡顺序。

- [x] [Review][Defer] R05 既有历史扫描预算观察（medium未验证）：用户3.5已保留优化待办；失败并行45轮与独立45轮通过均存证，待逐卡轨迹量化，不改4.2已确认规则。

## 最终实测与交付（2026/11/21 00:55:33，北京时间）

故事及冲刺为review，等待用户验收；实际完成栏仍待验收，后续关闭按本次实施复核完成时间回填。4.1已done，实际完成2026/11/19 21:21:58，原702项证据及验收校验不改。

| 检查 | 实际结果 |
| --- | --- |
| 完整后端 | 443/443 PASS，940.608秒，accounts/devices全量、真实隔离PostgreSQL17.12 |
| 当前条目后端 | 41项协调 + 1项0022真实历史迁移均包含在443，不重复累计 |
| 最终Chromium | 17套225项 + 独立通知发布6项 = 231/231 PASS，Chromium159.0.8154.6 |
| 本条浏览器 | 原协调14项 + 四层审查9项均在最终225中；账号/CSRF、意见撤回、草稿、丢响应/刷新原号、坏回执及微秒均过 |
| NFR-003 | 600次，三轮P95 [1892.1, 1832.9, 1875.4]毫秒；失败/超时/抽样不一致全0 |
| NFR-005回归 | 3.310683秒；默认1秒扫描，含通知失败重试及在途2秒旧GET，完整DOM≤5秒 |
| 静态/构建 | Django check、无待生成迁移、正式Vite构建逐文件SHA256复现通过 |
| 版本 | index-u8Uc9R25.js / index-B1LJEzSa.css；后端94文件及前端/构建20文件在各自最终回归、构建复现及性能验证前后均未变 |
| 旧证据 | 3.1–3.5及4.1原证据、验收附加校验全部PASS |
| 环境 | 仅自建PG16427停止，核对PID/数据目录/二进制/监听端口；不改其他服务或开发库 |

16AC逐项PASS映射在verification-4-2.md和evidence/4-2/root-matrix-audit.json。重点：挂起不占位、旧版不得授权、两人缺任一意见不生效、19–20新增冲突精确反馈、整批改排与维护一起提交，失败保留原ID/时段/确认快照；同卡及跨卡按统一顺位，先到失败后继续复检；意见撤回与激活串行；到点/处理超时及晚到写入不启动维护。本人第三卡READY/PROCESSING预留的16–16:30交集已修复并复验。

Build三层16行逐项判级，15修补行合并13组已修，1条低影响历史列表规模项拒绝；显式code-review四层及根回归18行，17修补行合并14组已修，1条既有历史扫描预算观察（medium未验证）续留。无失败层或产品待定，本条已确认high/medium已修。根会话重新读取最终21文件差异及全部修补增量，并复核冻结矩阵。历史扫描优化待办继续保留；本条跳过已DUE版本不等于完成3.5的大历史优化。4.3真实故障/维护到点与恢复、4.4核实、4.5独立他人改排仍留后续，不提前关闭。

保留首轮真实失败而非删证：root-response-binding-before JSON/PNG、root-owner-hold-before JSON/log，及完整后端第一次旧屏障失败root-backend-attempt01-intake-barrier.*。旧测试改为统一211/0屏障，两个独立后端与唯一申请/预约、同号原结果断言均保留；ac09首次到16点请求的received修为真实16点，其余等锁/迟到写仍用原收到时刻。首轮9项浏览器中2条取证脚本错误已保留attempt01并修取证后9/9通过。

R04的442项尝试因普通换卡source顺位回归而停止，保留root-intake-source-fifo-before.json及attempt02日志；恢复普通目标卡顺位，原source_switch断言不变并补直接PG守卫。修复后再次运行全部后端和17套浏览器。其后并行压力下旧GPU等待加INSERT等待测试的结案时刻超过400ms余量约73ms，原日志root-backend-attempt03-timing.*保留；未改生产代码、截止或断言，最终443项按原始发现清单完整覆盖：22项严格截止类、领取后台扫描类各用独立测试进程/新库，其余类2进程执行，合计443个唯一测试ID逐项核对，无跳过或放宽断言；结果为各Django阶段原始摘要之和。同时保留attempt04旧45轮超5秒观察与独立原45轮105.822秒通过均存证；原历史扫描优化保持待办，不宣称已验证大历史预算。

早期216项浏览器在root-pre-codereview-browser中单列，不混计最终231；首次443全量前的436中断不算通过。最终443、225及静默6项和600次性能均分别保留原始日志/JSON/截图；源码、构建、清单及SHA256在evidence/4-2同版归档。仓库NO_HEAD，采用已验收4.1源码包基线；未暂存全部历史、未提交或推送。

## 用户验收关闭

2026/11/21 02:00:03（北京时间）登记用户验收通过，按实际实施与复审结束时刻 2026/11/21 00:55:33 回填。原有 1636 项证据的 SHA-256 全部匹配。压测、通知、源码和构建归档见关闭记录（工程内 `_bmad-output/implementation-artifacts/evidence/4-2/acceptance.json`）。
