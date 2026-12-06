# 3.4 验收映射

原故事说明写“10条”，实际编号01–15，共15条；逐编号验收，不减少条件。最终运行版本和数量以final-verification.json及root-reviewed-*日志为准，早期失败和修补前结果另行保留。

| AC | 覆盖用例（backend/devices/test_claims.py） | 必须核对的结果 |
| --- | --- | --- |
| 01 | test_ac01_02_timely_processing_preserves_hold_at_original_deadline | 15:09:58有效收到，状态PROCESSING，原接收时间及30秒处理截止持久化。 |
| 02 | 同01 | 15:10原截止时有效hold仍为1。 |
| 03 | test_ac03_04_11_12_http_unique_use_idempotence_and_readonly_original_result | 实际15:04确认，完整15:04–15:34。 |
| 04 | 同03 | 原等待CLAIMED。 |
| 05 | test_ac05_08_13_14_15_reservation_first_three_seconds_and_original_queue_metadata | 预约先确认，返回15:40–15:40:03精确交集。 |
| 06 | test_ac06_claim_first_later_reservation_reports_same_three_seconds | 领取先确认，后预约复检仍返回同一3秒交集。 |
| 07 | test_ac07_08_09_10_13_14_15_cross_gpu_conflict_suppression_and_next_order | 本人另一GPU预约来源ID及15:20–15:34交集。 |
| 08 | 同05、07，分别从独立初态 | 时长放不下和本人冲突都回WAITING。 |
| 09 | 同07 | 选原序较早且合格的下一等待者，不选更晚者。 |
| 10 | 同07及test_causal_conflict_extension_still_suppresses_but_moving_out_restores_priority | 重复扫描不再通知未解除本人冲突的等待者；改期仍重叠不解除抑制，取消或移出后恢复。 |
| 11 | 同03 | 原等待占名额0。 |
| 12 | 同03 | 原allocation对应新增use恰为1，重放不新增。 |
| 13 | 同05、07 | 两种拒绝都保原registered_at。 |
| 14 | 同05、07 | 两种拒绝都保原sequence。 |
| 15 | 同05、07 | 两种拒绝的原有效hold为0；不以新分配替换原历史证据。 |

附加竞争与恢复：45轮（领取先确认、取消先确认、PROCESSING后取消先确认各15轮）使用独立PG连接及Barrier，每轮记录真实输家Lock等待、原分配结果、use数量、hold及名额和后续原序分配；重复和不一致0。完整JSON保留，不以串行调用代替并发证据。

边界与安全：恰好领取/处理截止拒绝；及时入站尚未落库仍有界保护；确认INSERT真实等锁越过处理截止或故障到点回滚；扫描暂停下维护仍优先，旧超时和迟到结果不改原终态/新分配；时钟回拨不补记；CSRF、账号绑定、本人归属、member/兼任和仅管理员权限均核对。

浏览器：真实构建Vue、Chromium及隔离PG/HTTP，合法202直显处理中并查询原终态，成功刷新当前用卡及查卡，丢响应查询/重试/整页重载都沿原分配和同一use，损坏回执及旧账号迟到响应不显示假成功。页面截图和持久业务表快照与相同用例名JSON成对保存。

范围：取消/超时/维护竞争使用同一共享结案服务；真实取消页面及完整维护入口仍待3.5/4.3，未提前验收。3.3通知时效原证据不变，本轮另保留回归证据。
