---
title: '4.4 释放核实与管理员代登记'
type: feature
created: '2026-11-21'
status: done
implementation_started_at: '2026/11/21 11:55:03'
implementation_review_finished_at: '2026/11/21 13:25:14'
acceptance_status: accepted
actual_completed_at: '2026/11/21 13:25:14'
accepted_at: '2026/11/21 14:22:17'
route: dispatch
baseline_commit: NO_HEAD
review_loop_iteration: 1
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-4-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/integration-4-4.md'
  - '{project-root}/_bmad-output/implementation-artifacts/readiness-4-4.md'
  - '{project-root}/_bmad-output/implementation-artifacts/acceptance-4-4-context.md'
---

<frozen-after-approval reason="用户确认管理员发起，并授权条件齐即实施及审查">

## Intent

管理员核实前人任务已结束、GPU腾出，符合条件时单独代登记，受阻组员可查询处理状态和通知。

## Boundaries & Constraints

用户确认三个独立操作：管理员根据线下反馈标记待核实；保存依据及明确结论；核实通过后单独代登记。本人释放保持原规则。任务结束与GPU腾出均确认才合格；未核实拒绝代登。待核实保原预约、阻止登记开始/立即使用/领取，联系人只显示实时有效且组内公开资料，缺失待确认。

锁序GPU→相关账号→业务行，同类ID升序；锁内复查管理员、原用卡、核实版本及最新释放。保存设备、用卡、受阻预约和已有释放关联，核实人/完成时间/依据/结论。已有释放保原时刻，核实独立记录且代登0；无释放合格代登记录原使用者、代办人、依据及锁内成功时刻。不能倒填到已确认事实之前；实际待核实区间须可追溯。

释放、审计、原号回执、相关站内通知同事务；重复原号同参返回原结果、改参拒绝，旧快照提示刷新保输入。本人/代登竞争仅首次实际释放生效，一笔匹配事件；旧请求不得覆盖后继状态。仅最后障碍解除才按最新空档/原序匹配和发布真实预留通知；有效预约宽限从可交接起15分钟，封顶原结束。逾期预约不复活。未知结果保原号，切号隐藏并隔离原数据。4.5改排及服务器任务实际操作不在本条；完成review等用户验收再done。

## I/O & Edge-Case Matrix

| 初态/操作 | 预期 |
| --- | --- |
| 待核实，预约16–17 | 保时段，显示原因/实时联系人；三类开始新增用卡0 |
| 普通组员或未核实管理员代登 | 拒绝，原用卡/释放快照不变；AUTH02四分支各3轮 |
| 合格管理员16:12代登 | 原使用者/代办人/依据完整、释放16:12；相关组员通知可打开真实代登 |
| 本人16:08已释放，16:12核实 | 原释放16:08、核实16:12、代登0，宽限16:27、结束仍17点 |
| 本人释放与代登交换确认先后；重复/丢响应 | 实际释放唯一、原结果恢复、匹配事件及通知不重复 |
| 故障未解除或最新占用变动 | 不错误交接，最后障碍解除才按最新记录匹配 |
| 到原结束仍未核实 | 原因「因释放未确认而未能开始」，迟到结果不复活预约 |
| 撤角色/换号旧页/联系方式撤回/坏回执 | 拒绝越权无泄漏，实时联系人隐藏，未知不宣告成功 |

</frozen-after-approval>

## Code Map

- `backend/devices/models.py`及新迁移：核实历史、代登审计、账号绑定回执。
- `uses.py:settle_release`复用唯一释放/匹配事件；不得冒用仅本人的mutate_use。
- 新`release_verification.py`及views/urls：管理员三操作、查询，沿faults身份/锁序/原号处理。
- `starts.py`实际核实障碍区间及AC09文案；`availability/immediate/claims`复用阻碍判据。
- `notifications.py`、Notification模型/序列化：沿2.9管理员回退、无人保留事件、实时联系人，补已释放仍待核实通知及代登关联。
- `matching.py`沿release_verified_at、process_event及commit后匹配，保完整锁集。
- `frontend/src/api.js`、管理员处理组件、NotificationPanel、App：真实入口、原号恢复、会话CSRF及严格响应校验。


### 首轮审查后的接续规则（非冻结实现计划）

