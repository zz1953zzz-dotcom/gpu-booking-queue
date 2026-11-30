---
title: '3.2 按可交接空档匹配'
type: feature
created: '2026-11-19'
status: done
route: dispatch
baseline_commit: NO_HEAD
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-3-context.md'
---

<frozen-after-approval reason="用户已授权条件齐备直接实施、审查及修补">

## Intent

统一可交接连续空档和保序候选选择，接通2.3立即使用、2.5取消及已有释放匹配事件。依据PRD FR-016、ADR-002、epics 3.2全部15条AC；预留及通知由3.3联验。

## Boundaries & Constraints

实际复检时刻起算当前空档；未释放、仅预计结束、释放待核实、当前故障或维护均不能交接。后续确认预约、有效预留/占用及已生效维护截断空档，拟维护不截断。只选WAITING，按登记时间、序号、ID稳定排序，空元数据保留待确认。窗口使用集中配置CLAIM_WINDOW；窗口加完整时长恰好放下也合格。放不下保留状态、登记时间和序号，继续找后续者；下轮长空档旧等待恢复优先。

立即申请沿用收到时刻的在先等待边界、原受理顺序及锁内最新复检。存在合格在先者时返回WAITING_PRIORITY，不产生新用卡；只有放不下者时不阻止合法新申请。取消/释放保留唯一原事件和原回执，提交后匹配；受阻及漏处理可补扫。GPU锁串行事件检查；遵守GPU→账号→业务行锁序。扫描逐卡跳过被锁卡，下轮补扫。

候选交接持久化但明确未分配，可重新检查；不能据此永久完成待办、改变WAITING、占时段或启动领取截止。3.3消费前再次复检，预留/通知/待领取原子写入、NFR-005留联验。本人跨卡领取复检留3.4，不新增产品过滤规则。只迁移隔离测试库；不变更现有数据、不推送部署。

用户补充决定（2026/11/19）：新申请时长上限调低后，已经成功登记的等待保留原时长继续参与匹配，不按当前新入队上限认定旧元数据不完整。原申请时长必须完整放进当前领取窗口和空档；立即使用的在先等待判断、普通选择、刷新和补扫一致。新入队仍按当前上限校验，原回执与登记顺序不变。

## I/O & Edge-Case Matrix

| 场景 | 初态/操作 | 结果 |
| --- | --- | --- |
| AC01/08 | 15:30释放，16:00预约/生效维护/有效占用；另有拟维护 | 空档15:30–16:00；拟维护不截断 |
| AC02/13 | 30分钟空档，窗口10，申请20/25 | 前者选中，后者无符合者 |
| AC03–05/14 | 先90后30，空档60；下轮100 | 先选30，再选旧90；原时间及序号不变 |
| AC06/07 | 同时登记108/109；故障/待核实 | 先108；受阻零候选 |
| AC10–12/15 | 窗口12，时长30，空档41/42 | 41跳过且保序，42选中；恢复10复跑 |
| AC09/2.3 | 先90后50，空档60，新立即30 | 候选50，立即拒绝且零用卡；真实预留留3.3 |
| 2.5/释放 | 真实取消/释放、重复及补扫 | 原事件唯一、最新空档候选；无占用/通知新增 |
| 并发 | 等锁时新增安排/改候选状态；并发补扫 | 用最新记录、唯一交接，不覆盖新状态 |

</frozen-after-approval>

## Code Map

- backend/devices/availability.py：复用can_handoff/effective_issue_at/valid_hold_at。
- 新matching.py：空档、候选、跳过原因、事件处理/补扫；models.py及迁移保存未分配交接。
- immediate.py、reservations.py：复用共享选择器，保留受理顺序/原号恢复及锁内确认。
- cancellations.py、uses.py：保留原回执和唯一匹配事件，提交后触发；新管理命令补扫。
- docs/api-contract.md、README.md：候选非预留、内部服务结果、执行入口及3.3边界。

## Tasks & Acceptance

- [x] matching.py及模型迁移：共享选择与可重试事件交接。
- [x] 立即使用/取消/释放入口和补扫命令：真实衔接且重复无额外业务。
- [x] 契约及运行文档：结果、锁序和未分配边界。
- [x] test_matching.py等：15AC、真实API和独立连接并发；必要浏览器及既有回归。
- [x] 独立审查、修补复跑，保存日志/数据库快照及同版源码，状态review。

