# V2.3 界面 Steer 改了哪些文件

V2.2 到 V2.3 的界面实现（`1a0bb6c` 至 `f5eb282`）新增 23 个文件，修改 9 个文件。连同验证、文档和十分钟重录（至 `bb7a371`），新增 123 个文件，修改 34 个文件。下表给出这段变更的完整 Git 路径。

## 哪些变化在课堂可以看到

| 变化 | 对应文件 | 可以怎样展示 |
|---|---|---|
| 我的预约排程 | `frontend/src/ReservationSchedule.vue`、`SystemDashboard.vue` | 在工作台切换时间轴和列表，打开预约记录。 |
| 功能搜索与记录办理 | `frontend/src/ModuleFinder.vue`、`ManagementTable.vue` | 按角色查找功能，按状态筛选记录，在详情内办理。 |
| 查卡与设备台账 | `frontend/src/DeviceSearch.vue`、`App.vue` | 切换查卡结果视图，按服务器查看设备。 |
| 自动化与录屏 | `tests/system_e2e.py`、`tests/README.md`、`demo/` | 按测试 README 跑快速回归，查看同一预约改期后的管理员维护预览。 |

本次课程整理另外新增一页 AI 使用说明、8 段关键会话、四人分工、逐条验收断言索引、38 秒测试与 UI 短片和 10→12→10 的配置测试回执，更新了课程 README、测试 README、复盘与冲刺状态。

## 新增文件

- `design-system/gpu-campus-console-v23/MASTER.md`
- `docs/history/v22-recording-run.json`
- `docs/history/v22-screenshots/devices-table.png`
- `docs/history/v22-screenshots/mobile-search.png`
- `docs/history/v22-screenshots/reservations-table.png`
- `docs/history/v22-screenshots/workbench.png`
- `docs/history/v22-video-verification.json`
- `docs/history/v23-before-20261130-191758-recording-run.json`
- `docs/history/v23-before-20261130-191758-v23-validation.json`
- `docs/history/v23-before-20261130-191758-video-verification.json`
- `docs/latest-delivery-refresh.json`
- `docs/screenshots/v23-admin.png`
- `docs/screenshots/v23-devices.png`
- `docs/screenshots/v23-login.png`
- `docs/screenshots/v23-reservation-detail.png`
- `docs/screenshots/v23-reservations.png`
- `docs/screenshots/v23-search-cards.png`
- `docs/screenshots/v23-search-empty.png`
- `docs/screenshots/v23-search-list.png`
- `docs/screenshots/v23-workbench.png`
- `docs/ui-research-v23/direction-initial.txt`
- `docs/ui-research-v23/direction-retry.txt`
- `docs/ui-research-v23/verified-style.txt`
- `docs/ui-research-v23/vue-derived-state.txt`
- `docs/v23-validation.json`
- `frontend/public/fonts/METADATA.pb`
- `frontend/public/fonts/NotoSansSC-Variable.ttf`
- `frontend/public/fonts/OFL.txt`
- `frontend/public/fonts/source-verification.json`
- `frontend/src/ModuleFinder.vue`
- `frontend/src/ReservationSchedule.vue`
- `frontend/src/styles/base.css`
- `frontend/src/styles/panels.css`
- `frontend/src/styles/records.css`
- `frontend/src/styles/responsive.css`
- `frontend/src/styles/search.css`
- `frontend/src/styles/shell.css`
- `frontend/src/styles/tokens.css`
- `frontend/src/styles/workbench.css`
- `tests/evidence/v23-artifact-audit-20261130-191758.log`
- `tests/evidence/v23-artifact-audit.log`
- `tests/evidence/v23-attempts/README.json`
- `tests/evidence/v23-attempts/check-20261130-184203/browser-run.json`
- `tests/evidence/v23-attempts/check-20261130-184203/browser.log`
- `tests/evidence/v23-attempts/check-20261130-184203/result.json`
- `tests/evidence/v23-attempts/check-20261130-184520/browser-run.json`
- `tests/evidence/v23-attempts/check-20261130-184520/browser.log`
- `tests/evidence/v23-attempts/check-20261130-184520/result.json`
- `tests/evidence/v23-backend/backend.log`
- `tests/evidence/v23-backend/result.json`
- `tests/evidence/v23-recording-20261130-191758/browser.log`
- `tests/evidence/v23-recording-20261130-191758/frontend-build.log`
- `tests/evidence/v23-recording-20261130-191758/previous-desktop-videos-preserved.json`
- `tests/evidence/v23-recording-20261130-191758/recovery-validation.log`
- `tests/evidence/v23-recording-20261130-191758/result.json`
- `tests/evidence/v23-recording-20261130-191758/source-freeze.json`
- `tests/evidence/v23-sql-restoration.json`
- `tests/evidence/v23-ui/browser-install.log`
- `tests/evidence/v23-ui/browser.log`
- `tests/evidence/v23-ui/browser/contrast-pairs.json`
- `tests/evidence/v23-ui/browser/dashboard-1024.png`
- `tests/evidence/v23-ui/browser/dashboard-1440.png`
- `tests/evidence/v23-ui/browser/dashboard-375.png`
- `tests/evidence/v23-ui/browser/dashboard-768.png`
- `tests/evidence/v23-ui/browser/dashboard-admin.png`
- `tests/evidence/v23-ui/browser/dashboard-desktop.png`
- `tests/evidence/v23-ui/browser/dashboard-landscape.png`
- `tests/evidence/v23-ui/browser/dashboard-text-200.png`
- `tests/evidence/v23-ui/browser/devices-table.png`
- `tests/evidence/v23-ui/browser/mobile-records.png`
- `tests/evidence/v23-ui/browser/mobile-search.png`
- `tests/evidence/v23-ui/browser/reservations-table.png`
- `tests/evidence/v23-ui/browser/run.json`
- `tests/evidence/v23-ui/browser/scene-02.png`
- `tests/evidence/v23-ui/browser/scene-03.png`
- `tests/evidence/v23-ui/browser/scene-04.png`
- `tests/evidence/v23-ui/browser/scene-05.png`
- `tests/evidence/v23-ui/browser/scene-06.png`
- `tests/evidence/v23-ui/browser/scene-07.png`
- `tests/evidence/v23-ui/browser/scene-08.png`
- `tests/evidence/v23-ui/browser/scene-09.png`
- `tests/evidence/v23-ui/browser/scene-10.png`
- `tests/evidence/v23-ui/browser/search-cards.png`
- `tests/evidence/v23-ui/browser/search-list.png`
- `tests/evidence/v23-ui/browser/typography.json`
- `tests/evidence/v23-ui/fixtures.log`
- `tests/evidence/v23-ui/frontend-build.log`
- `tests/evidence/v23-ui/migration.log`
- `tests/evidence/v23-ui/recovery-validation.log`
- `tests/evidence/v23-ui/result.json`
- `tests/evidence/v23-ui/service-0.log`
- `tests/evidence/v23-ui/service-1.log`
- `tests/evidence/v23-ui/service-2.log`
- `tests/evidence/v23-ui/service-3.log`
- `tests/evidence/v23-video-frames-20261130-191758/005s.png`
- `tests/evidence/v23-video-frames-20261130-191758/035s.png`
- `tests/evidence/v23-video-frames-20261130-191758/075s.png`
- `tests/evidence/v23-video-frames-20261130-191758/115s.png`
- `tests/evidence/v23-video-frames-20261130-191758/170s.png`
- `tests/evidence/v23-video-frames-20261130-191758/220s.png`
- `tests/evidence/v23-video-frames-20261130-191758/270s.png`
- `tests/evidence/v23-video-frames-20261130-191758/315s.png`
- `tests/evidence/v23-video-frames-20261130-191758/350s.png`
- `tests/evidence/v23-video-frames-20261130-191758/390s.png`
- `tests/evidence/v23-video-frames-20261130-191758/445s.png`
- `tests/evidence/v23-video-frames-20261130-191758/510s.png`
- `tests/evidence/v23-video-frames-20261130-191758/575s.png`
- `tests/evidence/v23-video-frames-20261130-191758/599s.png`
- `tests/evidence/v23-video-frames/005s.png`
- `tests/evidence/v23-video-frames/035s.png`
- `tests/evidence/v23-video-frames/075s.png`
- `tests/evidence/v23-video-frames/115s.png`
- `tests/evidence/v23-video-frames/170s.png`
- `tests/evidence/v23-video-frames/220s.png`
- `tests/evidence/v23-video-frames/270s.png`
- `tests/evidence/v23-video-frames/315s.png`
- `tests/evidence/v23-video-frames/350s.png`
- `tests/evidence/v23-video-frames/390s.png`
- `tests/evidence/v23-video-frames/445s.png`
- `tests/evidence/v23-video-frames/510s.png`
- `tests/evidence/v23-video-frames/575s.png`
- `tests/evidence/v23-video-frames/598s.png`
- `tests/evidence/v23-video-frames/599s.png`