B02：0023原有pending=true且没有新核实历史的记录，允许在现有mark上正式接续，再verify、proxy；不能在后两步隐式造历史。新增内部origin(EXPLICIT_MARK/LEGACY_ADOPTED)和obstruction_from_at，普通标记计算边界等于实际marked_at；接续旧状态的marked_at/by记录本次真实操作，原历史起点与原标记者明确未知。旧系统既有保守计算边界沿released_at，否则start_at，不能把此边界宣称为真实原标记时间。既有4.4历史迁移为普通标记、边界原marked_at；不批量伪造管理员。页面明确显示接续登记人/时间及原历史待确认。保持原释放、预约截止和连续障碍，接续本身不释放、不建匹配事件。真实PG覆盖已释放/未释放旧初态、非管理员、两个接续竞争、同号恢复、后续核实及代登。

新增来源与计算边界元数据需兼容0025已保存的原回执JSON缺少这些字段；原号查回/重试仍可核对，不修改原业务事实，可在公共投影中补原记录的新增元数据。补最小跨迁移回执兼容断言。

R01：核实历史匹配正面结论时必须是同一标记时刻的真正后续版本，不能用更早版本关闭新的待核实区间。原已释放、同AT标记并核实、同AT再次标记时，新的pending仍须阻止登记且不能误扫逾期；以真实HTTP回归保存记录。

同时修复B01/E01：原未释放从使用开始的障碍独立存在，不能被较晚核实区间替代；晚于原15分钟登记截止才标记，仍保有效受阻预约，最后解除后再给15分钟并封顶原结束。B03：同微秒后继用稳定ID打破时间并列，旧页不能重新阻塞后继。B07/B08：历史直接展示两个结论及标记/接续人。B09：合法成功回执必须跨字段一致，mark保原释放、pending与usage一致、proxy最新合格且无pending，矛盾回执保原UUID。G01：本人先释放仍pending后，核实HTTP解除最后障碍，返回即已有唯一真实hold/allocation/notification，无显式扫描。

KEEP源码已保存并校验在`C:/Users/CHENYU~1/AppData/Local/Temp/gpu-s44-bda22cf3f2/build-loop0-keep-source.zip`（18个路径）；根已按4.3验收ZIP回滚这些路径供本轮重推。先核对ZIP与`story44-build-review.json`的路径SHA，按KEEP恢复三独立接口契约和已验证逻辑，再落本轮修复。保留所有19项原后端断言、9项浏览器和两序真实等锁，以及最新受阻通知/动态隐私回放修复，不能通过弱化断言掩盖问题。仅跑本条与改动影响的专项，根跑宽回归；所有首轮失败和中断宽回归记录保留，不停止根所有PG。

## Tasks & Acceptance

- [x] 模型/服务/迁移：三独立动作、审计幂等及本人/代办竞争。
- [x] 交接、宽限、匹配、通知真实联验，逐项epics AC4.4-01至21及integration-4-4。
- [x] 管理员页面/通知入口/原号恢复，切号隐藏及坏响应守卫。
- [x] 真实PG与Chromium矩阵、旧回归、独立审查、同版证据归档。

## Implementation Notes

Git无HEAD，基线evidence/4-3/reviewed-source.zip，不暂存全部历史或提交。不得修改4.3已验收故事/证据。新建本条隔离PG17.12端口16447（先确认未占用），TEMP/gpu-story44-current.txt保存lab；继承43工具env但独立控制/测试库。记录PID/数据目录/二进制/端口供根最终停止，禁止碰其他实例或开发库，每套独立POSTGRES_TEST_DB。代理仅跑专项，根负责宽回归/审查/性能/归档，所有原始失败保留。实现应核对正式接口契约。

## Spec Change Log

- 2026/11/21 build loop 1，B02：补0023旧待核实接续的非冻结计划和内部来源/计算边界，避免mark/verify互拒死路及伪造过去标记人/时刻。冻结意图不变。KEEP三独立动作、原号、精确时间/联系人、真实通知/审计和原19+9断言，完整源码已按18路径保留后回滚，修复后重新推导与验证。其余直接修补B01/E01、B03、B07、B08、B09、G01一并列明，低等级项不改变已拒绝/延后裁决。

## Review Triage Log

### Build 三层审查首轮（2026/11/21）

