# 故事 2.9 实施交接

实施基准为 `spec-2-9-overdue-reminders.md`；已先加载其 frontmatter 指定的项目上下文和 API 契约。仓库无 HEAD，交付按源文件 SHA-256 与既有 2.8 快照追溯。

## 已实现

- `Notification` 与迁移 0012：持久保存 GPU、用卡、受阻预约、接收人、触发及生成时间，数据库约束按接收人及业务触发事实唯一。
- `PendingAdminReminder` 与迁移 0013：没有有效管理员时保存已触发的管理员事实，之后即使原用卡已释放、原预约已结案，也可补投历史事实；通知详情始终展示当前记录。
- `notifications.py`：GPU → 账号 → 用卡/预约锁序；锁住的卡、账号或记录本轮跳过；同卡通知写入和事件事实在一笔短事务中提交，失败整体回滚。当前确认结束与释放均在锁后重读，提醒不自动释放或改写结束。
- 原扫描命令启动补扫、`--once` 和持续扫描均处理登记窗口及通知；独立参数 `unreleased_admin_reminder_minutes = 15`。
- 本人通知列表和详情 API，当前账号绑定和角色校验，越权/撤角色返回 404；联系方式按当前组内可见资料读取，撤回或停用后隐藏。
- 通知面板每 5 秒自动更新、手动刷新；身份未核对时清空并隐藏旧通知，经 App 重新核对。使用者打开对应用卡释放表单，预约者聚焦对应本人预约及恢复后的开始使用，管理员打开只读交接核对。
- 契约补齐 kind、record、entry、current_record 的精确绑定及管理员待投递历史语义。

## 专项验证

所有测试均使用全新独立 PostgreSQL 测试库，基础库只用于创建测试库的连接入口。Python、Django、Node、Chromium 使用已锁定的本地工具。

| 验证 | 命令 | 结果 |
| --- | --- | --- |
| PostgreSQL 专项 | `python backend/manage.py test devices.test_notifications --noinput --verbosity 2` | 最终主体 16 项通过，27.696 秒 |
| 追加真实事务竞争 | `python backend/manage.py test devices.test_notifications.NotificationTests.test_real_release_and_extension_transactions_race_scan_and_rescan_latest_facts --noinput --verbosity 2` | 1 项通过，1.314 秒；分别实跑释放、续用事务与扫描竞争 |
| Chromium | `python frontend/tests/browser_notifications.py` | 8 项通过，63.454 秒；Chromium 159.0.8154.6，端口 43129 |
| Django 检查 | `python backend/manage.py check` | 无问题 |
| 迁移一致性 | `python backend/manage.py makemigrations --check --dry-run` | No changes detected；两个新迁移已在所有全新测试库实际执行 |
| 前端构建 | `npm --prefix frontend run build` | 通过，26 modules transformed |

AC-01/02/10 验证到点提醒且确认结束不变；AC-03/04/11 验证受阻预约、联系人及管理员关联；AC-05 验证最后障碍 16:20 解除后登记截止持久为原结束 16:30，并经真实浏览器开始成功；AC-06/07/08 验证 16:14:59、16:15 及 16:14 提前释放；AC-09/12 验证三类入口及精确记录 ID。另覆盖管理员指派/缺失/停用/撤角色回退、无管理员事实补投、联系人撤回/停用、本人隔离、重扫/并发/重启去重、锁 GPU/账号/记录跳过、失败回滚、日期上界及自定义提醒参数。

首轮 Chromium 6/7 通过，恢复开始的 409 来自测试中业务时间已冻结而 PostgreSQL ingress 仍取实际日期。已按既有 2.6 测试方式对原 `lock_ingress` 传受控 `received_at`，保留实际 PostgreSQL 锁语句；最终全部 8 项通过。

## 证据

目录：`C:/Users/chenyuren/AppData/Local/Temp/gpu-story29-0722b00094d24809b0c83855d4f5ce63/`。

- `notification-tests-final.log`：16 项专项。
- `notification-races-final.log`：新增真实事务竞争。
- `notification-browser-final.log`：8 项 Chromium 与逐场景数据库快照、真实响应。
- `browser-evidence-final/`：每个浏览器场景的 JSON 数据库快照与全页 PNG。
- `implementation-source-hashes.json`：17 个实施源文件的绝对路径与 SHA-256。

## 后续责任及边界

主代理继续完整回归、三路内部审查及修复，最终更新故事为 in-review、冲刺为 review。此交接不代替用户验收。管理员核实及代登记写入按规格留给 4.4，本次管理员入口已可只读核对。暂无已知未完成的 2.9 功能；历史待投递事件保留原触发事实，详情展示当前释放/预约状态，便于区分历史触发与现状。

## 主代理最终交接

2026/11/18 15:58:51 完成三路审查补正及最终回归，故事 in-review、冲刺 review，实际完成待验收。最终后端 217 项、通知 Chromium 13 项、既有 Chromium 30 项通过；通知专项为 23 项。Django、迁移一致性和生产构建通过。补正含通知导航、迟到详情、联系人批量读取、无关管理员锁、整段停机历史补扫及空表命令验证；原边界和验证审查者已只读复核对应修正。仓库内最终证据以 [final-verification.json](evidence/2-9/final-verification.json) 及故事卡的最终验证节为准，以上前期临时目录及计数仅保留过程追溯。
