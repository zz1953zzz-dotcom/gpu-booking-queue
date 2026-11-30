---
title: '3.4 领取复检与登记开始'
type: feature
created: '2026-11-19'
status: done
route: dispatch
baseline_commit: NO_HEAD
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-3-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/verification-3-4.md'
---

<frozen-after-approval reason="用户授权检查通过直接实施；联验范围已确认">

## Intent

让本人领取真实分配，按最新事实确认唯一用卡；15AC以附录原编号为准。

## Boundaries & Constraints

本人member/兼任、会话/CSRF；原分配幂等。截止严格早于，处理默认30秒；完整锁后取时，按确认时刻加原时长重检自身hold外区间。成功原子转换hold、等待/名额与唯一use；失败保原序。原通知/加入回执不改。共享服务联验取消/超时/维护，真实取消页面及完整维护入口留后续。迟到结果不改原终态或新分配；本人冲突未变时同空档通知一次。

## I/O & Edge-Case Matrix

| Given | When | Then |
| --- | --- | --- |
| 15:10截止 | 15:09:58收到 | PROCESSING，到原截止仍保预留 |
| 原时长30 | 15:04确认 | 15:04–15:34，CLAIMED、名额0、use1 |
| 原hold到15:40 | 需用至15:40:03 | 两种先后均返回真实3秒交集 |
| 本人跨卡冲突 | 领取失败 | 解除hold、保序回队、选下一合格者 |
| 同分配重试 | 成功/丢响应/并发 | 原结果、use不重复 |
| 取消/超时/维护先结案 | 迟到复检/旧任务 | 保原结案，新分配不变 |

</frozen-after-approval>

## Code Map

- `backend/devices/starts.py`：复用入站及写后截止保护；claim独立域。
- `backend/devices/availability.py`、`reservations.py`：完整时段/实际交接，排除自身hold。
- `backend/devices/matching.py`：保原序、持久冲突抑制，提交后匹配。
- `frontend/src/WaitPanel.vue`、`api.js`：复用身份代次/校时/读取，新增确认与原结果；不破坏发布验证。

## Tasks & Acceptance

- [x] `backend/devices/models.py`及迁移：持久领取/结案与唯一来源。
- [x] `backend/devices/claims.py`：受理、最新复检、共用结案与恢复。
- [x] `backend/devices/views.py`、`backend/config/urls.py`：本人提交/读取；配置独立处理时限。
- [x] `frontend/src/WaitPanel.vue`、`frontend/src/App.vue`：202直显处理、原结果核查及成功联动。
- [x] `docs/api-contract.md`：同步字段/错误/幂等。
- [x] `backend/devices/test_claims.py`、`frontend/tests/browser_claims.py`：15AC、45轮及附录边界；全量回归/审查/证据归档。

## Implementation Notes

## Spec Change Log

## Review Triage Log

Build 三层已全部返回后逐条裁决（B=blind，E=edge，V=verification；原文另存证据）：

