# 最终20AC与联验映射

最终执行依据为final-verification.json和root-reviewed-*日志：331后端、134 Chromium；下方实施过程记录保留各次历史结果，末次修补/最终日志优先。

# 3.3 实施代理验收映射

本文件按epics中AC-3.3-01至20的原编号精确映射，记录实施专项；最终全量、独立审查和物理配置进程复跑由根会话补齐。所有运行使用全新独立PostgreSQL测试库，不迁移业务库，不部署或推送。

## 稳定版结果

- `implementation-stable-tests.log`：52/52（38个保留/升级的3.2专项，14个新增3.3专项；其后原回执/时钟/AC20补充见`publication-final.log`的17例复跑），包含独立连接、真实HTTP、真实进程退出后重启补扫。
- `browser-stable.log`：2/2真实Chromium；`browser-matching-upgraded.log`：1/1升级后的既有3.2浏览器流程。
- Django check通过，`makemigrations --check --dry-run`无变更，`npm --prefix frontend run build`通过。
- 主浏览器原始JSON/截图：`browser-stable/test_real_join_release_notification_failure_retry_and_two_second_poll_complete_under_five_seconds.{json,png}`。
- NFR005稳定版实测3.632428800003254秒，从锁内实际释放时间采样到GPU、分配入口、截止全部可见，包含首次通知写入确定失败、原事件补扫重试以及2秒列表响应。JSON含原加入/释放回执、业务表、发布时间/截止、Python单调时间、浏览器performance时间；首次复跑为4.062061899996479秒，保留在`browser-first/`。
- 5秒边界与6秒不达标另有业务时间专项；浏览器JSON的`threshold_checks`仅是阈值判定示例，不冒充实际恰好5秒的浏览器测量。真实维护/核实写入尚属4.3/4.4，当前采用已提交等效初态。

## 20AC映射（按epics原编号）

下列P测试均在`backend/devices/test_claim_publication.py`，G测试在`test_matching.py`，B测试在`frontend/tests/browser_claim_publication.py`。完整方法名和运行结果见稳定版日志，业务表逐例快照见`publication-stable/`和`matching-stable/`。

| AC | 核验重点 | 已运行覆盖 |
| --- | --- | --- |
| 01 | 15:00首次可见，10分钟截止15:10 | P `atomic_publication_10_minute...` |
| 02 | 同一分配的可见通知数为1 | P `atomic_publication_10_minute...`、`notification_failure_rolls_back...` |
| 03 | 待领取预留冲突实际区间15:40–16:00 | P `actual_overlap_is_consistent_for_search_and_scheduled_application` |
| 04 | 通知确定失败后有效预留为0 | P `notification_failure_rolls_back_and_retry_scan_share_one_publication` |
| 05 | 失败后原等待占用名额不变 | 同04：失败后完整等待记录字典相等（WAITING占名额），未执行结案 |
| 06 | 丢响应重试查回原分配编号 | P `atomic_publication_10_minute...`；G `real_process_exit_after_api_commit...` |
| 07 | 同释放事件失败后并发即时重试/补扫，唯一有效预留 | P `notification_failure_rolls_back...`，独立连接Barrier竞争 |
| 08 | 15:02可交接，15:02:05可见，判达标 | P `last_actual_issue_recovery_is_persisted_instead_of_first_scan_time`；B另以真实DOM3.632秒验证包含重试与渲染 |
| 09 | 12分钟新窗口15:00→15:12 | P `new_windows_10_to_12_to_10...`，同时覆盖41/42空档与旧截止不变 |
| 10 | 本人列表GPU ID等于目标GPU | P `atomic_publication_10_minute...`列表分配ID/设备；B `real_join_release_notification_failure...`真实GPU字段 |
| 11 | 本人领取入口指向本次分配编号 | P `atomic_publication_10_minute...`详情；B `real_join_release_notification_failure...`精确链接及对应详情 |
| 12 | 同一分配的有效预留数为1 | P `atomic_publication_10_minute...`、`notification_failure_rolls_back...` |
| 13 | 同一分配关联等待为READY | 同12；G `registered_duration_survives_lower_new_join_limit...` |
| 14 | 通知失败后原登记时间不变 | P `notification_failure_rolls_back...`失败前后完整等待记录字典相等 |
| 15 | 通知失败后原序号不变 | 同14 |
| 16 | 丢响应重试后首次可见时间不变 | P `atomic_publication_10_minute...`完整原结果重放相等；G `event_is_one_retryable_publication...` |
| 17 | 丢响应重试后领取截止不变 | 同16；P `expired_old_hold_does_not_prevent_new_round...` |
| 18 | 同释放事件并发即时重试/补扫，唯一可见领取通知 | 同07；P `pending_immediate_candidate_links_other_source_publication...`另覆盖交叉来源 |
| 19 | 15:02可交接，15:02:06可见，判未达标 | P `actual_last_obstacle_fact_and_retry_elapsed_not_shifted_by_future_cancel`；`original_readiness_includes_failed_retry...`防无关取消推迟起点 |
| 20 | 已可交接但通知未生成，判未达标 | P `ac20_no_notification_at_six_seconds_is_failure_with_original_readiness_fact`，15:00释放/15:02障碍结束，+6及+7秒真实扫描持续写失败，分配/通知/预留均0，原等待完整保留，起点仍为持久DeviceIssue.end_at，按真实计数及elapsed判未达标 |