### Review Findings

- [x] [Review][Decision] 调低新申请上限后，旧等待保留已登记时长继续匹配；用户已确认，三条匹配路径及新入队边界均实现。
- [x] [Review][Patch] 取得通用及目标快照锁后才采样检查时间，非阻塞失败完整回滚（CR1）。
- [x] [Review][Patch] 只锁本轮WAITING业务行（CR4）。
- [x] [Review][Patch] 服务和常驻命令统一区分可重试数据库错误，非重试异常传播（CR7/CR12及复核补充）。
- [x] [Review][Patch] 一轮错误处理完其余卡并输出结果后，--once以非零退出；锁忙正常延期（CR8）。
- [x] [Review][Patch] 真进程提交后退出、新扫描进程恢复原唯一事件和交接；安全目标支持合法测试克隆（CR10）。
- [x] [Review][Patch] 常驻命令第二轮刷新及瞬时故障恢复有数据库断言（CR11）。
- [x] [Review][Patch] 原时长完整匹配、立即优先、补扫、新入队上限和原号回放一致（CR3）。

#### Rejected

CR2：low，沿Build B8保留原登记顺序且本轮未分配，实际分配时钟留3.3联验。CR5/CR6：low，未分配历史消费状态与真实规模时效留3.3；本轮已消除反向JOIN放大、重复空档和队列查询，不引入未经实测的另一套调度状态。CR9：false，真实服务从事件/原申请推导卡并限定同卡候选，没有用户可写跨卡关联入口。

## Design Notes

开工PASS，无待决项。新迁移仅新增交接信息；无不可逆外部动作。仓库仍无HEAD，沿用已验收3.1源码包及当前摘要作为审查基线，已有全部未跟踪文件不暂存。3.1时钟异常原号策略保持；同一事件候选快照不构成领取资格。

## Verification

隔离PostgreSQL实测全部AC与真实接口，独立连接控制竞争；Django check、迁移一致性、完整accounts/devices回归、适用Chromium和生产构建。记录有效结果与原始日志，不累加重复阶段。3.3真实预留/通知和NFR-005继续未完成。

## Implementation Notes

### 最终实现和独立复核（2026/11/19 01:02:40，北京时间）

Build三路11条发现完成5组修补，正式bmad-code-review四路12条发现完成7组修补；用户补充旧时长改配规则已落实。原审查者定向复核PASS（仅源码/测试/日志检查），无未决规则或验收阻碍。逐项裁定及低影响观察保留，未隐藏被拒绝建议。

| 最终验证 | 实测 | 证据 |
| --- | --- | --- |
| accounts/devices 完整回归 | 302项 PASS，309.981s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-2/root-full-final.log`） |
| 3.2 最终专项 | 38项 PASS，35.244s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-2/matching-duration-policy-test.log`） |
| 3.2 Chromium | 1项 PASS，8.696s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-2/root-matching-browser-final.log`） |
| 既有 Chromium | 75项 PASS，403.391s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-2/root-legacy75-final.log`） |
| 原请求恢复 Chromium | 25项 PASS，118.289s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-2/root-recovery25-final.log`） |
| 等待 Chromium | 27项 PASS，144.403s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-2/root-waiting27-final.log`） |

后端全量302项包含本故事38项；Chromium共128项，不累加不同阶段的重复测试。15条AC逐项见映射（工程内 `_bmad-output/implementation-artifacts/evidence/3-2/ac-mapping.md`），AC09真实预留及通知仍按用户范围留3.3联验；本轮确认真实候选交接、立即申请不抢先，取消/释放原事件和回执保持。

关键证据包括90→跳过/50→选中、下轮恢复旧90、10→12→10与41/42边界、故障/未释放/待核实零候选、同事件并发、逐卡跳锁/错误隔离、快照等锁后重采时间、命令二轮及错误退出、释放/取消在业务提交后回调前真实退出并由新进程恢复。旧240在新上限120下250合格/249保序跳过，新121拒绝，普通/立即/事件/补扫一致，旧回执不变。

一次中间全量因新增测试的隔离断言未识别Django数字后缀克隆而失败，原始日志保留为root-full-postreview.log；修正只接受严格合法克隆并核对实际连接库后，最终--parallel4全量中的真实子进程用例已通过。未安装依赖掩盖其错误，也未放宽至控制/业务库。前期脚本定位问题与最终PASS阶段分开记录。

