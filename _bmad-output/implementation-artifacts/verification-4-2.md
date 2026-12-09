# 4.2 接口及验收记录

状态：用户三组规则全部确认，按下列口径实施。

## 已定边界

管理员/兼任方案入口沿admin_api、真实CSRF和X-Device-Session；本人确认沿member角色/账号绑定，服务端由真实预约推导所有者，越权拒绝。管理员看全部协调进度，组员仅看涉及本人的拟改、当前版本与本人意见，保持联系方式和其他成员草稿私有。额外维护通知留后续，不把用卡Notification冒作审批表。

方案保存为挂起，保存不是维护生效；独立存计划、不可变版本、实际原记录快照、调整及逐人意见。改设备/维护时段/原因/拟改内容均生成新版；原版本、原意见留审计但不授权新版。版本不符返回409，保输入并让用户查看新版后明确重提，不自动同意。相同保存重试用同编号去重；成功激活重复读取原结果，不重复维护或改排。

候选接口：GET/POST `/api/maintenance/plans/`，GET `/api/maintenance/plans/{id}/`，POST `/{id}/versions/`（expected_version和新内容），POST `/{id}/activate/`（expected_version）；GET `/api/maintenance/confirmations/`及POST `/{id}/decision/`（方案版本、意见与并发校验）。最终路径由实现按现有路由统一，身份/版本/业务权限不由payload指定。意见可改/撤回，以expected_version和decision_revision校验。

保存读取真实before及所有者/原预约版本；改版后当前所需成员重新确认。生效锁序GPU→相关账号→方案/版本/确认及业务行，各类ID递增；种子原GPU/所有者变化须退出并按完整锁集重来，不补拿前序锁。整批排除全部被改原预约再同时检查最终拟改间互冲突、同人跨卡、其他预约、使用中确认时段、有效READY/PROCESSING/及时未落库预留、ACTIVE维护/故障。不是排除整张卡或整个成员。顺位及管理额度按下文已确认Q1/Q2，不能以先抢锁代替受理次序。

最终失败只存挂起反馈和具体交集，所有原安排保留；成功在同一事务调用共享预约变更并写ACTIVE维护及生效回执。保持原预约ID和原确认快照、递增其当前版本。挂起不影响普通申请和队列空档，生效DeviceIssue由现有查询/申请/领取/匹配共享读取。不得因已确认方案而强制释放当前使用/预留。

拟开始已到而仍挂起：同版本幂等记录检查时刻/原因“重新确认可执行时段”，不启动维护。重启补扫，旧版检查不覆盖新版；不能把过时时段迟到补生效。4.3仍负责完整故障/维护恢复入口。

## 16条AC逐项验证计划

| AC | 真实隔离PG/浏览器预期 |
| --- | --- |
| 01 | 预约、用卡、有效预留各自单独重叠，保存均挂起，原业务快照不改 |
| 02 | 挂起维护不挡新提前预约/立即申请，真实接口确认1条 |
| 03 | 挂起不截断15:30–18:30连续空档 |
| 04 | 未回复当前版显示待确认 |
| 05 | 旧版同意不复制到新版，当前未确认集合含该人；旧页直提409 |
| 06 | 所需确认齐+最新复检通过，维护为已生效 |
| 07 | 新预约19–20在协调中确认，复检反馈精确19–20交集 |
| 08 | 使用者真实释放、预留真实解除两例重查后生效；同意本身不能解除 |
| 09 | 拟开始到点未解决仍挂起 |
| 10 | 持久到点反馈包含重新确认可执行时段 |
| 11 | 当前不同意显示争议 |
| 12 | 未回复/不同意两种初态原17–19均保持 |
| 13 | 原子成功后维护时段16–18 |
| 14 | 同事务原预约ID改为18–20，原确认快照留存 |
| 15 | 新冲突后仍挂起，原预约和新增预约都保留 |
| 16 | 挂起到点新增维护启动记录0，重复/重启检查仍0 |

额外回归：两名组员缺任一同意不得生效；修改原因/时段/目标/拟改均新版；旧版本确认与激活并发、激活与普通新预约交换先后、同人跨卡、批次内部互冲、锁等待跨开始、完整锁集重取、回避/单管理员、失败事务回滚、重试不重复、身份变更/CSRF/越权各3轮。意见撤回并发按下文已确认Q3验证。Chromium确认后台记录与页面一致，查卡显示ACTIVE维护及新预约，挂起原安排正常。保留原4.1证据并同版归档。


## 2026/11/20 用户已确认（取代草案待定标注）

Q1：整批在各相关GPU共用统一受理顺位，尊重在先重叠申请直到结案，失败后轮到后者按最新记录复检。多卡登记须整体建立顺位，不能部分入队造成循环等待；普通预约和维护必须互相看到在先的处理中入口，不能只让维护等待普通申请而普通申请越过维护。重启/超时不能让处理中入口永久阻塞，不让迟到结果重新生效。入口、业务确认和版本判断分离，最终仍按GPU→账号→业务行锁序。收到时间取统一入口时刻，不能收到后重试刷新7天起点；同编号同参回原结果，改参用新编号。