补充回归：时钟回拨阻止分配/新立即、提前预约允许；成员资格变化保原序跳过，恢复后重新参与；失效成员不永久阻止新立即；旧过期预留不阻止新轮，旧来源永久原结果；慢通知最终时间复检；读取一致快照；慢GET不被轮询永久淘汰；损坏详情、旧账号迟到响应和读取失败隐藏旧资格。

## 3.2旧断言的阶段替换

| 原断言/场景 | 3.3后的合法断言 |
| --- | --- |
| 生产事件/补扫始终`allocated:false`、零预留/通知、全部WAITING | 合格者产生一组真实分配/预留/领取通知，当前READY；原登记元数据和原回执不变 |
| 同事件每次刷新增加尝试次数并替换候选 | 已发布来源永久重放同结果，首次可见、窗口和截止不变；未发布来源仍重新取时 |
| 标记等待CLOSED后直接选下一位 | 使用3.5后续流程的“已提交等效初态”同时关闭fixture预留及active分配；不声称实现3.5写入 |
| 发布后新立即仍返回WAITING_PRIORITY并另建来源 | 已有真实有效预留直接HOLD_OVERLAP；在立即拒绝元数据先提交的交叉来源场景仍关联原分配 |
| 时间晚于收到时刻的新等待被忽略后新立即成功 | 已确认登记时间在服务端未来，按用户时钟决定暂停分配及新立即，原等待保留 |
| 通用快照保留ID但无分配 | 通用快照保留ID并反映当前分配；历史来源保持原分配，不被新轮覆盖 |
| 原登记时长240、当前新入队上限120 | 纯选择器249跳过/250通过；实际发布仍完整保留240及原回执，不按120截短 |

纯`select_candidate`空档/顺序/配置/元数据测试仍保持选择阶段断言，没有为旧断言关闭生产发布，没有跳过测试。

## 后续边界

3.4领取写入、3.5取消等待及两类超时结案、4.3/4.4真实维护/核实写入均未提前实现。根会话继续完整accounts/devices和既有浏览器回归、独立审查修补、物理course.toml进程复跑、同版源码/原始证据归档及review待验收状态。

补充原回执回归：`blocked_release_receipt_stays_identical_after_recovery_and_publication`验证受阻释放的原`release_ready_at=None`在恢复发布及同笔释放重试后完全不变；最新可交接起点只记入handoff/allocation.eligible_since，不改原释放回执。

最终补充：`publication-final.log`的17/17通过；随后增加`published_allocation_time_is_clock_floor_after_mild_rollback`，`published-clock-final.log`单例通过。真实分配15:01已发布，回拨至15:00:30时以该分配visible_at为时钟下界，扫描不新增、新立即拒绝；恢复15:01后仍唯一原分配。最终新增专项共18例，根会话完整回归将连同38例3.2一起运行。

审查前锁范围修补：`matching._lock_waits`保留按PK排序的相关账号锁，仅锁本卡业务行；3.3不跨GPU锁候选人的预约/预留/用卡，跨卡领取复检留3.4。新增独立连接回归`other_gpu_business_row_locks_do_not_block_this_gpu_publication`和`two_gpu_publications_compete_on_independent_connections_without_cross_gpu_row_locks`。`lock-scope-regression.log`记录当前最终58/58通过（38个3.2、20个3.3），原始快照在`lock-scope-matching/`及`lock-scope-publication/`。本轮未跑广测。

审查修补专项：`review-patch-backend-first.log`为62/62通过（含推进时钟下event/scan/refresh同轮关联、到期后有下一人仍重放原事件、延迟handoff保存后事务收尾才启动窗口、立即回调候选账号锁忙快速返回，以及详情真实HTTP四个负边界）。`review-patch-browser-first.log`为5/5真实Chromium通过：同ID轮询跨截止撤下窗口内提示、慢详情双击只发一次、同账号重新核验后慢/失败列表不恢复旧资格、旧身份迟到响应隔离、完整通知失败重试+2秒GET到DOM实测3.535823199999868秒。原始JSON/截图在对应`review-patch-browser-first/`，前端构建通过。本轮未跑完整后端或其他浏览器组；最终同版全量由根会话负责。

第二轮明确审查修补：`review2-backend.log`为67/67通过，新增原候选失去member后晚登记候选不能绕过原received_at、最终查询延迟后重新取时及不足回滚、writer结构/约束/编程异常传播、OperationalError按DATABASE_ERROR继续他卡、真实--once输出NOTIFICATION_FAILED且SystemExit(1)但他卡成功。故障注入使用已有ClaimPublicationError，未扩展生产角色入口。

最新生产相关浏览器依据为`review2-browser-stable.log`，6/6通过（独立测试库、为避根回归冲突在本进程将LiveServer端口设为43139，源码默认端口不变）。真实常驻`scan_matching`命令以默认1秒sleep循环运行，释放前已获取且尚未返回的旧列表快照延迟2秒，首次通知写失败后下一轮补做；全部列表请求持续延迟2秒，到GPU/入口/截止完整DOM实测3.4724457999982405秒。原始时间线、全部列表快照及投递时间、管理命令输出、释放事件和分配记录与截图在`review2-browser-stable/test_daemon_retry_with_old_two_second_snapshot_in_flight_completes_dom_under_five_seconds.{json,png}`；旧响应返回后下一次GET立即开始，未额外空等1秒。另有慢详情响应已越截止仍不显示窗口内，以及持住全部后续列表响应、仅靠local monotonic tick跨截止的真实页面证据。前端请求全部单调耗时保守计入响应年龄，接口持久截止不改。`review2-browser.log`保留测试清理重复fulfill导致的失败，修正只删除unroute之后的重复fulfill，未修改生产源码；不作为通过依据。
