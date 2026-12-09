> **当前口径（2026-12-08）**：以[当前提交状态](当前提交状态.md)为准。教师取消实验 B，自主变更只保留为交付工程过程；NFR-004 按运行复现验收；实验 A 代理完成、真人未执行，SM-01/SM-02 真人均为 0。24 故事已完成，历史原计划未记录不判延期。原日期测试、指标与证据不改写。[本轮 BMAD 角色协作过程](BMAD修订过程/README.md)记录真实交办与核对。

## 自主交付工程变更状态（2026-12-07）

**小组自主工程变更：已完成。** 案例为小组提出的“增加离线课程材料导航页”，已完成事前FR/NFR/ADR/故事影响分析、工作量估算、方案取舍、用户批准、实施及验证。当前工作流程不以取得教师回复为前提。

本案例如实按小组自主提出的真实需求展示；不宣称教师下发或批准，也不倒填原冲刺日期。讲义原有要求与本次实际执行来源分别保留，完成状态仅指本次自主变更实验。历史UI改版与组内模拟继续作为独立材料。实验A仍按实际代理执行及人员条件单独记录。

## 本轮实际复跑（2026-12-02）

已执行 56 项后端快速回归、95 个浏览器检查、领取窗口改参和角色演练，均通过。原始日志、截图及首次启动失败后重试记录位于工程 `tests/evidence/live-recheck-20261202/`。此前 546 项完整回归继续按原跑次引用。真人目标的状态见验收表，需求变更按项目复盘中的实际案例来源核对。




> 2026-12-07 经用户确认，DEC-062 将 NFR-004 调整为“可维护性与运行复现”。不再要求未参与开发的真人、60 分钟计时或额外换一台电脑。改参 10→12→10 及 41/42 分钟边界仍保留为工程回归证据；SM-01、SM-02 和实验 A 的人员条件不随本次调整改变。原始日志、历史评审及日期快照维持原文，当前 NFR-004 以本次修订为准。

## 当前验收进度（2026-12-02 修订）

材料已提供，课程整体验收仍待完成。六位同学的查卡判断、真人维护演练和实验 A 真人操作条件尚待执行。需求变更部分按实际反馈和独立模拟分别定位证据。原有 86 秒等数据为脚本演练结果。

执行步骤及待填表见工程 docs/acceptance-records/。课程逐项状态见工程 docs/课程十项核对.md。测试、性能和演示结果按各自原日期引用。本轮实际复跑结果见本页新增记录。当前提交截止、现场负责人和验收时间由团队填写，原历史计划日期缺口保留说明。

## 12 月 2 日交付复核

12 月 1 日 23:33:41 至 12 月 2 日 00:01:27（北京时间），从发布的源码包解压后运行完整入口，546 项后端用例全部通过（1,534.021 秒），真实 Chromium 的 95 个检查点全部通过（53.448 秒）。前端构建和请求恢复检查通过，临时测试库已移除。 [完整结果](../tests/evidence/course-quality/full/result.json) · [浏览器回执](../tests/evidence/course-quality/full/browser/run.json)

本机已预装依赖。使用全新浏览器配置、禁用缓存并只允许同一回环地址，分别通过 Vite 预览和 Caddy 2.11.9 / Uvicorn 0.54.0 发布真实登录和查卡，均返回 6 张 GPU 和本地字体，外部请求为 0。 [本机发布](../tests/evidence/course-quality/offline-caddy.json) · [配置复跑](../tests/evidence/course-quality/claim-config.json)

NFR-004 已增加直接读取当前工程配置的现场入口。本机已有 [技术实测回执](../tests/evidence/handoff-rehearsal/result.json)，包含错误值拦截、三次实际分配、旧通知不变及用时。DEC-062 后，此入口作为可选配置回归工具；NFR-004 不再核对真人资格或 60 分钟。

## 需求覆盖

