# 3.2 验收映射

全部用例位于 `backend/devices/test_matching.py`；最终全量日志逐项列出实际执行，专项原始快照按测试名归档。以下映射只认本故事范围，AC09的真实预留归属不提前完成。

| AC | 实际覆盖用例及断言 |
| --- | --- |
| 01 | `test_ac01_actual_recheck_gap_1530_to_1600`：预约边界；`test_ac08_active_maintenance_truncates_proposed_and_recovered_do_not`：生效维护边界；`test_valid_hold_processing_expiry_and_future_use_truncate_gap`：有效预留/用卡边界。起点15:30、下一有效安排截断当前连续空档。 |
| 02 | `test_ac02_ac13_full_duration_and_window_inclusive_boundary`：10+20恰好30通过，差1微秒不通过。 |
| 03 | `test_ac03_ac04_ac05_ac14_skip_and_restore_original_priority`：60分钟跳过90，选30。 |
| 04 | 同上：前后完整等待行快照逐字段相等，登记时间不变。 |
| 05 | 同上：下轮100分钟重新选原90。 |
| 06 | `test_ac06_stable_registration_sequence_and_id_order`：同登记时间选108，再以ID稳定打破同序号平局；更早时间优先。 |
| 07 | `test_ac07_unreleased_estimate_verification_fault_and_current_maintenance_block`：未释放、只有预计结束、释放待核实、故障和当前维护均无候选。 |
| 08 | `test_ac08_active_maintenance_truncates_proposed_and_recovered_do_not`：拟维护不截断，已恢复事项不占空档。 |
| 09 | `test_ac09_real_immediate_api_qualified_prior_wait_rejects_without_new_use`、`test_real_join_release_and_immediate_share_persisted_candidates`及`browser_matching.py`：真实入队90/50→释放→立即30拒绝，同次持久交接关联原申请和候选50，原90保序，无新用卡/预留/通知。**真实预留归属由3.3联验，保持未完成。** |
| 10 | `test_ac10_ac11_ac12_ac15_configured_10_to_12_to_10`：窗口12、申请30遇41跳过。 |
| 11 | 同上：前后完整行相等，时间不变。 |
| 12 | 同上：42恰好可容纳，恢复窗口10后原边界通过。 |
| 13 | `test_ac02_ac13_full_duration_and_window_inclusive_boundary`：窗口10、申请25遇30拒绝。 |
| 14 | `test_ac03_ac04_ac05_ac14_skip_and_restore_original_priority`：前后序号不变。 |
| 15 | `test_ac10_ac11_ac12_ac15_configured_10_to_12_to_10`：短空档跳过后序号不变。 |

2.5真实取消使用 `test_real_cancel_api_commits_before_matching_and_replays_original_result`；受阻→补齐原事件→恢复重查使用 `test_blocked_cancel_scan_reconstructs_original_event_and_retries_after_recovery`。原取消回执、原时间和唯一事件保持；交接快照不是占用。

额外回归覆盖同事件并发、等GPU/账号/业务/快照锁、跨过时间边界、逐卡失败隔离、常驻命令第二轮、真实进程提交后退出及重启补扫。`test_registered_duration_survives_lower_new_join_limit_across_all_matching_paths` 按用户决定验证旧240→新上限120、250/249边界、普通/立即/补扫一致、新121拒绝及旧原号重放不变。

10→12→10验证本故事空档比较，完整接手演练、真实预留/通知、首次可见截止、失败回滚与NFR-005仍随3.3联验；本人跨卡领取复检随3.4。本轮不生成这些尚未实现的业务记录。