| ID | 来源 | 裁决 | 路由 | 逐条证据 |
| --- | --- | --- | --- | --- |
| B01 | blind | high | patch | starts.py 对未释放且待核实用卡跳过从使用开始的障碍，仅余较晚 marked_at；16:00预约、16:20标记时会丢失16:15之前连续障碍，扫描可错误逾期。保留原未释放区间。 |
| B02 | blind | medium | bad_spec | 已验收0023已有 pending=true 的有效旧记录可无新历史；mark拒绝已待核实，verify拒绝无历史，无法结案。原计划未覆盖迁移后旧状态接续，需保留已知障碍边界且不伪造历史标记人/时间。 |
| B03 | blind | medium | patch | 后继检测仅start_at严格大于。允许零时长实际释放后同微秒新开始，后继ID更大而start_at相同；旧页仍可能标记前记录。按时间和稳定ID顺序辨别后继。 |
| B04 | blind | false | reject | release_event_id契约明确为核实完成时已有释放；proxy路径在核实后才首次创建事件，null保持当时事实。ProxyRelease→usage的一对一释放事件可精确解析，不应回写核实当时的原释放关联。 |
| B05 | blind | maybe-false | defer | 新列表累积所有核实历史且逐行查询属实，但尚无代表性历史规模的刷新预算实测，不能据此宣称已违反性能标准；以medium未验证保留测量/分页待办。 |
| B06 | blind | maybe-false | defer | 完整锁集确实会令不同卡经共享管理员账号串行；目前无独立卡吞吐预算或超时实测，不能安全缩小锁集。以medium未验证保留逐卡锁等待测量，维持架构角色复检。 |
| B07 | blind | low | patch | 历史只显示总合格/不合格，未分别展示已保存的任务结束和GPU腾出两项；补直接展示，便于复核否定结论。 |
| B08 | blind | low | patch | 历史未展示已持久化marked_by_id；直接补标记人，便于追踪谁发起阻碍。 |
| B09 | blind | medium | patch | isReleaseCase及操作成功校验缺pending与usage字段一致、proxy最新核实合格及mark原释放不变约束；矛盾成功回执可清原号。补交叉校验和正式浏览器破坏回执测试。 |
| B10 | blind | medium | defer | 损坏缓存时仅警告且禁止新写入，须人工核对存储，缺导出/查回UI。公共readMaintenanceWrites既有4.2/4.3实现即如此，本条复用；保持安全阻断，后续提供可核对原号的恢复交互，不能静默清除。 |
| E01 | edge | high | patch | 与B01同一连续障碍丢失，独立层指出迟标记越过登记截止导致错误逾期；保留原未释放区间。 |
| G01 | verification-gap | medium | patch | 已有真实分配测试最后解除的是故障，owner-first无等待者；缺核实本身最后解除后on_commit自动发布的断言。新增无预约、有合格等待者，真实本人释放后核实HTTP返回即检查hold/allocation/notice，无显式扫描。 |
| R01 | root补核 | high | patch | history为未合格记录查找同marked_at的正面结论时未限真正后续version。同AT旧positive会错误关闭新pending，已释放用卡的预约窗口可无阻碍。限后续version并加真实HTTP等时刻再标记回归。 |

B01/E01同一根因分组，其余逐条独立保留。先补B02非冻结计划，KEEP：保留三独立操作、精确原号、双序真实等锁、19项原断言、9项浏览器、实时隐私投影、最新受阻收件人以及通知/审计事务。所有原失败证据保留，冻结意图不变。




### Build 三层复审（loop 1）

| ID | 来源 | 裁决 | 路由 | 逐条证据 |
| --- | --- | --- | --- | --- |
| L1-B01 | blind | medium | patch | list排除released且verification_version=0，管理员通过原提醒进入也找不到本人已释放且尚未标记的原用卡。纳入每卡最新用卡（含已释放），保留原历史规则，旧后继仍由锁内拒绝。 |
| L1-B02 | blind | low | reject | 已有后继的历史记录仍有表单属轻微操作误导，服务端准确STALE拒绝且保输入，不会改变占用；通常管理当前卡而非操作旧历史，为此增可操作协议/重复时序判断复杂度超过收益，暂不新增交互状态。 |
| L1-B03 | blind | false | reject | carried B04：核实完成时尚无原释放，null是当时事实；后产生的ProxyRelease→usage唯一事件可追溯，不能回填原核实事实。 |
| L1-B04 | blind | medium | patch | list仅比较两个pending副本，未和latest qualified/verified_at交叉核对，矛盾列表能显示错误控件；补一致性及浏览器反例。 |
| L1-B05 | blind | medium | patch | 成功回执不绑定本次marked_by/verified_by/proxy.actor到提交账号；错误办理人仍可能清原号。仅200各操作绑定本次实际办理人，不限制409中的他人最新状态。 |
| L1-B06 | blind | medium | patch | release缓存校验缺操作字段allowlist，添杂字段的原号记录仍会发送，INVALID_INPUT后清原号。恢复前拒绝额外字段并保留缓存，浏览器验证不发送、不清除。 |
| L1-B07 | blind | maybe-false | defer | carried B05：历史列表无上界的性能风险尚无代表性历史预算实测，沿原medium未验证待办，不重复追加。 |
| L1-B08 | blind | maybe-false | defer | carried B05同一case_data逐行读取风险，沿原medium未验证测量待办，不重复追加。 |
| L1-B09 | blind | false | reject | 有故障保住的预约在延续有效窗口中，当前已明确标记的pending仍是实际交接障碍；晚于最初15分钟不代表不影响现有有效预约。mark结束前先advance_window，已结束且只因FAULT结案的记录也不会进入USE原因missed分支。该触发不证明错误归责。 |
| L1-B10 | blind | low | patch | 初始读取与成功空列表缺文字反馈；直接补加载/无记录提示，不改变业务流。 |
| L1-E01 | edge | medium | patch | verify成功时usage.release_verified_at可为null/矛盾而原号被清；与L1-B04同一快照一致性缺口，补正/负结论对应timestamp关系。 |
| L1-G01 | verification-gap | medium | patch | 仓库没有0025历史行升级回归。根外部probe已验证pending历史原投影/边界（root-loop1-migration.log），但需永久纳入发现范围，补pending及completed行并核对升级后的预约window，避免未来错回填而测试不响。 |

