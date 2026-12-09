# 3.1 实施专项验收

实施源码以 `spec-3-1-join-waiting.md` 为范围。测试实例使用主会话提供的 env.ps1，PostgreSQL 仅连接 `127.0.0.1:47670`；每套测试均新建唯一 `POSTGRES_TEST_DB`，仅在该测试库迁移并由 Django 清理。未迁移演示库、开发库或控制库，未部署或推送。

最终专项结果：后端 15/15 PASS（10.635 秒，`story31_impl_9b51266c43a3`），Chromium 14/14 PASS（101.409 秒，`story31_browser_bf0eb04e4a42`），Vite 8.3.8 构建 PASS。Python 3.14.10、Node 24.22.3、PostgreSQL 17.12；浏览器版本见各 JSON。两库均在测试结束销毁，测试创建的 LiveServer/Chromium 已退出。完整日志为 `backend-final.log`、`browser-final.log`。

复跑：加载 `%TEMP%/gpu-story31-current.txt` 所指目录下 env.ps1，指定新的唯一 `POSTGRES_TEST_DB`、证据目录 `STORY31_EVIDENCE_DIR` 后，以该环境 `$py` 执行 `backend/manage.py test devices.test_waiting --noinput -v 2`；先 `npm --prefix frontend run build`，再为浏览器套件指定另一个新测试库后执行 `frontend/tests/browser_waiting.py`。

## 16 条 AC 映射

| AC | 已验证行为 | 专项测试及原始证据 |
| --- | --- | --- |
| 01 | 打开等待选项零 POST、零新增；仅明确确认登记 | browser `test_open_is_readonly_confirm_updates_list_and_card_count` |
| 02 | 新登记目标仍为原 GPU | backend `test_confirm_preserves_gpu_duration_and_waiting_without_occupancy`；同名 browser 确认案例 |
| 03 | 1 分钟新增一条 | backend `test_duration_boundaries_and_strict_fields`；browser `test_invalid_boundaries_preserve_input_then_accept_one_minute` |
| 04 | WAITING/READY/PROCESSING/AFFECTED 四种状态含旧空元数据均占跨卡名额 | backend `test_all_four_quota_states_include_null_legacy_metadata` |
| 05 | 同账号从零名额并发两卡只成功一条 | backend `test_independent_connections_cross_gpu_and_same_uuid`、`test_real_http_cross_gpu_and_same_number_concurrency` 三轮、`test_real_http_both_gpu_confirmation_orders_preserve_one_slot` 控锁证明 A/B 各先结案一次，含独立 PostgreSQL PID、阻塞、实际 TCP HTTP 与逐轮名额数 |
| 06 | 维护先提交后放 GPU 锁时复检拒绝 | backend `test_issue_commits_before_gpu_lock_is_rechecked`；browser `test_late_maintenance_and_fault_preserve_90_and_new_attempt_gets_new_uuid` |
| 07 | 维护、故障两种拒绝均保留 90 分钟 | 上述 browser 案例的输入断言及 PNG；原参数同时保存于回执 |
| 08 | 已恢复且已提交的两笔原等待顺序不变，新笔在后 | backend `test_recovered_queue_and_cancelled_rejoin_keep_original_order`，含初态与终态快照 |
| 09 | 已取消初态允许重新登记，新登记时间更晚 | 同上 |
| 10 | 原 90 分钟完整保存 | backend 确认案例及 browser 确认案例 |
| 11 | 新状态为 WAITING | backend 确认案例及 browser 确认案例 |
| 12 | 480 分钟新增一条，兼任账号可提交 | backend 时长边界；browser `test_dual_account_can_change_duration_to_480` |
| 13 | 0 分钟零新增、输入保留 | backend 时长边界；browser 0/481/1 边界案例 |
| 14 | 481 分钟零新增、输入保留 | 同上 |
| 15 | 故障先提交后放锁拒绝并显示已登记原因 | backend GPU 锁竞态；browser 维护/故障案例 |
| 16 | 已取消旧记录保留，新序号更大 | backend 恢复/取消初态案例 |

backend/ 中 JSON 按测试名保存原参数、原回执、队列与相关业务表快照。browser/ 中 JSON、PNG 按测试名配对，包含 Chromium 版本、缓存、入队回执、当前状态与相关业务表。最终通过日志记录最终一次测试总数，不将修补前重复运行相加。

## 专项额外覆盖

- 同 UUID 并发只一条，重放成功与拒绝保持原 JSON/HTTP；异参（含字符串与数值类型差异）拒绝且无原内容。回执写入故障回滚登记。
- 丢响应后刷新、本人 GET、原号 POST、服务器无记录 404 后同号提交；确认快照和当前已取消状态分开。原号重试先查本人原回执，核对原 ID、时间和序号；损坏原参数、重试时间/序号不能清缓存。
- 单管理员、匿名、失效资格、CSRF、账号绑定、他人 UUID 与不存在 UUID 同形；账号锁等待后撤销组员资格拒绝。换号后迟到成功不能清原账号缓存或显示旧资料。
- 两个真实标签页结案联动，含第一个标签页正在身份核实和正在查询；收到跨标签页删除缓存只查询本人原回执，经过当前身份及代次校验后再接纳。
- 浏览器存储不可写时不发 POST、保留可编辑输入并可重试；自动刷新查卡失败时撤下旧结果和申请控件，保留筛选输入并允许重新查卡。
- 生效起点、结束边界、恢复边界、未来/未生效维护；普通占用、超时未释放、释放待核实和短空档允许登记。新 WAITING 实际参与现有查卡计数、立即使用优先权及续用限制。
- 登记仅新建 `DeviceWait` 与 `WaitRequest`，不新增预约、用卡、预留或通知。旧字段与非法旧重复夹具保留，不加破坏历史的部分唯一约束。

## 边界与交回

AC08/09/16 使用隔离 PostgreSQL 中已经提交的恢复/取消初态。本故事不实现真实取消、领取、匹配、分配、预留或领取通知；`integration-3-2-3-3.md`、3.5/4.3 的真实写入联验仍待后续故事。实施代理交回专项、Chromium 与构建证据后，主会话完成 accounts/devices 全回归、既有 Chromium、迁移一致性与独立审查。