Q2：管理改排7天从服务端收到本次激活请求时刻起算，每笔1–480整数分钟；锁内再拒原预约已到点/开始、目标开始已过。原申请最低显存沿用，不存在则管理员补填并保存进版本、经该成员确认后再激活，不能生效时暗改。最低显存不能静默降低，目标卡须有资料且满足。维护自身不受申请7天/480限制，但拟开始已到必须改未来可执行时段、新版重新确认；不补记过去维护。

Q3：仅实际被改期/换卡预约的所有者按账号去重确认；一人多条拟改一次确认覆盖其当前版全部调整。use/hold是阻碍，需要真实释放/解除；纯等待由FR021保序暂停无需单独同意，不支持本条调整队列顺序。意见可同版从待确认→同意/不同意并改回/撤回到待确认；请求携带expected_version和decision_revision，旧页不得覆盖新意见，保留全部历史。与激活锁串行，先确认意见变化则最新意见阻止生效，生效先提交则意见变更拒绝。成员只看本人拟改，不返回其他成员的意见/草稿。

## 技术实施注意

4.1已验收177文件源包为baseline41，Git无HEAD，不作全量初始提交。隔离lab指针TEMP/gpu-story42-current.txt；env.ps1链可能覆盖$lab，用$lab42。root创建PG16427，代理不要停止。新迁移仅在每套全新POSTGRES_TEST_DB的隔离生命周期应用，不碰现有开发库。每条专项保存原始回执/编号/顺位/表快照/关键时刻与Chromium截图至lab/implementation-*。

重点别破坏recovery：ScheduledApplication现有30秒恢复、已确认/拒绝查询和相同编号绑定；若新增维护受理记录，各类型序号由共同事务协调，等待查询互通，维护入站不能被普通申请恢复器当普通申请执行。只扩展所需共用入口，不假装管理员为原成员调用API。4.3/4.5完整入口保留，但4.2服务端必须有管理员回避/逐人确认/到点挂起守卫。

## 最终16AC实测

全部方法在443项最终后端中PASS；本表不把组合方法重复计为额外测试。

| AC | 最终方法 | 结果 |
| --- | --- | --- |
| AC-4.2-01 | `test_ac01_separate_reservation_use_hold_save_is_pending_and_original_unchanged` | PASS |
| AC-4.2-02 | `test_ac02_03_pending_does_not_block_real_booking_or_continuous_gap` | PASS |
| AC-4.2-03 | `test_ac02_03_pending_does_not_block_real_booking_or_continuous_gap` | PASS |
| AC-4.2-04 | `test_ac04_05_11_12_versions_and_history_old_confirmation_never_authorizes` | PASS |
| AC-4.2-05 | `test_ac04_05_11_12_versions_and_history_old_confirmation_never_authorizes` | PASS |
| AC-4.2-06 | `test_ac06_13_14_atomic_success_keeps_original_id_and_confirmation_snapshot` | PASS |
| AC-4.2-07 | `test_ac07_15_new_conflict_precise_half_open_intersection_and_no_partial_change` | PASS |
| AC-4.2-08 | `test_ac08_use_requires_real_release_and_hold_real_close` | PASS |
| AC-4.2-09 | `test_ac09_10_16_due_scan_restart_idempotent_and_late_activation_rejected` | PASS |
| AC-4.2-10 | `test_ac09_10_16_due_scan_restart_idempotent_and_late_activation_rejected` | PASS |
| AC-4.2-11 | `test_ac04_05_11_12_versions_and_history_old_confirmation_never_authorizes` | PASS |
| AC-4.2-12 | `test_ac04_05_11_12_versions_and_history_old_confirmation_never_authorizes` | PASS |
| AC-4.2-13 | `test_ac06_13_14_atomic_success_keeps_original_id_and_confirmation_snapshot` | PASS |
| AC-4.2-14 | `test_ac06_13_14_atomic_success_keeps_original_id_and_confirmation_snapshot` | PASS |
| AC-4.2-15 | `test_ac07_15_new_conflict_precise_half_open_intersection_and_no_partial_change` | PASS |
| AC-4.2-16 | `test_ac09_10_16_due_scan_restart_idempotent_and_late_activation_rejected` | PASS |

最终231项Chromium、NFR003三轮P95 [1892.1, 1832.9, 1875.4]毫秒、NFR005 3.310683秒；证据与版本差异说明见故事最终实测节及evidence/4-2/final-verification.json。服务端受理及最终写入均有处理预算，原号过截止仍读原结果；页面原号按账号/UUID保存并支持刷新恢复。