本轮无新的产品歧义，直接修补上述明确实现/验证缺口。此前B01/B02/B03/B07/B08/B09/G01/R01对应26项PG、13项Chromium已通过，原13条逐条裁决及3项待办保留。

### Code review 四层逐条裁决（2026/11/21）

四层均有效返回（edge为明确空发现列表），没有失败层。以下先逐条裁决，再分组：4组patch、3项defer、5项reject；无decision-needed。

| ID | 来源 | 裁决 | 路由 | 证据 |
| --- | --- | --- | --- | --- |
| C01 | blind | medium | patch | mark前advance_window可把预约改为EXPIRED，但初始reservation_ids仅筛时段，仍含此对象；后续proxy给从未受新阻碍影响的已逾期预约者通知。关联须检查更新后的有效/真实受阻状态，补已到登记截止后才mark反例。 |
| C02 | blind | false | reject | 与L1-B09相同：有效延长窗口中当前pending本身就是实际交接障碍，不因晚于最初截止就失去关联。mark到原结束前先结案；仅FAULT结案的过期记录不满足USE原因missed分支。本触发未证明误归责。 |
| C03 | blind | false | reject | 与B04/L1-B03相同：核实完成时不存在的释放不应倒填；ProxyRelease关联usage唯一实际释放事件，完整追溯成立。 |
| C04 | blind | medium | patch | expected_released_at只查存在，数组/对象/错误时间也落STALE回执，NUL可进入JSON持久化错误。按契约先校验null或合法带时区时间，400且不写业务回执。 |
| C05 | blind | false | reject | DeviceUse.start_at是实际已确认事实，正常接口不能生成未来实际开始；now早于其值代表时钟不可信，保UUID并503正是既有回拨规则。不能将已知未来事实当普通失活并提前结案。USE_NOT_ACTIVE为通用枚举冗余不证明错误效果。 |
| C06 | blind | low | reject | 与L1-B02相同，历史表单误导轻微，锁内STALE准确拒绝且保输入；为很少操作的已结束历史增协议/双重时序判断不值得，原记录不受影响。 |
| C07 | blind | maybe-false | defer | 逐行关联查询属实，缺代表性历史规模/SQL预算下的已测坏结果；medium未验证测量项保留，不能以静态线性成本推定当前验收失败。 |
| C08 | blind | maybe-false | defer | 无限历史增长的分页风险缺规模/预算数据，medium未验证，保留有依据的历史增长测量后再定分页。 |
| C09 | blind | medium | defer | 公共readMaintenanceWrites原4.2/4.3就只告警阻断，无损坏记录导出/原号查回UI；原B10待办保留，不能为恢复而静默丢编号。 |
| C10 | blind | false | reject | 所有公开写入只有change的三条原子分支：标记未完成字段全空；核实两boolean及依据必填、actor有效、时钟>=marked；崩溃回滚新行。迁移只复制合法原边界。无受支持调用能产生所述不完整状态，手工绕过服务的无效ORM行不构成已证明产品缺陷；可选DB加固未作为本条缺陷。 |
| G02 | verification-gap | medium | patch | 新clock_uncertain聚合未在等待入口隔离验证。既有proxy回拨测试有独立本行时钟守卫、positive还写既有release_verified_at，不能证明mark/negative独立新事实保护wait。补两初态503无wait/receipt、同号在时间恢复后成功。 |
| A01 | acceptance | medium | patch | can_handoff只校boolean，mark/verify快照自身pending或未释放却可返回true，页面清原号并显示可以交接。拒绝自身已证明阻碍却称true的成功回执，false可因其他障碍成立；浏览器保原号回归。 |