Django检查、迁移一致性及Vite构建通过；最终运行前后110个源码/测试/产物摘要一致。同版源码、构建包、原始快照和最终索引（工程内 `_bmad-output/implementation-artifacts/evidence/3-2/final-verification.json`）均归档。隔离PostgreSQL已核对所属进程后停止。未暂存、提交、推送或部署；仓库无HEAD，审查基线是已验收3.1源码包及初始摘要。

本次实现及复核记录时间为2026/11/19 01:02:40；故事in-review、冲刺review，实际完成待用户验收后按本记录回填。真实分配/预留/通知、失败回滚、NFR-005及完整接手演练继续留3.3，本人跨卡领取复检留3.4。

## Spec Change Log

2026/11/19 独立审查CR3发现当前新入队上限会把旧已接受时长错误当成元数据缺失。用户明确选择保留已登记时长继续参与匹配，已授权追加冻结意图；新入队仍用当前上限，旧等待按原完整时长与当前窗口/空档比较。KEEP：原登记时间和序号、原回执、received_at在先边界、全部锁及异常修补、未分配边界和3.3原子写入联验。

## Review Triage Log

### Build 三路审查（全部返回后逐条裁定）

| ID | 发现 | 裁定/证据与处理 |
| --- | --- | --- |
| B1 blind | 原无事件快照在新增事件后停止刷新 | medium / patch。scan末尾只在全部事件为空时调用无源快照；已有候选可长期过时。每卡当前通用快照持续刷新。 |
| B2 blind | 发现设备的多路反向JOIN产生历史笛卡尔积 | medium / patch。四个一对多关系组合后distinct不能避免中间放大；改Exists/独立ID集合，避免日常历史增长放大扫描。 |
| B3 blind | 同卡每个历史事件重复读取空档/队列 | medium / patch。相同边界可复用同一锁内检查结果；通用选择每卡一次，申请边界单独缓存，不让快照写入次数倍增可用性查询。保留每原事件唯一身份。 |
| B4 blind | 同卡一轮共用检查时间可能跨过截止 | false。这些明确是checked_at的未分配快照，非写入时授权；3.3必须重采时间并再复检。以每卡同一轮检查结果写多个事件，标明共同检查时刻，不声称多个已确认分配或提交时刻。 |
| B5 blind | 同步on_commit匹配等锁拖住已成功HTTP | medium / patch。robust只捕获异常、不限制等锁；提交后改非阻塞尝试，锁忙保留原事件供扫描，不阻塞成功回执。 |
| B6 blind | 扫描只跳GPU锁，账号或业务锁阻塞后续卡 | medium / patch。_lock_waits和事件行仍阻塞；逐卡非阻塞获得完整集合，失败整卡回滚留待下轮。 |
| B7 blind | 一张卡数据库错误中止整轮 | medium / patch。命令仅外层OperationalError捕获；按卡隔离可重试数据库错误并继续，保留日志与下轮重查，不吞掉编程异常。 |
| B8 blind | 回拨后普通扫描可看到登记时间晚于检查时刻 | low / rejected。3.1用户决定约束新登记，不曾删除既有等待或改变其优先权；本轮选原记录保序且allocated:false，不生成未来领取资格。立即入口仍保留原received_at边界。真实分配时钟裁决属于用户明确留给3.3的原子写入联验，记录风险，不擅自新增暂停整队/跳过在先者规则。 |
| B9 blind | 手工构造跨卡事件/候选关联可入库 | false。所有实际写入从事件/原申请取device，候选查询强制同device，刷新也以这些受保护来源重查；没有用户可指定关联字段的接口。仅任意ORM写入坏数据不证明当前服务可产生错卡关联。 |
| E1 edge | 只有历史申请快照时，后来等待超过旧cutoff永远不选 | medium / patch。同B1根因：缺少持续的当前通用选择。保留原申请cutoff，同时刷新每卡当前通用快照。 |
| V1 verification | 重扫测试只数快照，未断言原无源候选变化 | medium / patch（预验证）。补同一无源快照、关闭旧候选、新候选和新checked_at断言，并覆盖新增事件后的持续刷新。 |

11条已逐项裁定；B1/E1/V1归一修补组，B2、B3、B5/B6、B7另处理。无新增产品待决。B8后续真实分配时钟联验保留在3.3清单。