30 条 FR 均可顺着 ADR、故事、测试方法和通过日志核对。NFR-001、002、003、005 的原有实测随包保存。NFR-004 的 10→12→10 物理配置新进程复跑记录在 [本轮结果](../tests/evidence/submission-config/result.json)；Codex 另从新目录实操，接手入口计时 86.00 秒。[六个角色、维护和接手回执](../tests/evidence/student-simulation/README.md)。原记录中的历史版本说法以对应日期为准。

> 历史材料（截至 2026-11-21）。本版 V2 的 SQL、视频、Git 和实跑状态请以根目录 README、DELIVERY-MISSING.md 及 docs/v2-validation.json 为准。以下保留原验收口径，历史性能与浏览器数字不冒充本轮重测。

# 最终需求与证据索引

审计日期：2026/11/21，Asia/Shanghai。全部24故事、4史诗已获用户验收关闭；课程提交仍有缺口，见[验收范围说明](验收范围说明.md)。此表给每条FR提供一个已通过的代表性见证，完整边界继续看对应故事卡、测试模块和原验收表，不能以代表用例代替全部断言。ADR列是实现机制关联，需求语义以PRD为准。最终同版源包及构建哈希见[最终验证](../_bmad-output/implementation-artifacts/evidence/4-5/final-verification.json)。

## 30项FR

