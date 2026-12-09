# 3.5 验收映射

原22条AC完整保留于verification-3-5.md。表内后端用例都在backend/devices/test_wait_cancellations.py，最终实测以final-verification.json所列日志和版本为准。

| AC | 主覆盖用例 |
| --- | --- |
| AC-3.5-01 | `test_four_states_ac01_12_13_and_legacy_metadata_cancel` |
| AC-3.5-02 | `test_expiry_exact_boundary_ac02_03_14_15_16_preserves_join_receipt` |
| AC-3.5-03 | `test_expiry_exact_boundary_ac02_03_14_15_16_preserves_join_receipt` |
| AC-3.5-04 | `test_processing_bound_ac04_to06_17_to21_and_late_result_isolation` |
| AC-3.5-05 | `test_processing_bound_ac04_to06_17_to21_and_late_result_isolation` |
| AC-3.5-06 | `test_processing_bound_ac04_to06_17_to21_and_late_result_isolation` |
| AC-3.5-07 | `test_maintenance_wins_ac07_22_and_old_timeout_keeps_original_reason_and_affected`（实际 MAINTENANCE；另有真实扫描进程探针） |
| AC-3.5-08 | `test_claim_first_feedback_ac08_09_and_ready_snapshot_can_cancel_processing` |
| AC-3.5-09 | `test_claim_first_feedback_ac08_09_and_ready_snapshot_can_cancel_processing` |
| AC-3.5-10 | `test_cons02_real_http_forty_five_rounds_observe_independent_pg_lock_wait` |
| AC-3.5-11 | `test_cons02_real_http_forty_five_rounds_observe_independent_pg_lock_wait` |
| AC-3.5-12 | `test_four_states_ac01_12_13_and_legacy_metadata_cancel` |
| AC-3.5-13 | `test_four_states_ac01_12_13_and_legacy_metadata_cancel` |
| AC-3.5-14 | `test_expiry_exact_boundary_ac02_03_14_15_16_preserves_join_receipt` |
| AC-3.5-15 | `test_expiry_exact_boundary_ac02_03_14_15_16_preserves_join_receipt` |
| AC-3.5-16 | `test_expiry_exact_boundary_ac02_03_14_15_16_preserves_join_receipt` |
| AC-3.5-17 | `test_processing_bound_ac04_to06_17_to21_and_late_result_isolation` |
| AC-3.5-18 | `test_processing_bound_ac04_to06_17_to21_and_late_result_isolation` |
| AC-3.5-19 | `test_processing_bound_ac04_to06_17_to21_and_late_result_isolation` |
| AC-3.5-20 | `test_processing_bound_ac04_to06_17_to21_and_late_result_isolation` |
| AC-3.5-21 | `test_processing_bound_ac04_to06_17_to21_and_late_result_isolation` |
| AC-3.5-22 | `test_maintenance_wins_ac07_22_and_old_timeout_keeps_original_reason_and_affected`；FAULT 独立用例保留 |

CONS-02另以真实HTTP、独立cookie/CSRF、不同PG连接及Barrier起跑，观察实际Lock等待；领取先/取消先/PROCESSING后取消先各15轮，原分配的use为1或0，原hold/名额、原序后继及回执均对齐。原3.4仅共享服务的45轮保留，不冒充本轮HTTP证据。

附加：本人/他人、member/兼任/仅admin、缺CSRF/换号、空历史元数据、同号改参/并发、新号重复、旧分配/新分配/新wait隔离、原加入回执和通知不变、无预留取消不重置交接原点、generic与取消来源并存、逐卡扫描忙/失败及真实进程重启补扫。页面新增取消与独立原请求恢复，既有原领取缓存保持独立。