| ID | 裁决／处理 | 核对依据 |
| --- | --- | --- |
| B01 | medium / patch | claims._lock 联接server却未限定FOR UPDATE对象，确会连锁服务器；限定self并测同服务器另一GPU扫描。 |
| B02 | high / patch | receive_claim未归并已经发布的较早入站，后来者可先过期或延长截止；与E01/E02同根因。 |
| B03 | low / patch | PostgreSQL CHECK的UNKNOWN允许单边NULL；直接补成对非空条件及约束测试。 |
| B04 | medium / patch | detail两处result独立校验，未约束相等和终态；补一致性及损坏回执验证。 |
| B05 | medium / patch | CLAIM_REJECTED允许usage且模板按usage存在渲染；可造成假使用中，双端直接纠正。 |
| B06 | medium / patch | 切换分配先清结果却保旧detail，失败后旧分配语义错配；原detail和原结果须成对替换。 |
| B07 | medium / patch | 拒绝已释放hold但只更新等待列表，查卡快照未刷新；终态发既有settled事件。 |
| B08 | low / patch | 成功原回执不可变，但展示写作当前使用中，续用/释放后易混淆；明确为原领取回执，当前记录以下方用卡为准。 |
| B09 | low / patch | 每秒预取所有历史分配，只显示第一项；直接限制每条等待最新一条，旧ID仍由详情接口查询。 |
| B10 | low / reject | 确有全历史物化，但尚无日常规模超时或违背NFR的证据；避免引入基于时间的复杂裁剪而漏掉未释放交接事实。另跑查卡性能回归；以后按实测规划大历史量优化。 |
| B11 | medium / patch | 浏览器无真实409业务拒绝验证；增冲突原因/区间/回队/无假成功及新分配导航。 |
| E01 | high / patch | 较晚过期重试抢先锁定可把及时入站判成CLAIM_EXPIRED；同B02。 |
| E02 | high / patch | 后到及时重试可先保存更晚received_at及deadline；同B02。 |
| V01 | medium / patch | 跨GPU已用卡分支确无领取专项覆盖；增加真实PG的OWN_USE_OVERLAP、原序及零新use。 |
| V02 | medium / patch | 真实409接收/呈现分支无Chromium验证；与B11同根因。 |
| S01 | medium / patch | 主会话追踪发现同分配详情失败/读取中仍保留旧可领取动作；暂停动作，保留原编号核查，避免旧资格误导。 |

本轮均为已有规则的局部纠正或验证补齐，无新增产品决策；未改冻结意图。B10无验收阻塞，保留优化观察。

独立 bmad-code-review 四层全部返回（受并发槽限制，先三层，再启动验收层；全部收齐后裁决）：

| ID | 裁决／处理 | 核对依据 |
| --- | --- | --- |
| C01 blind | high / patch | INSERT等写锁等待20秒但未过截止时仍保留旧checked_at，完整时长末尾可漏冲突；最终确认须在潜在阻塞写锁已取得后取时，重评完整区间。 |
| C02 blind | medium / patch | 失响后原分配超时并出现新分配，重载仅暴露latest，原ID在内存中丢失；按账号保存未确认原分配，查询终态后清理。 |
| C03 blind | medium / patch | 只校验成功内部起止一致，未拒绝早于visible/已知received或超出已知deadline的成功；与A01同根因。 |
| C04 blind | medium / patch | 已核对受理时间和处理截止可被后续损坏回执改写；已有非空原值时必须保持一致。 |
| C05 blind | low / defer | 保守累加全部RTT确可能提前显示不可领取；此为3.3已验收的时钟上界政策，非本次新改。保留安全上界，后续如优化须同时证明慢旧响应不会延长窗口。 |
| C06 blind | low / patch | API notification用结案消息替换原通知常量，虽通知行未改，接口原通知语义丢失；保留原通知，结果消息另用result。 |
| C07 blind | low / reject | 阻塞GPU/账号锁可能长占工作线程，但长锁属于异常运维条件；保护截止、锁内迟到拒绝已覆盖且无迟到use。没有日常规模worker耗尽证据，不扩展本故事的入站超时回执协议。 |
| C08 blind | low / reject | 与B10相同全历史物化观察；未给出日常规模违背处理限时的证据，复杂裁剪易漏未释放事实，保留实测后优化。 |
| C09 blind | low / reject | 持久抑制引入逐候选查询，但没有代表性规模时效失败；本轮保留正确性，不加入未经测量的批量缓存/分支。NFR005另实测。 |
| C10 blind | low / reject | int32秒及极大ID取模边界确存在，2038年/超过21亿分配非当前日常场景；协议迁移复杂，本轮不引入。跨年2026→2027无此问题。 |
| E03 edge | high / patch | use.start_at > checked_at 被过滤；请求前回拨但仍晚于visible时会漏掉本人另卡已确认时段，直接按整个use区间检查并测回拨初态。 |
| V03 verification | medium / patch | 现有权限例仅覆盖受理前；补受理后撤销成员/停用再settle，断言ELIGIBILITY_LOST及零use、原序。 |
| A01 acceptance | medium / patch | 已直接验证14:00成功回执可被15:00发布分配接受；同C03，必须保持未知结果，不宣告成功。 |

