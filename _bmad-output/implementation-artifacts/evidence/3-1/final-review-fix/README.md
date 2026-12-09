# 3.1 最终内审修补专项

本目录只记录最终内审的 9 组修补及相关 waiting 专项。故事状态、ReviewFindings 和整体回归汇总由主会话维护；此前重复运行不累计。

最终专项：backend `devices.test_waiting` **21/21 PASS，15.307 秒**（`story31_finalfix_79af04e84143`）；Chromium `browser_waiting.py` **27/27 PASS，181.838 秒**（`story31_finalweb_19ab8bba7d15`）；Vite 8.3.8 构建通过（281 毫秒）。两套新库均已销毁，测试 LiveServer/Chromium 已退出。最终原始日志为 `backend-final.log`、`browser-final.log`，修改文件摘要为 `changed-source-sha256.json`。`browser-harness-before-fix.log` 仅保留新增测试最初误捕获 GET 响应及使用不存在事件方法的定位记录；修正测试后完整 27 项通过，生产源码无需为这三条测试误判改变。本轮没有执行主会话负责的更广回归。

| 问题 | 最小修补 | 原始专项证据 |
| --- | --- | --- |
| CR1 | 按 UUID 保留已核实终态，迟到原提交的网络/损坏响应不能覆盖；身份拒绝仍优先重新核对身份 | browser `test_final_other_tab_verified_terminal_wins_over_held_original_abort`（提交已入库但原 POST 被持有，第二标签页查回后中断原 POST）；`test_final_late_identity_rejection_still_rechecks_after_verified_terminal` |
| CR2 | 新输入先按已读取的配置上限校验，再生成/保存编号及准备 CSRF；明确无效 0/481 保留可编辑输入且零 CSRF/POST/缓存 | browser `test_final_invalid_first_input_never_caches_or_reaches_lost_csrf_preparation`；原 0/481/1 边界及双标签页无幻影请求专项继续覆盖 |
| CR3 | UUID 查回路径和回执比较按规范小写身份匹配；缓存键、原参数和严格重试正文保留最初大小写 | browser `test_final_uppercase_uuid_lost_commit_queries_canonical_path_retries_raw_payload` |
| CR4 | 既有 GET waits 增加集中配置 `application_max_duration_minutes`；新表单动态提示/校验，历史列表、已受理原请求/回执不按当前上限裁掉。超当前上限且未查回的旧未知请求保留原编号并可继续查询，不自动发无效 POST | backend `test_configured_limit_metadata_and_immutable_receipt_after_reduction`；browser `test_final_configured_limits_and_historical_receipt_after_reduction`：600→120，旧 600 查回/重试与新 120/121 边界 |
| CR5 | 当前有效组员本人原回执只读快速重放，不等待 GPU；新登记保持 GPU→账号锁和第二次原回执检查 | backend `test_committed_receipt_replays_and_queries_without_waiting_for_gpu_lock`：持有 GPU 锁期间实际 HTTP 查询/同参重放/异参拒绝均返回；撤销角色不能重放 |
| CR9 | 时长字段错误段使用 useId 衍生 ID，并由输入 aria-describedby 关联 | browser 原边界及 CR2 专项断言 |
| CR10 | 恢复区原故障拒绝同样显示「恢复时间待确认」 | browser `test_final_lost_fault_refusal_recovery_preserves_unknown_recovery_message`：丢故障拒绝响应、刷新、本人原查询及原号重试 |
| CR11 | 补齐旧空元数据等待的真实消费链验证，不改旧数据 | browser `test_final_null_legacy_wait_renders_pending_metadata_and_occupied_quota`：duration/registered_at/sequence/requestID 为空，页面占名额且显示待确认，快照不变 |
| CR13 | 锁内同一目标 GPU 或本人历史的聚合同时取 Max registered_at、Max sequence；新序号大于两者历史，不承诺连续或当前队列位置 | backend `test_cancelled_cross_card_history_and_target_history_both_bound_new_sequence`：取消 A9→空 B10，随后目标卡历史 30→31，旧记录不变 |

技术契约仅对上述 GET 上限元数据、UUID、本人终态快速重放及序号含义作对应澄清。没有增加索引、分页、全局序号锁、bigint API 或后续匹配/预留/通知/取消业务。原 16 条 AC 与上一轮修补继续由 waiting 套件覆盖。

只使用主会话提供的回环 PostgreSQL 47670 与全新唯一测试库；测试库由 Django 创建、迁移并销毁，没有迁移演示/开发/控制库，没有操作主会话 PostgreSQL 进程。backend/ 存 JSON 快照，browser/ 存 JSON/PNG；最终通过日志按完整套件本轮最终一次计数。
