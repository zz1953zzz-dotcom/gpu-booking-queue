# 3.1 内审修补专项证据

本目录单独保存内审修补后的专项日志和快照，不与此前重复运行累计。主会话维护故事状态、审查结论和整体回归汇总；本修补未改这些记录。

最终专项：`devices.test_waiting` **18/18 PASS，14.352 秒**，新测试库 `story31_review_951ced1b7a29`；`browser_waiting.py` **20/20 PASS，142.368 秒**，新测试库 `story31_reviewweb_0c56fa04ae5f`；Vite 8.3.8 构建通过（303 毫秒）。两库均已销毁，测试 LiveServer/Chromium 已退出。原始日志为 `backend-final.log`、`browser-final.log`，JSON 与 PNG 分别位于 backend/、browser/，修改文件 SHA256 见 `changed-source-sha256.json`。仅运行 waiting 专项，没有执行主会话负责的更广回归。

| 修补组 | 修改 | 对应专项 |
| --- | --- | --- |
| B1 | 等待时长输入拦截 Enter 默认提交及冒泡；显式确认按钮保留键盘激活 | browser `test_review_enter_in_wait_duration_cannot_submit_available_gpu_application`：先清除原 GPU 障碍，再核对 Enter 零用卡申请/用卡/等待新增，按钮 Enter 只一笔等待 |
| B2/B3 | 列表区分初始未核对、读取中、已核对、旧快照；未核对不声明当前名额，刷新失败撤下旧行 | browser `test_review_slow_initial_wait_list_and_failed_refresh_never_assert_unverified_quota` |
| B4/B5 | 缓存与跨标签页队列独立验证 UUID/设备/1–480 整数时长；损坏原文保留并警示；首次字段拒绝清理无效输入不查询幻影原请求 | browser `test_review_damaged_duration_cache_is_preserved_but_not_actionable`、`test_review_invalid_initial_cleanup_in_second_tab_creates_no_phantom_requests`；原有效未知请求及双页结案专项继续保留 |
| B9 | 不支持的方法统一 `Allow: GET, POST` | backend `test_unsupported_wait_methods_report_both_allowed_methods_without_writes` |
| B10 | 新增两名不同组员、同一 GPU 的实际 HTTP 并发测试，先观察两个独立连接都受 GPU 锁阻塞，放锁后均成功且登记序号/时间递增 | backend `test_two_distinct_members_block_on_gpu_then_both_http_joins_receive_distinct_sequences` |
| V1 | 四种占名额初态由独立显式元组驱动，避免跟随生产常量遗漏 PROCESSING | backend `test_all_four_quota_states_include_null_legacy_metadata` |
| E1 | 自动查卡更新只接纳最新读取代次的成功或失败 | browser `test_review_overlapping_auto_refresh_latest_response_and_late_old_failure`：旧先返回、新后返回，以及新先成功、旧后失败 |
| E3 | GPU→账号锁后先读目标卡/本人历史登记 Max，再采样真实服务端时间；未严格晚于历史返回带原 UUID 的临时 503 `WAIT_CLOCK_UNCERTAIN`，不写等待/终态回执。原终态先重放；页面保留 UUID/原参数与明确时钟说明，恢复后同号重试 | backend `test_clock_equal_or_backwards_retains_original_number_without_terminal_receipt` 记录 SQL/时钟先后；browser `test_review_uncertain_clock_keeps_uuid_then_restored_original_retry_succeeds` 保存相等/回拨/恢复/重放原响应 |

专项运行仍仅使用主会话提供的回环 PostgreSQL 47670；全新独立测试库由测试框架迁移及清理。没有迁移演示/开发/控制库，没有重启或停止主会话 PostgreSQL。原 16 AC、历史可空字段、原请求幂等及边界不变；没有实现容量索引/分页、bigint API 扩展或后续匹配/预留/通知/取消业务。

修补只改 `backend/devices/waiting.py`、`backend/devices/views.py`、`frontend/src/api.js`、`frontend/src/WaitPanel.vue`、`frontend/src/DeviceSearch.vue` 与两份 waiting 专项测试。既有专项中固定时钟下的逻辑后续登记改为显式递增的测试时刻，未放宽名额和顺序断言。