上述8个patch发现按7个根因处理；用户已授权修复影响验收问题，继续修补并定点/整体回归，无需中间确认。4个low拒绝及1个已有政策defer均不阻塞本轮验收。

### Review Findings

- [x] [Review][Patch] Build三层12组问题已修补：最早受理、限定GPU锁、成对时间戳、回执一致性、拒绝不带use、详情不混配、拒绝刷新查卡、原回执标签、latest预取、真实409浏览器、本人跨卡use及旧资格撤下。定点后端9/9、Chromium14/14，随后完整后端357/357通过。
- [x] [Review][Patch] C01 写锁等待后按最终确认时刻复检完整时长并持久一致回执。
- [x] [Review][Patch] C02 原分配失响后出现新分配，重载仍能查回原ID；按账号隔离、损坏存储不授权。
- [x] [Review][Patch] C03/A01 拒绝不可能的成功时刻，不能早于发布或已知受理/超出已知截止。
- [x] [Review][Patch] C04 核对已知received/deadline不可被后续损坏反馈改变。
- [x] [Review][Patch] C06 原通知与结案结果消息分别保留。
- [x] [Review][Patch] E03 回拨前已开始的本人另一GPU用卡仍按整个区间冲突。
- [x] [Review][Patch] V03 受理后撤销成员或停用账号再确认，不新增use且保原等待信息。
- [x] [Review][Defer] C05 保守RTT上界可能提前禁用；沿3.3已验收政策，记录deferred-work.md，后续优化不得延长窗口。

Rejected：C07异常长锁线程占用、C08全历史物化、C09逐候选查询、C10极大ID/2038编码边界均为low；没有当前日常规模验收失败证据，修复需要增加协议/缓存/裁剪复杂性，保留当前有界资格及迟到拒绝行为。各条事实及裁决见上表，不作为本轮验收阻塞。

## Design Notes

仅新隔离库迁移；NO_HEAD沿已验收3.3源包，不暂存他事。技术细节/命令见附录；无剩余产品待决。原执行/通知时刻不可因重试重置。

## Verification

隔离PG真实事务/HTTP与Chromium，保留时间线/表快照；全量accounts/devices、既有及新增浏览器、构建/迁移检查；复审修补后review待验收。

实际开工2026/11/19 13:23:55（北京时间）。新隔离环境TEMP/gpu-story34-current.txt→lab/env.ps1；baseline33及closed33-source.zip为已验收3.3源码包，diff脚本capture_diff.py已准备。每组新POSTGRES_TEST_DB；主会话拥有PG，不得停止；不得重跑技能render或递归委派。用户已授权整条实施与修补，不需中间审批，产物先review待验收。

主会话自审：旧67项关联回归出现4个旧inactive等效初态约束错误、1个“第一条SQL”阶段断言失效；原日志root-legacy-probe.log保留。SQL断言已改为精确识别唯一Device候选枚举，仍要求EXISTS、无LEFT OUTER JOIN，原单轮gap/边界选择次数不改。独立历史探针先迁至0019并创建当时合法inactive/CLOSED分配，再升当前，已复现claim_allocation_result迁移失败；实施代理补兼容及真实升级回归，不伪造历史结案时间。

矩阵审计：六行分别由test_ac01_02、test_ac03_04_11_12、test_ac05与test_ac06、test_ac07、HTTP幂等及浏览器失响、exact_processing/maintenance/45轮竞争覆盖；19项专项全部已运行通过（94.516秒）。15AC映射见附录及最终证据；原始窗口/时长/原登记序保留。