### Review Findings

- [x] [Review][Patch] C01：只关联新阻碍实际影响的有效预约，避免已逾期者错误代登通知。
- [x] [Review][Patch] C04：校验expected_released_at的null/带时区时间格式，不持久化坏输入。
- [x] [Review][Patch] G02：等待入口单独验证mark和negative核实时钟下界及原号恢复。
- [x] [Review][Patch] A01：矛盾can_handoff成功回执保留原号，不显示可以交接。
- [x] [Review][Defer] C07：历史规模下关联查询预算测量（medium未验证）。
- [x] [Review][Defer] C08：历史增长、分页和展开策略（medium未验证）。
- [x] [Review][Defer] C09：既有损坏缓存安全导出/原号核对UI。

Rejected：C02当前pending确实阻碍有效延续窗口；C03不能回填核实时尚不存在释放；C05未来实际事实属于回拨保护；C06低影响且修正复杂度不合算；C10受支持原子写入不能生成无效审计状态。
明确patch均已修复并对应复跑；A01/C01/C04由原验收审查者定向复核通过，G02由原验证缺口审查者核对源码、31项日志及两份原始JSON后确认解决。C04另补Python实际允许的未配对代理时间分隔符，UTF-8检查后HTTP400且无写；仅证据输出转义失败原日志保留，重试通过。最终宽回归和压测将在同版源码围栏内执行。

## Verification

真实Django会话/CSRF、独立PG事务及正式Chromium；保存原始回执、库快照、时刻/确认顺序和截图。根逐项核对21AC、联验待办、所有矩阵均实际执行，最终运行历史后端/浏览器回归、迁移检查、构建复现、NFR003/005和旧证据SHA256，完成先review。








### 最终同版复核与交付

- 实际开工2026/11/21 11:55:03；实现/独立审查及验证完成2026/11/21 13:25:14（北京时间）。状态`review`，待用户验收，不填写actual_completed_at。
- 完整后端496项（原464全部保留，新增32），Chromium270项（完整263、原通知发布6、新核实最后障碍时效1）全部通过；另维护/故障/通知入口/迁移联验11项通过。21AC和8行矩阵逐项核对，AUTH02四分支各3轮，两种实际PG等锁确认顺序唯一释放/匹配。
- NFR003：600次，三轮P95 592.4/640.6/626.6ms，零失败/超时/不一致。NFR005：原默认扫描/失败重试/旧2秒GET链3.363413s；核实最后障碍→领取完整DOM1.432844s（从有效POST前计时，含事务/回调/轮询），均小于5s。
- 0023及0025历史迁移保事实/边界，仓库永久迁移回归通过；Django检查、无迁移漂移、Vite独立构建3文件逐字节相同。最终20路径源码围栏SHA256不变；仅根持有的16447 PG已验证PID/数据目录/二进制并清理停止，未碰其他实例。
- 独立审查37条逐项裁决、明确验收修补已解决并定向复核。历史SQL/分页/共享账号锁预算保留medium未验证测量；既有损坏缓存恢复交互继续待办。低影响历史表单提示建议及反驳保留于Rejected，不影响占用/审计正确性。
- 全部失败/中断及复跑记录保留，原因区分产品修补与测试搭建：401会话失效预期、入口时钟未对齐、非法CANCELLED夹具、ClaimHold关系访问、preserved语义断言、非法Unicode证据编码及根探针初始化。新增通知计时首轮旧快照409是正确保护，刷新快照后才进入有效计时；不改变产品或5秒标准。
- 最终验证与审查说明（工程内 `_bmad-output/implementation-artifacts/verification-4-4.md`）；总记录（工程内 `_bmad-output/implementation-artifacts/evidence/4-4/final-verification.json`）；逐条审查汇总（工程内 `_bmad-output/implementation-artifacts/evidence/4-4/review-resolution.json`）；校验清单（工程内 `_bmad-output/implementation-artifacts/evidence/4-4/checksums.json`）。Git无HEAD，沿4.3验收源码ZIP为基线，没有暂存、提交或推送。


### 用户验收关闭

2026/11/21 14:22:17（Asia/Shanghai）用户确认4.4通过，故事与冲刺done；实际完成按已存同版复审记录回填为2026/11/21 13:25:14。原1391项证据全部校验通过，原压测、默认通知3.363413s与核实通知1.432844s、首次失败与复跑均保留，不重写原证据或源码/构建包；新增验收回执及独立校验。历史测量和缓存恢复待办仍保留。