| 需求 | 架构机制 | 故事 | 实际通过测试ID | 代码与原始运行 |
|---|---|---|---|---|
| FR-001 查询与时段校验 | ADR-001 | [1.3](../_bmad-output/implementation-artifacts/spec-1-3-device-search.md) | `devices.test_search.DeviceSearchTests.test_scheduled_crosses_year` | [源测试](../backend/devices/test_search.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-002 显存筛选与设备资料异常 | ADR-001 | [1.3](../_bmad-output/implementation-artifacts/spec-1-3-device-search.md) | `devices.test_search.DeviceSearchTests.test_decimal_minimum_and_missing_memory` | [源测试](../backend/devices/test_search.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-003 查询冲突及展示优先级 | ADR-001 | [1.4](../_bmad-output/implementation-artifacts/spec-1-4-device-search-risks.md) | `devices.test_availability.DeviceAvailabilityTests.test_status_priority_preserves_all_match_ids_and_reasons` | [源测试](../backend/devices/test_availability.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-004 预计结束、释放与设备风险 | ADR-001 | [1.4](../_bmad-output/implementation-artifacts/spec-1-4-device-search-risks.md) | `devices.test_availability.DeviceAvailabilityTests.test_database_rejects_estimates_without_update_timestamp` | [源测试](../backend/devices/test_availability.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-005 失败恢复与申请衔接 | ADR-001 | [2.1](../_bmad-output/implementation-artifacts/spec-2-1-application-handoff.md) | `devices.test_application.DeviceApplicationTests.test_scheduled_recheck_preserves_offset_and_cross_year_end` | [源测试](../backend/devices/test_application.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-006 申请校验与冲突复检 | ADR-002 | [2.2](../_bmad-output/implementation-artifacts/spec-2-2-confirm-scheduled-reservation.md) | `devices.test_reservations.ScheduledReservationTests.test_30_live_http_races_preserve_order_and_refresh` | [源测试](../backend/devices/test_reservations.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-007 提前确认与立即开始 | ADR-002 | [2.3](../_bmad-output/implementation-artifacts/spec-2-3-start-immediate-use.md) | `devices.test_immediate.ImmediateUseTests.test_handoff_ignores_estimates_and_respects_contact_visibility` | [源测试](../backend/devices/test_immediate.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-008 修改预约或换卡 | ADR-002 | [2.4](../_bmad-output/implementation-artifacts/spec-2-4-change-reservation.md) | `devices.test_reservation_change.ReservationChangeTests.test_conflicts_include_target_and_own_intersections_and_keep_live_record` | [源测试](../backend/devices/test_reservation_change.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-009 取消预约 | ADR-002 | [2.5](../_bmad-output/implementation-artifacts/spec-2-5-cancel-reservation.md) | `devices.test_cancellations.ReservationCancellationTests.test_cancel_wins_and_match_is_visible_only_after_commit` | [源测试](../backend/devices/test_cancellations.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-010 登记开始与宽限期 | ADR-003 | [2.6](../_bmad-output/implementation-artifacts/spec-2-6-register-start.md) | `devices.test_starts.ReservationStartTests.test_scan_deadline_and_post_expiry_obstruction` | [源测试](../backend/devices/test_starts.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-011 填写或更新预计结束 | ADR-002 | [2.7](../_bmad-output/implementation-artifacts/spec-2-7-estimate-and-release.md) | `devices.test_uses.DeviceUseTests.test_estimate_empty_updated_and_cleared_preserves_period_and_quota` | [源测试](../backend/devices/test_uses.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-012 申请续用 | ADR-002 | [2.8](../_bmad-output/implementation-artifacts/spec-2-8-extend-use.md) | `devices.test_extensions.ExtensionTests.test_original_reservation_duration_and_cumulative_limit` | [源测试](../backend/devices/test_extensions.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-013 本人登记释放 | ADR-002 | [2.7](../_bmad-output/implementation-artifacts/spec-2-7-estimate-and-release.md) | `devices.test_uses.DeviceUseTests.test_concurrent_release_replays_single_result_on_independent_connections` | [源测试](../backend/devices/test_uses.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-014 到期未释放与提醒 | ADR-003 | [2.9](../_bmad-output/implementation-artifacts/spec-2-9-overdue-reminders.md) | `devices.test_notifications.NotificationTests.test_ac01_02_10_end_boundary_preserves_use_and_exact_message` | [源测试](../backend/devices/test_notifications.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-015 主动入队与名额校验 | ADR-002 | [3.1](../_bmad-output/implementation-artifacts/spec-3-1-join-waiting.md) | `devices.test_waiting.WaitingTests.test_all_four_quota_states_include_null_legacy_metadata` | [源测试](../backend/devices/test_waiting.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-016 可交接空档与匹配顺序 | ADR-002 | [3.2](../_bmad-output/implementation-artifacts/spec-3-2-gap-matching.md) | `devices.test_matching.GapMatchingTests.test_ac01_actual_recheck_gap_1530_to_1600` | [源测试](../backend/devices/test_matching.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-017 预留与站内领取通知 | ADR-003 | [3.3](../_bmad-output/implementation-artifacts/spec-3-3-claim-publication.md) | `devices.test_claim_publication.ClaimPublicationTests.test_ac20_no_notification_at_six_seconds_is_failure_with_original_readiness_fact` | [源测试](../backend/devices/test_claim_publication.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-018 领取复检与登记开始 | ADR-002 | [3.4](../_bmad-output/implementation-artifacts/spec-3-4-claim-confirmation.md) | `devices.test_claims.ClaimTests.test_ac03_04_11_12_http_unique_use_idempotence_and_readonly_original_result` | [源测试](../backend/devices/test_claims.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/root-final-backend-claims.log) |
| FR-019 取消等待与并发处理 | ADR-002 | [3.5](../_bmad-output/implementation-artifacts/spec-3-5-cancel-wait-and-timeouts.md) | `devices.test_wait_cancellations.WaitCancellationHTTPRaces.test_cons02_real_http_forty_five_rounds_observe_independent_pg_lock_wait` | [源测试](../backend/devices/test_wait_cancellations.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-020 未领取与领取处理超时 | ADR-003 | [3.5](../_bmad-output/implementation-artifacts/spec-3-5-cancel-wait-and-timeouts.md) | `devices.test_wait_cancellations.WaitCancellationTests.test_generic_and_cancel_sources_remain_distinct_after_successor_timeouts` | [源测试](../backend/devices/test_wait_cancellations.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-021 维护或故障影响及保序恢复 | ADR-003 | [4.3](../_bmad-output/implementation-artifacts/spec-4-3-fault-maintenance-recovery.md) | `devices.test_fault_recovery.FaultRecoveryTests.test_ac04_07_20_21_maintenance_with_ready_allocation_at_1600` | [源测试](../backend/devices/test_fault_recovery.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-022 设备基础资料登记与补填 | ADR-005 | [1.2](../_bmad-output/implementation-artifacts/spec-1-2-device-registration.md) | `devices.tests.DeviceApiTests.test_admin_writes_require_csrf_header` | [源测试](../backend/devices/tests.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-023 计划维护影响预览 | ADR-001 | [4.1](../_bmad-output/implementation-artifacts/spec-4-1-maintenance-preview.md) | `devices.test_maintenance_preview.MaintenancePreviewTests.test_confirmed_use_overlap_survives_earlier_estimated_end` | [源测试](../backend/devices/test_maintenance_preview.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-024 计划维护协调与生效 | ADR-002 | [4.2](../_bmad-output/implementation-artifacts/spec-4-2-maintenance-coordination.md) | `devices.test_maintenance.MaintenanceCoordinationTests.test_ac06_13_14_atomic_success_keeps_original_id_and_confirmation_snapshot` | [源测试](../backend/devices/test_maintenance.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-025 登记故障与恢复 | ADR-003 | [4.3](../_bmad-output/implementation-artifacts/spec-4-3-fault-maintenance-recovery.md) | `devices.test_fault_recovery.FaultRecoveryTests.test_ac01_02_13_14_15_real_report_original_use_future_booking_and_private_notification` | [源测试](../backend/devices/test_fault_recovery.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-026 释放待核实与代登记 | ADR-005 | [4.4](../_bmad-output/implementation-artifacts/spec-4-4-release-verification.md) | `devices.test_release_verification.ReleaseVerificationTests.test_ac04_14_15_auth02_four_branches_three_rounds_preserve_use_and_release` | [源测试](../backend/devices/test_release_verification.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-027 调整他人安排与回避 | ADR-002 | [4.5](../_bmad-output/implementation-artifacts/spec-4-5-arrangement-coordination.md) | `devices.test_coordination.ArrangementCoordinationTests.test_ac07_actual_transfer_and_lock_time_recusal` | [源测试](../backend/devices/test_coordination.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/root-final-backend-arrangement-coordination.log) |
| FR-028 预配置账号、登录与权限 | ADR-005 | [1.1](../_bmad-output/implementation-artifacts/spec-1-1-preconfigured-login.md) | `accounts.tests.AuthTests.test_member_login_and_current_account` | [源测试](../backend/accounts/tests.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |
| FR-029 查询原请求和同请求重试 | ADR-004 | [2.10](../_bmad-output/implementation-artifacts/spec-2-10-request-recovery.md) | `devices.test_recovery.ApplicationRecoveryTests.test_read_is_readonly_retry_requires_owner_csrf_binding_and_exact_parameters` | [源测试](../backend/devices/test_recovery.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/root-final-backend-recovery.log) |
| FR-030 非领取类站内通知 | ADR-003 | [2.9](../_bmad-output/implementation-artifacts/spec-2-9-overdue-reminders.md) | `devices.test_notifications.NotificationTests.test_ac03_04_11_blocked_reservation_and_admin_keep_original_records` | [源测试](../backend/devices/test_notifications.py) · [实跑日志](../_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log) |

## 5项NFR

| 项目 | 当前结论 | 可核对证据 | 尚缺 |
|---|---|---|---|
| NFR-001 并发一致性 | 有实测证据 | [2.2原30轮](../_bmad-output/implementation-artifacts/evidence/2-2-concurrency.json)；最终套件 `devices.test_reservations.ScheduledReservationTests.test_30_live_http_races_preserve_order_and_refresh`；[真实HTTP45轮](../_bmad-output/implementation-artifacts/evidence/4-5/be-3fa9c7a33c/remaining/story-35/test_cons02_real_http_forty_five_rounds_observe_independent_pg_lock_wait.json)；[最终546项](../_bmad-output/implementation-artifacts/evidence/4-5/root-final-backend.json)包含截止、维护、原号幂等与双序竞争 | 原跑次保留源码 SHA；提交包提供双分支 Git 和文件清单 |
| NFR-002 权限与归属 | 有实测证据 | [AUTH02四分支三轮](../_bmad-output/implementation-artifacts/evidence/4-5/be-3fa9c7a33c/remaining/story-44/test_ac04_14_15_auth02_four_branches_three_rounds_preserve_use_and_release.json)；[核实及已有释放三轮](../_bmad-output/implementation-artifacts/evidence/4-5/be-3fa9c7a33c/remaining/story-44/test_auth02_qualified_and_previous_release_three_independent_initial_states_each.json)；修改/取消、会话/CSRF及角色撤回见同版完整后端日志 | 目标评审机演示记录待补 |
| NFR-003 查询性能 | 最终复跑达标；首轮失败保留 | [600次逐请求](../_bmad-output/implementation-artifacts/evidence/4-5/root-final-risk-load/browser-load.json)，3轮P95=818.1/567.9/655.7ms，最终失败/超时/不符均0；[首轮失败](../_bmad-output/implementation-artifacts/evidence/4-5/first-load-attempt/root-final-risk-load/browser-load.json)、[诊断脚本失败](../_bmad-output/implementation-artifacts/evidence/4-5/diagnostic-load-attempt/root-final-risk-load.log)均保留；原单次无响应底层原因未证实 | 不能把首轮写成全过；评审机另测 |
| NFR-004 可维护性与运行复现 | 按修订口径已有本机运行证据 | [2026-12-02 本机实测摘要](../tests/evidence/live-recheck-20261202/summary.json)、[浏览器逐项回执](../tests/evidence/live-recheck-20261202/quick/browser/run.json)及同目录日志、截图；覆盖启动、登录、查卡、预约和刷新核对 | DEC-062 取消未参与开发者、60 分钟及额外机器门槛；原脚本耗时仍为脚本结果 |
| NFR-005 通知可见时效 | 有最终端到端实测证据 | [默认发布](../_bmad-output/implementation-artifacts/evidence/4-5/root-final-publication/test_daemon_retry_with_old_two_second_snapshot_in_flight_completes_dom_under_five_seconds.json) 3.514423s；[最后核实障碍](../_bmad-output/implementation-artifacts/evidence/4-5/root-final-verification-publication/nfr005-verification.json) 1.451142s；含原事件、分配、通知和完整DOM时间线 | 目标评审机演示记录待补 |

## 以前留下的联验

[3.2/3.3联验清单](../_bmad-output/implementation-artifacts/integration-3-2-3-3.md)与[4.4联验清单](../_bmad-output/implementation-artifacts/integration-4-4.md)已同步当前验收状态。2.3立即使用、2.5取消、2.7释放、2.8续用到真实匹配/预留/通知/领取，2.6取消与开始两序，以及3.4/3.5领取取消竞争、4.2/4.3维护故障到点与恢复、2.9→4.4原管理员提醒核实代登记均有真实接口和PG证据。4.5最终11项跨故事联验见[汇总](../_bmad-output/implementation-artifacts/evidence/4-5/root-final-focused.json)及同目录root-post-*-join.log。NFR-004 按 DEC-062 运行复现口径已有技术证据；尚未完成的是 SM-01、SM-02 的真人场次及实验 A 真人条件，不再将 NFR-004 列为真人门槛。

PRD §4的SM-01还要求6位未参与设计同学作判断/耗时/求助测量；自动DOM正确不代替这项使用者实验。SM-02同样未有真人记录。规划文档中旧“待实测”保留为当时记录，当前结果以本表和新增PRD核对说明为准。