独立复审修补已验证：后端本轮定点9/9（7.810秒）、Chromium19/19（112.874秒）。原edge审查者限定复核E03/C01关闭，原验收审查者限定复核C02/C03/C04/A01关闭；二者均只读当前源码及相应用例JSON/日志，未声称重新执行测试。当前无剩余high/medium。最终整体回归与性能结果另见本卡最终Verification及证据索引。

## 最终验证与交付记录

2026/11/19 14:49:41（北京时间）完成实现、审查修补及最终验证。故事先in-review，冲刺review，实际完成栏保留待验收；后续用户确认时以本时刻回填。3.3已done，实际完成02:23:06；3.5不提前开工。

- 隔离PostgreSQL完整accounts/devices：**363/363，336.826秒**，包含本故事31项及1项0019→0020真实历史迁移。
- 同版Chromium：**153/153**＝既有128（各组独立库）＋领取19（112.874秒）＋发布/窗口/时效6（46.096秒）。19项含真实409、原序后继、丢响应查回/原分配重试、跨重载旧ID恢复、缓存账号隔离/损坏、202原截止和矛盾成功时刻拒绝。
- CONS-02 **45轮**，三种确认顺序各15，独立连接、Barrier及实际Lock等待；重复use、回执不一致均0。原use/hold/名额/登记时间和序号/后续分配快照均保留。
- NFR-005：真实默认1秒扫描、首次通知失败重试、释放前在途2秒旧快照至GPU/入口/截止完整DOM，**3.572546秒**，≤5秒。3.3原3.533758秒证据保持不变。
- NFR-003补充回归：10个登录页面、每轮200次共600，三轮P95 **553 / 792.1 / 764.1毫秒**；超时、错误和抽查不一致均0，每轮20批确有重叠。16GPU、600预约、400用卡、20等待、1预留、2问题；本机WSGI/正式构建实测，不替代课程目标机或真人交接。
- Django check、迁移差异检查、正式构建、冲刺表校验通过。82个后端文件与前端源码/构建17项均匹配测试前哈希，重新构建仍一致。任务独占PG数据目录、进程、二进制及50136端口核实后停止；失败汇总留下的5个隔离克隆已清理，其他服务未动。

修复关键证据：较晚重试不能使较早有效入站过期/延长；写锁等20秒后成功07:10:18–07:40:18，尾部新冲突07:40:10–07:40:18则回滚use；回拨前另一GPU已开始use仍冲突；受理后撤销成员/停用均资格丢失且原序不改。原通知文本、发布hold区间及加入回执不改。独立原审查者已限定复核两类时钟和缓存/回执修补，均关闭；无未解决high/medium，C05既有时钟保守策略另记后续。

历史失败均保留：旧迁移兼容问题、测试夹具/等待阶段修正，以及Django克隆库名与原精确库保护不符的汇总尝试；最终改用各组独立进程和精确测试库，不删除安全断言。未修改冻结意图、未提交或推送整个未追踪仓库。

验收映射与原始证据（工程内 `_bmad-output/implementation-artifacts/evidence/3-4/ac-mapping.md`） · 最终验证（工程内 `_bmad-output/implementation-artifacts/evidence/3-4/final-verification.json`） · 独立审查及逐条裁决（工程内 `_bmad-output/implementation-artifacts/evidence/3-4/independent-review.json`） · 证据索引（工程内 `_bmad-output/implementation-artifacts/evidence/3-4/INDEX.md`）。同版源码/构建包与校验和见索引。真实取消页面及完整维护入口仍留3.5/4.3；前期联验勾选范围见integration-3-2-3-3.md。

用户于2026/11/19 17:45:40（北京时间）确认3.4验收通过。故事和冲刺done，实际完成按已记录的2026/11/19 14:49:41回填；45轮竞争、NFR003/005、同版源码/构建及原始校验和完整保留。