### 独立 bmad-code-review（四路全部返回）

12条发现逐项核对，edge层完成且无新增发现。以下CR3改配规则已向用户发出文本问题，其他修补可独立进行。

| ID/来源 | 发现 | 裁定与处理 |
| --- | --- | --- |
| CR1 blind | 事件/刷新在快照行锁之前采样检查时间 | medium / patch。process_event默认阻塞和refresh_handoff均在_save_handoff取得原快照锁前采样；完整相关快照锁需先取得，再采样及选择，补独立连接跨边界测试。 |
| CR2 blind | 普通候选可来自晚于检查时刻的登记 | low / rejected（carried B8）。既有等待不重新登记或重排，本轮不生成领取资格；实际分配时钟裁决留3.3明确联验，未擅定新的暂停/删除规则。 |
| CR3 blind | 调低新申请上限会使已接受长等待被标元数据缺失 | medium / decision resolved→patch。用户明确保留已登记时长继续匹配；已追加冻结意图，普通/立即/补扫统一沿旧时长，新入队仍用当前上限，补真实入队后改配回归。 |
| CR4 blind | 匹配锁定已结束/取消的全部历史等待 | low / patch。仅WAITING参与且仅这些账号被锁，业务行同样应限定参与集合，减少无关锁；直接修正查询范围。 |
| CR5 blind | 未分配事件历史每秒全量重写 | low / rejected。3.2还没有已消费分配，全部为可重试未分配快照；已消除JOIN放大及重复查询，永久完成/消费状态由3.3原子分配引入。后续容量及消费停止策略随3.3验证，不新增另一套完成状态。 |
| CR6 blind | 不同cutoff仍有A×W的内存扫描 | low / rejected。相对已有一次锁内队列读取，没有当前规模超时证据；改为索引/增量调度会增加复杂性。多事件查询复用已实测，真实规模及NFR-005随3.3验证。 |
| CR7 blind | DatabaseError也吞ProgrammingError/IntegrityError | medium / patch。当前仅验证ValueError不够；区分可重试数据库异常，非重试的编程/约束错误继续传播，补两类测试。 |
| CR8 blind | --once遇到DATABASE_ERROR仍退出0 | medium / patch。一轮先保留各卡结果，再以失败退出状态报告数据库失败；正常锁忙延期不算失败，常驻命令仍按轮恢复。 |
| CR9 blind | 模型可被手工构造跨卡关联 | false（carried B9）。全部真实写入从受保护来源取卡并限定同卡候选，没有可提交跨卡关联的用户接口；任意ORM坏数据不构成现行服务缺陷。 |
| CR10 blind | 仅异常模拟，未真实终止/重启匹配进程 | medium / patch（验证）。补业务已提交但回调前进程退出，重启扫描消费原事件的隔离PostgreSQL子进程证据，事件及交接各唯一。 |
| CR11 verification | 常驻命令未测试第二轮 | medium / patch（预验证）。目前command仅--once；受控sleep更新候选并在第二轮后KeyboardInterrupt，断言实际循环写入。 |
| CR12 acceptance | 非重试数据库错误被吞违背B7约束 | medium / patch。与CR7同根因，修复并覆盖ProgrammingError和IntegrityError不被伪装为可重试结果。 |

CR7/CR12为同组，其他存活项分别处理；3条低影响观察和1条false逐条保留。CR3已获用户答复，实施原时长匹配规则后统一复跑。

实际开工2026/11/19 00:19:21（北京时间）。用户已授权条件齐备直接实施、审查和修补，无中间审批；故事单一目标不拆分。测试环境：TEMP/gpu-story32-current.txt指向lab，先加载其中env.ps1取得$py/$pg及数据库配置。PostgreSQL由主会话拥有，不得停止或重启；每个测试套件用独立POSTGRES_TEST_DB。旧源码包及baseline-manifest在lab中，证据写evidence/3-2/。实施代理运行专项和适用浏览器；主会话负责最终完整回归。

## 用户验收关闭

2026/11/19 01:05:12（北京时间）用户确认通过，故事done。实际完成按原实现及独立复核记录2026/11/19 01:02:40回填；原测试日志、快照、源码/构建包和review索引不改，验收元数据另存evidence/3-2/acceptance.json。3.3真实分配联验不提前勾选。