## 修改文件

- `00-要求逐项验收.md`
- `DELIVERY-MISSING.md`
- `README.md`
- `_bmad-output/implementation-artifacts/sprint-status.yaml`
- `_bmad-output/planning-artifacts/decision-log.md`
- `_bmad-output/planning-artifacts/iteration-plan.md`
- `decision-log.md`
- `demo/10分钟系统演示.mp4`
- `demo/README.md`
- `demo/decode.log`
- `demo/encoding.log`
- `demo/recording-run.json`
- `demo/video-verification.json`
- `docs/screenshots/devices-table.png`
- `docs/screenshots/mobile-records.png`
- `docs/screenshots/mobile-search.png`
- `docs/screenshots/reservations-table.png`
- `docs/screenshots/workbench.png`
- `frontend/README.md`
- `frontend/src/App.vue`
- `frontend/src/DeviceSearch.vue`
- `frontend/src/ManagementTable.vue`
- `frontend/src/ReservationPanel.vue`
- `frontend/src/SystemDashboard.vue`
- `frontend/src/SystemIcon.vue`
- `frontend/src/UsagePanel.vue`
- `frontend/src/style.css`
- `iteration-plan.md`
- `process/README.md`
- `retrospective.md`
- `sprint-status.yaml`
- `tests/README.md`
- `tests/system_e2e.py`
- `tools/verify-delivery.ps1`



## 12 月 2 日交付资料的增补

在上述 V2.3 界面差异之后，完善了课程十项中的 PRD 与设计说明、故事索引说明、冲刺状态、决策依据和复盘，更新交付 README、测试 README 与 AI 使用说明。新增在源码包内部的可复现证据包括 `tools/audit_coursework.py`、`tools/check_claim_config.py`、`tools/check_offline_demo.py`、`ops/Caddyfile` 与 `tests/evidence/course-quality/`。两份实验补丁仅在实验对照目录。38 秒测试/UI 与 10 分钟系统录屏仍对应 V2.3 实际业务路径。
