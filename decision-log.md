---
project: 课题组 GPU 预约与排队系统
status: delivery-audit
created: 2026-11-15
updated: 2026-12-08
---

# 全课程决策汇总

本汇总覆盖需求分析、技术设计、实施、界面改版、测试验证和最终交付，原整理日期为 2026-12-02，本轮历史补录日期为 2026-12-08。正文共 84 条编号记录，DEC-001 至 DEC-084 连续；DEC-062 为验收要求调整，DEC-063 为材料导航页决定，DEC-064～084 为补回的既有 PRD、架构和史诗决策。原验证汇总截至 2026-12-07，覆盖 DEC-001～063 的历史复核；DEC-064～084 本轮仅核对来源、编号迁移及与定稿文档的一致性，不表示重新运行全部业务测试。各项按对应编号查阅下文详细记录及补录索引。

## 原决策验证汇总（截至 2026-12-07，DEC-001～063 历史复核）

本表按每条决定的实际目标核对“后来发生了什么”。历史正文中的“待实测”保留其当时语境，当前结论以本表及 DEC-062 为准。此次为文档和既有证据复核，没有新增业务测试、真人样本或教师批准。

- **技术已验证**：对应限定技术行为已有成功回执；不代表所有场景、所有机器或方案优越性均已证明。
- **部分验证**：仅有代表用例、阶段报告或文档落实，实际效果、对照成本或部分原始明细仍缺失。
- **文档已核对**：已核对交付位置或需求修订；不等同功能或课程实验验收完成。
- **待验证及被调整事项**：真实使用效果和独立人员采集分别留在对应条目；DEC-021/024 的原真人接手门槛只在 NFR-004 范围由 DEC-062 取代，其他人员目标未自动取消。

源码测试定义位于“源码与数据库.zip”内；将其解压到本目录后可与日志交叉核对。以下 FR 代表证据逐项检查了测试类/方法定义与日志中的 `ok`，日志行号是包内原文件行号。代表用例不能替代一个决定涉及的全部边界验收。历史报告的源码哈希与旧目录仍描述当时版本，不能误当本次文件清单。

| 决策及主题 | 当前状态 | 截至复核日的结论及验证边界 | 可定位的证据 |
| --- | --- | --- | --- |
| DEC-001 以判断完整时段的已知冲突作为首要目标 | 部分验证 | 完整时段查询的代表用例有成功日志；减少协调耗时等真实效果未测量。 | FR-001；`test_scheduled_crosses_year`；[root-final-backend-remaining.log:90](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L90>) |
| DEC-002 限定一个课题组并允许身份兼任 | 部分验证 | 本人登录与身份接口有实测；单课题组边界已写入需求，跨组未纳入本轮验证。 | FR-028；`test_member_login_and_current_account`；[root-final-backend-remaining.log:106](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L106>) |
| DEC-003 管理员调整他人安排须确认并回避自身利益 | 技术已验证 | 他人安排调整和管理员自身回避的代表用例成功；不把技术检查等同真实制度公平性调查。 | FR-027；`test_ac07_actual_transfer_and_lock_time_recusal`；[root-final-backend-arrangement-coordination.log:58](<_bmad-output/implementation-artifacts/evidence/4-5/root-final-backend-arrangement-coordination.log#L58>) |
| DEC-004 否决实时剩余显存查询的第一版备选 | 部分验证 | 登记总显存小数筛选和资料缺失用例通过；不证明实时监控方案一定更差。 | FR-002；`test_decimal_minimum_and_missing_memory`；[root-final-backend-remaining.log:73](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L73>) |
| DEC-005 否决风险存在时突出“未发现已登记冲突”的展示 | 部分验证 | 多问题展示优先级用例通过；真人是否更少误读仍属于 SM-01 待采集范围。 | FR-003；`test_status_priority_preserves_all_match_ids_and_reasons`；[root-final-backend-remaining.log:141](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L141>) |
| DEC-006 确定查询时间边界及估计时效参数 | 部分验证 | 跨年时段有成功日志；本行代表用例不单独证明 2 小时阈值的实际合理性。 | FR-001；`test_scheduled_crosses_year`；[root-final-backend-remaining.log:90](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L90>) |
| DEC-007 把查询快照复检和多问题优先级补为明确规则 | 技术已验证 | 查询后的提交复检和同卡并发代表用例成功；页面风险优先级另见 DEC-005。 | FR-006；`test_30_live_http_races_preserve_order_and_refresh`；[root-final-backend-remaining.log:707](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L707>) |
| DEC-008 采用 7 天预约窗口和单次 480 分钟上限 | 部分验证 | 预约限制已落到规则及提交复检；7 天、480 分钟是否最适合实际实验未调研。 | FR-006；`test_30_live_http_races_preserve_order_and_refresh`；[root-final-backend-remaining.log:707](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L707>) |
| DEC-009 允许本人多笔安排但确认时段不能重叠 | 部分验证 | 同卡冲突代表用例可追溯；本人跨卡的全部边界另按故事 2.2 和源测试检查，不由本行单例替代。 | FR-006；`test_30_live_http_races_preserve_order_and_refresh`；[root-final-backend-remaining.log:707](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L707>) |
| DEC-010 交接受阻解除后重新起算 15 分钟宽限期 | 技术已验证 | 宽限截止、扫描和逾期后交接阻碍的代表用例通过。 | FR-010；`test_scan_deadline_and_post_expiry_obstruction`；[root-final-backend-remaining.log:737](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L737>) |
| DEC-011 续用计入累计上限并受有效等待约束 | 部分验证 | 原确认时长及累计上限测试成功；等待影响的完整边界继续看故事 2.8，实际公平效果未测量。 | FR-012；`test_original_reservation_duration_and_cumulative_limit`；[root-final-backend-remaining.log:203](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L203>) |
| DEC-012 按适配空档分配并预留完整领取窗口 | 部分验证 | 当前空档重新检查的代表用例通过；长期被跳过者的等待公平性未做真实观察。 | FR-016；`test_ac01_actual_recheck_gap_1530_to_1600`；[root-final-backend-remaining.log:585](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L585>) |
| DEC-013 领取与取消并发以首次成功确认为准 | 技术已验证 | 取消与领取的 HTTP 并发 45 轮代表用例有成功日志。 | FR-019；`test_cons02_real_http_forty_five_rounds_observe_independent_pg_lock_wait`；[root-final-backend-remaining.log:877](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L877>) |
| DEC-014 以通知可见起算领取窗口并限定处理超时 | 部分验证 | 通知时效失败判定有成功日志；领取窗口与处理超时的其余边界按故事 3.3、3.5 及其测试验收。 | FR-017；`test_ac20_no_notification_at_six_seconds_is_failure_with_original_readiness_fact`；[root-final-backend-remaining.log:160](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L160>) |
| DEC-015 补齐立即使用的交接检查 | 技术已验证 | 立即使用的交接检查不以预计值代替释放，代表用例成功。 | FR-007；`test_handoff_ignores_estimates_and_respects_contact_visibility`；[root-final-backend-remaining.log:271](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L271>) |
| DEC-016 把登记截止明确到收到请求的时刻 | 技术已验证 | 登记窗口截止及到点处理的代表用例成功；以服务端收到请求的规则为准。 | FR-010；`test_scan_deadline_and_post_expiry_obstruction`；[root-final-backend-remaining.log:737](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L737>) |
| DEC-017 将释放丢响应的重试从待定补为幂等结果 | 技术已验证 | 并发释放只生成一次结果、重复请求恢复原记录的代表用例成功。 | FR-013；`test_concurrent_release_replays_single_result_on_independent_connections`；[root-final-backend-remaining.log:746](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L746>) |
| DEC-018 维护或故障期间暂停新等待并保留原队列 | 技术已验证 | 维护、故障与有效领取资格相交时的队列恢复代表用例成功。 | FR-021；`test_ac04_07_20_21_maintenance_with_ready_allocation_at_1600`；[root-final-backend-remaining.log:244](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L244>) |
| DEC-019 计划维护方案先协调复检再生效 | 技术已验证 | 协调方案确认后原子生效并保留编号与快照的代表用例成功。 | FR-024；`test_ac06_13_14_atomic_success_keeps_original_id_and_confirmation_snapshot`；[root-final-backend-remaining.log:547](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L547>) |
| DEC-020 核实后允许管理员代登记释放并区分两类时间 | 技术已验证 | 代释放权限四分支各三轮的代表用例成功，区分原释放和核实信息。 | FR-026；`test_ac04_14_15_auth02_four_branches_three_rounds_preserve_use_and_release`；[root-final-backend-remaining.log:656](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L656>) |
| DEC-021 采用可复跑的并发、权限、性能与接手验收 | 部分验证 | 并发、权限、性能有既有日志；NFR-004 的真人计时条件已由 DEC-062 调整。 | [docs/requirements-evidence.md](<docs/requirements-evidence.md>) |
| DEC-022 补齐 AI 交付度量中遗漏的课程材料 | 文档已核对 | 十类交付材料已在 README 定位；文件存在不等于两项实验及全部课程验收完成。 | [README.md](<README.md>) |
| DEC-023 为里程碑增加实施前检查和变更影响分析 | 部分验证 | 里程碑、实际起止和变更分析已有记录；原计划日期缺失，不能计算当时是否按时。 | [_bmad-output/planning-artifacts/iteration-plan.md](<_bmad-output/planning-artifacts/iteration-plan.md>) |
| DEC-024 采用目标模拟与接手后日常维护演练 | 部分验证 | 六账号查卡和维护自动化演练完成；SM-01/02 独立真人样本仍为 0。 | [tests/evidence/student-simulation/README.md](<tests/evidence/student-simulation/README.md>) |
| DEC-025 采用两处反例补充并将三张图写入报告 | 部分验证 | 风险优先级有技术证据，三张图及反例已形成文档；图示不代替真实用户验证。 | FR-003；`test_status_priority_preserves_all_match_ids_and_reasons`；[root-final-backend-remaining.log:141](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L141>) |
| DEC-026 确认第一阶段报告正式交付并保留待验证状态 | 部分验证 | 分析报告及后续追溯材料已形成；真实使用效果仍未调研。 | [_bmad-output/planning-artifacts/product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) |
| DEC-027 选择 A，并改为前后端分离网页 | 部分验证 | 前后端分离页面在本机完成真实闭环和构建；额外开发成本与备选方案未做对照。 | [tests/evidence/live-recheck-20261202/summary.json](<tests/evidence/live-recheck-20261202/summary.json>) |
| DEC-028 将真实业务闭环纳入正式故事交付 | 技术已验证 | 原请求读取及同参重试的代表用例成功；闭环计入正式交付，未测独立样例的机会成本。 | FR-029；`test_read_is_readonly_retry_requires_owner_csrf_binding_and_exact_parameters`；[root-final-backend-recovery.log:70](<_bmad-output/implementation-artifacts/evidence/4-5/root-final-backend-recovery.log#L70>) |
| DEC-029 开发可分端口，演示同源且资源预置本机 | 技术已验证 | 本机 Caddy/Uvicorn 同源、清缓存、仅回环访问仍可登录查卡；不代表所有未知机器。 | [tests/evidence/course-quality/offline-caddy.json](<tests/evidence/course-quality/offline-caddy.json>) |
| DEC-030 使用 Django 数据库会话、Cookie 与 CSRF | 部分验证 | 数据库会话登录代表用例通过，CSRF 专项按账号测试核对；未据此声称优于全部 Token 方案。 | FR-028；`test_member_login_and_current_account`；[root-final-backend-remaining.log:106](<_bmad-output/implementation-artifacts/evidence/4-5/first-wide-attempt/root-final-backend-remaining.log#L106>) |
| DEC-031 共享接口与状态约定 | 部分验证 | 共享接口和原请求身份恢复有技术证据；减少多少联调成本未做对照测量。 | FR-029；`test_read_is_readonly_retry_requires_owner_csrf_binding_and_exact_parameters`；[root-final-backend-recovery.log:70](<_bmad-output/implementation-artifacts/evidence/4-5/root-final-backend-recovery.log#L70>) |
| DEC-032 离线演示就绪检查 | 部分验证 | 本机离线资源与同源发布检查通过；扫描故障恢复的全部情形另看相应故事与测试。 | [tests/evidence/course-quality/offline-caddy.json](<tests/evidence/course-quality/offline-caddy.json>) |
| DEC-033 故事验收证据与同版交付 | 部分验证 | 30 FR 到测试及原始日志已有索引；不同版本报告按原日期保留，不混称全为本次重跑。 | [docs/requirements-evidence.md](<docs/requirements-evidence.md>) |
| DEC-034 否决所有模块纵向堆叠的旧呈现 | 部分验证 | V2 导航与独立页面报告为 PASS；界面随后经 V2.1–V2.3 再改进，未做真人易用性比较。 | [docs/v2-validation.json](<docs/v2-validation.json>) |
| DEC-035 保留真实后端，重新组织前端 | 技术已验证 | 旧版后端复用及真实 HTTP 用卡闭环有报告；后续完整回归另有独立跑次。 | [docs/v2-validation.json](<docs/v2-validation.json>) |
| DEC-036 hash 路由及组件保留 | 技术已验证 | V2 路由、草稿保持、返回及角色入口的原报告为 PASS；当前版另见 V2.3 报告。 | [docs/v2-validation.json](<docs/v2-validation.json>) |
| DEC-037 下载设计技能，使用本地样式及图标 | 部分验证 | 技能文件来源和安装哈希已记录；安装成功不能单独证明设计有效。 | [docs/ui-skill-verification.json](<docs/ui-skill-verification.json>) |
| DEC-038 分目录交付与可恢复 SQL | 技术已验证 | SQL 结构和快照导出、恢复核对有 PASS 记录；当前 SQL 哈希与恢复报告一致。 | [database/export-verification.json](<database/export-verification.json>) |
| DEC-039 点击测试覆盖真实服务，并隔离数据 | 技术已验证 | 原旧日志目录未保留；现有完整回归记录为 PASS，95 点浏览器实跑，测试库隔离并清理。 | [tests/evidence/course-quality/full/result.json](<tests/evidence/course-quality/full/result.json>) |
| DEC-040 正常速度纯网页十分钟演示 | 部分验证 | 当前成片 600 秒、正常速度、无音轨及完整解码记录通过；早期版本成片不在本包重复展开。 | [docs/演示记录/video-verification.json](<docs/演示记录/video-verification.json>) |
| DEC-041 如实区分本轮 Git 与历史贡献 | 部分验证 | 原组员与 Codex 提交署名可从 bundle 和日志核对；不能据署名推算个人工时。 | [_bmad-output/implementation-artifacts/process/git-log.txt](<_bmad-output/implementation-artifacts/process/git-log.txt>) |
| DEC-042 复盘使用证据，不填造课程实验 | 部分验证 | 复盘区分脚本、真实用户变更与模拟输入；实验 A 真人条件仍缺证据；变更案例按实际用户反馈和模拟输入分别标注来源。 | [retrospective.md](<retrospective.md>) |
| DEC-043 首次运行探测实际版本与成对工具 | 部分验证 | 原搬迁日志目录未随包保留，V2 报告有摘要；当前中文项目目录已有成功运行，不等于复现了全部旧失败。 | [docs/v2-validation.json](<docs/v2-validation.json>) |
| DEC-044 中文路径仍做精确数据库归属校验 | 部分验证 | 原编码问题修复的明细未随包保留；当前 SQL 恢复及中文路径运行有记录，不证明所有用户名环境。 | [tests/evidence/live-recheck-20261202/summary.json](<tests/evidence/live-recheck-20261202/summary.json>) |
| DEC-045 按管理业务记录继续重做界面 | 技术已验证 | V2.1 管理表格与业务页面的原报告为 PASS；所述检查次数按原版本报告阅读。 | [docs/v21-validation.json](<docs/v21-validation.json>) |
| DEC-046 详情按需显示，办理状态继续保留 | 技术已验证 | V2.1 详情和办理状态的原报告为 PASS；当前版持续回归，不以截图替代业务验证。 | [docs/v21-validation.json](<docs/v21-validation.json>) |
| DEC-047 要求逐项对照并给出核对路径 | 文档已核对 | 原逐项自查表已在精简时移出；现 README 和 FR 证据索引提供当前定位，不声称原文件仍在。 | [docs/requirements-evidence.md](<docs/requirements-evidence.md>) |
| DEC-048 新界面重新录制，同后端证据说明复用范围 | 部分验证 | V2.1 报告记载对应录制与复用范围；本包直接保留最新版成片，旧版不另列为可播放证据。 | [docs/v21-validation.json](<docs/v21-validation.json>) |
| DEC-049 SQL 文件不变也重新验证可导入 | 技术已验证 | 新临时库导入、错误即停和表数核对报告为 PASS；没有把导出文件未变当作恢复已验证。 | [tests/evidence/v21-sql-restoration.json](<tests/evidence/v21-sql-restoration.json>) |
| DEC-050 指定技能固定来源并实际导入 | 部分验证 | 固定技能提交、文件匹配及本地检索记录为 PASS；技能安装不等同业务质量提升。 | [docs/ui-ux-pro-max-installation.json](<docs/ui-ux-pro-max-installation.json>) |
| DEC-051 检查搜索结果是否适合管理业务 | 部分验证 | 管理场景适配取舍已有设计说明；早期搜索和设计系统原路径部分未随包保留。 | [docs/ui-v2.1-design.md](<docs/ui-v2.1-design.md>) |
| DEC-052 统一语义颜色并优先中文离线可读性 | 部分验证 | V2.2 报告包含颜色和视觉检查；没有完整无障碍认证或真人可读性研究。 | [docs/v22-validation.json](<docs/v22-validation.json>) |
| DEC-053 详情键盘行为尊重业务草稿 | 技术已验证 | V2.2 焦点、键盘和草稿相关报告为 PASS；当前 V2.3 保留后续回归范围。 | [docs/v22-validation.json](<docs/v22-validation.json>) |
| DEC-054 冻结源文件后回归与录制 | 部分验证 | 冻结、失败后重跑及录制哈希在 V2.2 报告中留存；旧 attempts 原目录不作为现包可打开证据。 | [docs/v22-validation.json](<docs/v22-validation.json>) |
| DEC-055 文件校验入口使用原生.NET哈希 | 技术已验证 | 历史校验日志保留了原生 .NET 哈希入口的通过回执；本轮打包另做独立校验。 | [tests/evidence/v22-artifact-audit.log](<tests/evidence/v22-artifact-audit.log>) |
| DEC-056 接受上一版改动不足的反馈，重做结构 | 部分验证 | V2.3 变更文件和实际界面重做记录存在；回应了用户反馈，改善幅度未做真人对照。 | [docs/Steer变更文件清单.md](<docs/Steer变更文件清单.md>) |
| DEC-057 预约图和设备分组只表达可验证的事实 | 技术已验证 | V2.3 报告与真实录制回执对应日期、记录编号和设备分组；不宣称硬件实时监控。 | [docs/v23-validation.json](<docs/v23-validation.json>) |
| DEC-058 让新外观对应真实可操作状态 | 技术已验证 | V2.3 操作与两处界面修复有报告，95 点检查通过；成本优势未测量。 | [docs/v23-validation.json](<docs/v23-validation.json>) |
| DEC-059 用同版录制和前后截图验证交付 | 部分验证 | 最新成片与录制流程可对应核对；前后对比材料部分为历史摘要，真人偏好未测。 | [docs/演示记录/recording-run.json](<docs/演示记录/recording-run.json>) |
| DEC-060 中文字体随包提供并核对实际渲染 | 技术已验证 | 浏览器回执记录 isCustomFont=true；字体源哈希和许可在源码包内，不等于完整无障碍认证。 | [tests/evidence/v23-ui/browser/typography.json](<tests/evidence/v23-ui/browser/typography.json>) |
| DEC-061 再次录制最新版并同步对应交付 | 技术已验证 | 当前视频与报告 SHA256 相等，600 秒完整成片存在；测试仍按各自跑次引用。 | [docs/演示记录/video-verification.json](<docs/演示记录/video-verification.json>) |
| DEC-062 调整 NFR-004 为运行复现验收 | 文档已核对 | 已同步运行复现定义并关联已有本机证据；本次没有新增真人、新机器或业务测试。 | [_bmad-output/planning-artifacts/PRD.md](<_bmad-output/planning-artifacts/PRD.md>) |
| DEC-063 增加离线材料导航页 | 技术已验证 | 十类入口、24故事、52个本地目标检查通过；离线播放主片600秒与短片38秒，下载及窄屏检查通过。原业务与真人条件不变。 | [事前分析](_bmad-output/planning-artifacts/sprint-change-proposal-2026-12-07-material-navigation.md)；[页面回执](tests/evidence/material-navigation-20261207/validation.json) |

### 否决与实质修改的重点核对

本表只归纳正文已记录的人的选择，不新增或重写历史用户原话。每条的原建议、触发及依据继续见同编号正文。

| 决策 | 人的修改或否决 | 后来的结果与不足 |
| --- | --- | --- |
| DEC-004 | 暂不接实时剩余显存，使用登记总显存 | FR-002 的显存筛选与缺失处理成功；没有监控方案成本对照。 |
| DEC-005 | 风险提示置前 | 风险优先级技术测试通过；真实误读率仍缺样本。 |
| DEC-007 | 增加最新状态复检 | 30 轮并发代表用例有日志；与页面静态查询分开判断。 |
| DEC-015 | 补前序未释放时的交接阻断 | 实际立即使用测试覆盖忽略预计值、按交接状态裁决。 |
| DEC-016 | 以收到请求的时刻判断截止 | 截止及扫描代表测试成功；其他时钟边界按故事验收核对。 |
| DEC-017 | 重复释放恢复原结果 | 并发释放及重试日志成功；原释放时间不改写。 |
| DEC-022 | 补足课程交付材料 | 十类材料位置可查；未把材料齐全写成实验全部通过。 |
| DEC-023 | 增加实施前检查及变更分析 | 产物存在；缺失的历史计划日期仍如实标注。 |
| DEC-027 | Django 模板改为前后端分离 | 已完成本机真实网页闭环；尚未对比开发与联调成本。 |
| DEC-028 | 技术闭环计入正式业务交付 | 原请求恢复测试可核对；未补造单独能力样例或工时。 |
| DEC-034 | 否决纵向堆叠的旧呈现 | 有导航改造与后续迭代记录；仍未实测真人易用性增益。 |
| DEC-056 | 接受改动不足反馈并重做结构 | 有 V2.3 变更表与业务回归；不把设计技能安装本身当成果。 |
| DEC-062 | 取消自定额外真人与 60 分钟门槛 | 定义已同步；已有运行证据可定位，原测试的人员和日期事实未改。 |
| DEC-078 | 将先完成复检者优先修改为先受理申请优先 | 旧 DEC-041 历史补录，关联 ADR-002 与 AC-2.2-07/08；本轮未新增并发试验。 |
| DEC-081 | 否决重启后全部结束并重新排队 | 旧 DEC-044 历史补录，保留原顺序与恢复后 30 秒上限；原历史验证状态不变。 |

### 仍需补证的事项

1. DEC-001/005/024 的真实使用判断效果，不能由六个自动化账号代替人的阅读与理解。
2. DEC-008 的参数适用性，以及 DEC-027 的前后端分离成本优势，当前没有真实调研或同条件对照。
3. DEC-043/044/051/054 部分旧原始目录未随精简包保留；此处使用现存报告摘要，不造出不存在的文件链接。
4. 实验 A 的实际人员条件继续依照真实证据记录；变更案例分别保留输入来源、分析时序和实施范围。

## 全过程记录索引

| 阶段 | 日期 | 对应记录 | 主要内容 |
| --- | --- | --- | --- |
| 需求分析 | 2026-11-13 | DEC-001～026 | 产品目标、单组范围、显存筛选、预约与排队规则、维护协调、课程交付与验收 |
| 技术设计与实施约定 | 2026-11-15 | DEC-027～033 | 前后端分离、真实业务闭环、同源离线演示、登录机制、接口契约、就绪检查、同版证据 |
| 冲刺与交接 | 2026-11-15、2026-11-21 | 冲刺实施准备、实施后的验证索引、小组交接补记 | 故事状态和排期、实测补记、运行入口、待补材料 |
| 管理系统 V2 | 2026-11-27 | DEC-034～044 | 按用户反馈调整页面结构，完成前后端与 SQL 交付、测试入口、录屏、Git 与搬迁验证 |
| V2.1 | 2026-11-27 | DEC-045～049 | 管理表格、记录详情、逐项核对、新版录制与 SQL 恢复 |
| V2.2 | 2026-11-30 | DEC-050～055 | 设计技能来源、管理场景适配、离线样式、键盘交互、回归录制与文件校验 |
| V2.3 与最新版交付 | 2026-11-30 | DEC-056～061 | 用户再次纠偏、界面结构重做、真实数据视图、中文字体、同版录屏与归档 |

正文前 33 条中，已标注的用户决定包括接受 23 条、否决 1 条、实质修改 9 条，否决或实质修改共 **10 条**。其中分析阶段为 8 条，项目上下文阶段为 2 条。DEC-034～061 共 28 条包含用户要求和 Codex 授权内实施选择，各条按记录的实际归属阅读。

## 全组统计口径与本次历史补录（2026-12-08）

本轮补回已有历史记录，不新增业务决定。既有 DEC-001～063 正文及原汇总表行保持原文；旧 DEC-027～047 对应现 DEC-064～084，共 **21 条：接受 19 条、否决 1 条、实质修改 1 条**。旧 DEC-048～054 与现 DEC-027～033 对应，重复的 7 条不再迁入。补录条目的原决定时间为 2026-11-14～15，补录时间为 2026-12-08；编号用于稳定引用，不应据新编号推断原讨论时间顺序。

按明确记录从严分类，全组 84 条为：**接受 43 条、否决 3 条、实质修改 12 条、实施选择或授权执行记录 26 条**。后者为 DEC-035～055、057～061；它们包含用户目标和代理在授权内选择的方案，不表示用户逐条确认所有工程备选。DEC-045 虽有“再系统化一点”的原话，具体方案明确由 Codex 代选，故保守列为实施记录。DEC-034 按否决、DEC-056 按实质修改、DEC-062 按实质修改、DEC-063 按接受计。[逐条分类见 Mary 合并核对](docs/BMAD修订过程/Mary-合并核对.json)。

明确否决或实质修改合计 **15 条**：否决 DEC-004、034、081 共 3 条；实质修改 DEC-005、007、015、016、017、022、023、027、028、056、062、078 共 12 条。原重点核对已有 13 条，本轮增加 078、081 两条。原“前 33 条”和分析阶段统计为各自阶段的局部统计，不代表全组总数。课程硬性数量要求（至少 15 条，其中至少 5 条否决或修改智能体输出）在现有记录层面满足；数量不能代替原始会话完整性，也不代表全部业务或课程实验均已通过。

补录逐条沿用十个字段。PRD 原记录仅有日期的仍保留“具体时分秒未记录”，不补造时间；阶段摘要不是完整逐字对话。架构和史诗条目依据原档已有时间及定稿摘要，本轮 Mary 调用不冒充历史调用。当前 NFR-004 由 DEC-062 取代旧验收口径；旧条目所述接手验收按历史原文保留，SM-01/02 与实验 A 的人员条件未取消。教师已取消实验 B，本轮不将实验 B 作为缺口。

来源与映射：[旧54条原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)、[修订前63条原档](docs/BMAD修订过程/历史来源/decision-log-修订前63条原档.md)、[PRD阶段摘要](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md)、[编号映射](docs/BMAD修订过程/编号映射.json)。

## 明确否决或实质修改汇总

前 10 项对应正文已标注的决定类型，覆盖需求分析和技术设计。原末 2 项补充实施期间用户对 AI 已交付界面的明确纠偏；本轮在表尾增加验收口径调整及两条历史补录，共列 15 条，并单列证据性质。

| 编号 | 阶段与性质 | AI 原建议或原输出 | 用户判断及最终变化 | 详细依据与验证定位 |
| --- | --- | --- | --- | --- |
| DEC-004 | 分析，否决 | 提供按实时剩余显存查询的备选 | 用户明确暂不接实时查询，第一版按登记总显存筛选 | 本条用户原话、FR-002、FIND-01/11 |
| DEC-005 | 分析，实质修改 | 预计释放有风险时，仍并列突出“未发现已登记冲突” | 用户要求先提示“需确认，可能无法按计划开始”，详情再说明登记事实 | 本条用户原话、FIND-09、USE-01 |
| DEC-007 | 分析，实质修改 | 查询后变化及多问题展示顺序留待确定 | 用户增加提交时复检，并明确风险显示优先级 | 本条用户原话、FIND-17、FR-003/006 |
| DEC-015 | 分析，实质修改 | 立即使用概括为申请通过即登记使用中 | 用户增加交接检查，前序未释放时拒绝开始 | 本条用户原话、APPLY-10、FR-007 |
| DEC-016 | 分析，实质修改 | 登记截止只描述为“到截止仍未登记” | 用户明确按收到有效请求的时刻判断，补齐恰好截止的处理 | 本条用户原话、START-07、FR-010 |
| DEC-017 | 分析，实质修改 | 释放结果未知后的重试反馈留待细化 | 用户要求返回首次释放时间，同一次释放只触发一次匹配 | 本条用户原话、END-01/06/07、FR-013 |
| DEC-022 | 分析，实质修改 | 原交付表未完整覆盖课程材料 | 用户要求补全 PRD、上下文、状态表、决策与复盘及演示录屏等 | 本条用户原话、产品简报 §8.1/8.2 |
| DEC-023 | 分析，实质修改 | 里程碑主要列文档和演示任务 | 用户补充实施前检查和变更影响分析，形成阶段核对条件 | 本条用户原话、产品简报 §8.3 |
| DEC-027 | 技术设计，实质修改 | A 方案使用 Django 服务端模板页面 | 用户选择 A，并改为前后端分离的网页应用 | 本条用户原话、项目上下文工程约定 1 |
| DEC-028 | 实施安排，实质修改 | 先做技术闭环和能力样例 | 用户要求以真实预约闭环计入正式故事，安排到后续冲刺实施 | 本条用户原话、故事 1.1～1.4、2.1、2.2、2.10 |
| DEC-034 | V2，用户否定旧呈现后要求改版 | 旧界面将所有模块纵向堆叠，寻找入口和操作需长滚动 | 按本条用户反馈摘要，改为固定导航和独立功能页 | 本条日期/来源、App.vue、docs/v2-validation.json。原始用户反馈按本条会话定位复核 |
| DEC-056 | V2.3，用户要求实质重做 | AI 上一版界面调整过于保守 | 用户指出“没有实质性的变化”，后续重做工作台、查询布局、导航和办理层次 | docs/AI关键会话摘录.md 中“V2.3 界面 Steer”、docs/Steer变更文件清单.md、前后截图 |
| DEC-062 | 验收口径，实质修改 | 沿用自定真人独立接手及 60 分钟门槛 | 用户确认改为有依赖 Windows 环境的运行复现，原始实验事实不变 | 本条 2026-12-07 用户确认、当前 NFR-004 |
| DEC-078 | 架构，实质修改（历史补录） | 先完成复检并提交成功者优先 | 用户确认先提交申请优先，按服务端受理序号安排复检 | 旧 DEC-041 原档、ADR-002、AC-2.2-07/08 |
| DEC-081 | 架构，否决（历史补录） | 重启后统一结束未确认申请并重新排序 | 用户要求保留原顺序，并同意恢复后 30 秒上限 | 旧 DEC-044 原档、ADR-002/004、AC-2.10-06～09 |

各条决定的判断依据、备选方案、最终改动和验证结果见下文详细记录。DEC-034、DEC-056 的实现细节由 Codex 在用户要求内选择，用户纠偏与具体技术代选分别依原记录归属。

## 测试与交付阶段的关键取舍

| 记录 | 实际要求或问题 | 实施选择及代价 | 验证定位 |
| --- | --- | --- | --- |
| DEC-038、049 | 用户要求独立数据库目录与 SQL 交付，需要确认可导入 | 提供结构与演示快照，增加临时库恢复校验 | database/export-verification.json、tests/evidence/v21-sql-restoration.json |
| DEC-039 | 用户要求可点击的测试入口，测试写入会影响演示数据 | 用独立测试库执行，增加环境准备与清理步骤 | tools/check.py、tests/system_e2e.py、docs/v2-validation.json |
| DEC-043、044、055 | 搬迁目录、解释器、数据库归属和 PowerShell 入口出现问题 | 实测后修正运行探测与校验，保留失败记录和复跑结果 | tests/evidence/relocation-check、tests/evidence/v22-attempts |
| DEC-040、048、054、059、061 | 用户要求最新版十分钟纯网页录屏，并要求保留旧版 | 按相应版本重新录制并核对源码、视频和归档，承担重复录制与验证工作 | demo/video-verification.json、demo/recording-run.json、docs/latest-delivery-refresh.json |
| DEC-041、042 | 课程需要贡献、Git 过程和实验材料 | 按原始记录整理提交及贡献，实验和真人验证缺口单列 | docs/小组贡献记录.md、process/git-log.txt、docs/课程实验采集.md |

本表覆盖测试和交付的过程记录。各项是否属于用户明确否决或实质修改，以其用户原话、原 AI 输出及来源定位为准。

## 证据位置与当前核验范围

- 本目录中的产品简报、PRD、架构、项目上下文及本日志可直接阅读。代码、测试和上述 docs、tests、database、demo、process 路径位于“源码与测试.zip”内的“GPU课程工程”目录，解压后按对应路径查找。
- 2026-12-02 文档核对已确认 61 个编号连续，并在 ZIP 中找到会话摘录、贡献记录及主要验证索引。本次核对范围为日志、佐证文本和证据位置，业务测试及视频校验的执行日期、版本和结果依各份原始记录填写。
- docs/AI关键会话摘录.md 载明，11 月 13 日分析会话原记录尚未定位。分析阶段 8 条保留原有用户引文和会话定位，完整会话证据仍待补齐。前 33 条累计 10 条的数字是按现有正文决定类型统计。
- 真人接手、真实使用效果及课程实验 A/B 的完成情况，按各自原始资料核对。变更案例的输入按实际反馈与独立模拟分别注明。后续补证时保留原决定日期及原测试日期。

# 分析阶段

项目为「课题组 GPU 预约与排队系统」。本节在 2026-11-15 根据原分析对话追溯补录，实际决定日期为 2026-11-13。按用户作出决定的北京时间排序，连续编号为 DEC-001 至 DEC-026。后续阶段继续从 DEC-027 编号。

## 记录要求与统计

- 已形成 26 条分析阶段决定，其中接受 18 条、否决 1 条、实质修改 7 条。否决或实质修改合计 8 条。
- 否决记录为 DEC-004。实质修改记录为 DEC-005、DEC-007、DEC-015、DEC-016、DEC-017、DEC-022、DEC-023。
- 每条保留原日期、AI 原建议、用户原话、判断依据、最终改动、备选或差异、落地位置及验证方式。决定状态与验证状态分别记录。
- 原对话为「bmad-分析」，会话编号 `01a1d442-1440-7dd2-a67c-8ef81d56e5a3`。来源时间用于定位消息，用户引文逐字取自原记录，原文中的 Markdown 标记可保留。AI 原建议明确注明是推荐、备选还是待定项。
- 采用 AI 推荐并排除备选时按接受记录。对原稿增加实际行为、边界或交付约束时按实质修改记录。DEC-004 的否决对象是 AI 展示的备选。
- 分析报告已形成书面规则，实际功能、性能和使用效果按测试或演练后填写。课程案例、课程参数及目标继续按报告中的假设与验收目标处理。

## 决定顺序索引

| 第几条 | 决策编号 | 原讨论时间（北京时间） | 主题 | 用户决定 |
| --- | --- | --- | --- | --- |
| 第 1 条 | DEC-001 | 2026-11-13 19:16:29 | 以判断完整时段的已知冲突作为首要目标 | 接受 |
| 第 2 条 | DEC-002 | 2026-11-13 19:19:06 | 限定一个课题组并允许身份兼任 | 接受 |
| 第 3 条 | DEC-003 | 2026-11-13 19:28:50 | 管理员调整他人安排须确认并回避自身利益 | 接受 |
| 第 4 条 | DEC-004 | 2026-11-13 19:37:07 | 否决实时剩余显存查询的第一版备选 | 否决 |
| 第 5 条 | DEC-005 | 2026-11-13 19:40:51 | 否决风险存在时突出“未发现已登记冲突”的展示 | 实质修改 |
| 第 6 条 | DEC-006 | 2026-11-13 19:51:35 | 确定查询时间边界及估计时效参数 | 接受 |
| 第 7 条 | DEC-007 | 2026-11-13 21:27:41 | 把查询快照复检和多问题优先级补为明确规则 | 实质修改 |
| 第 8 条 | DEC-008 | 2026-11-13 21:45:43 | 采用 7 天预约窗口和单次 480 分钟上限 | 接受 |
| 第 9 条 | DEC-009 | 2026-11-13 21:47:48 | 允许本人多笔安排但确认时段不能重叠 | 接受 |
| 第 10 条 | DEC-010 | 2026-11-13 21:54:36 | 交接受阻解除后重新起算 15 分钟宽限期 | 接受 |
| 第 11 条 | DEC-011 | 2026-11-13 22:04:02 | 续用计入累计上限并受有效等待约束 | 接受 |
| 第 12 条 | DEC-012 | 2026-11-13 22:08:28 | 按适配空档分配并预留完整领取窗口 | 接受 |
| 第 13 条 | DEC-013 | 2026-11-13 22:14:18 | 领取与取消并发以首次成功确认为准 | 接受 |
| 第 14 条 | DEC-014 | 2026-11-13 22:22:57 | 以通知可见起算领取窗口并限定处理超时 | 接受 |
| 第 15 条 | DEC-015 | 2026-11-13 22:30:43 | 补齐立即使用的交接检查 | 实质修改 |
| 第 16 条 | DEC-016 | 2026-11-13 22:45:12 | 把登记截止明确到收到请求的时刻 | 实质修改 |
| 第 17 条 | DEC-017 | 2026-11-13 22:50:24 | 将释放丢响应的重试从待定补为幂等结果 | 实质修改 |
| 第 18 条 | DEC-018 | 2026-11-13 22:53:13 | 维护或故障期间暂停新等待并保留原队列 | 接受 |
| 第 19 条 | DEC-019 | 2026-11-13 22:55:49 | 计划维护方案先协调复检再生效 | 接受 |
| 第 20 条 | DEC-020 | 2026-11-13 22:59:47 | 核实后允许管理员代登记释放并区分两类时间 | 接受 |
| 第 21 条 | DEC-021 | 2026-11-13 23:07:13 | 采用可复跑的并发、权限、性能与接手验收 | 接受 |
| 第 22 条 | DEC-022 | 2026-11-13 23:10:25 | 补齐 AI 交付度量中遗漏的课程材料 | 实质修改 |
| 第 23 条 | DEC-023 | 2026-11-13 23:14:43 | 为里程碑增加实施前检查和变更影响分析 | 实质修改 |
| 第 24 条 | DEC-024 | 2026-11-13 23:22:02 | 采用目标模拟与接手后日常维护演练 | 接受 |
| 第 25 条 | DEC-025 | 2026-11-13 23:28:13 | 采用两处反例补充并将三张图写入报告 | 接受 |
| 第 26 条 | DEC-026 | 2026-11-13 23:38:24 | 确认第一阶段报告正式交付并保留待验证状态 | 接受 |

## 逐条记录

### 第 1 条 · DEC-001 · 以判断完整时段的已知冲突作为首要目标

**交付复核**　FR-001、FR-003。对应功能已找到测试定义 `devices.test_search.DeviceSearchTests.test_scheduled_crosses_year` 和原始成功日志第 90 行。按 `FR-001` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 19:16:29，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（19:15:56）为 AI 根据两小时训练案例梳理了计划分散、预计结束不确定和等待信息不完整，并请用户排列目标优先级。
- **用户决定**为 **接受**。原话为「请把这个结果作为首要目标，等待情况和减少询问作为关联目标。」
- **判断依据**为 用户说明，先判断哪张卡值得等、大概何时能用，才能安排实验。
- **备选与变化**为 本轮比较目标优先级，未提出需要选定的技术实现。对完整时段的判断以登记信息和风险提示为依据。
- **最终改动**为 首要目标是帮助组员判断所需时段有没有已知冲突。等待展示和减少反复询问作为关联目标，实际效果待验证。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 2 节、第 8.4 节。
- **验证方式**为 第 8.4 节模拟两张卡，要求参与者分别说出冲突或待确认状态、依据和下一步。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 19:15:56 的 AI 回复与 2026-11-13 19:16:29 的用户决定。

### 第 2 条 · DEC-002 · 限定一个课题组并允许身份兼任

**交付复核**　FR-028。对应功能已找到测试定义 `accounts.tests.AuthTests.test_member_login_and_current_account` 和原始成功日志第 106 行。按 `FR-028` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 19:19:06，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（19:18:09）为 AI 请用户确认直接使用者、服务范围，以及管理员是否可能同时用卡。
- **用户决定**为 **接受**。原话为「管理员身份本身不增加用卡优先级。」
- **判断依据**为 用户将单个课题组及学生、老师和 GPU 管理员明确为第一版课程设定。
- **备选与变化**为 本轮未选择跨课题组共享。账号准入和角色授予的具体方式留到后续阶段。
- **最终改动**为 只服务本课题组。组员和管理员可由同一账号兼任，管理员用卡时遵守普通组员规则。外部人员、跨课题组共享和访客使用列入范围外。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 4 节、第 5.1 节、第 9.1 节。
- **验证方式**为 以兼任账号提交用卡申请，核对没有身份优先。AUTH-01、AUTH-02 使用预配角色验证业务权限。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 19:18:09 的 AI 回复与 2026-11-13 19:19:06 的用户决定。

### 第 3 条 · DEC-003 · 管理员调整他人安排须确认并回避自身利益

**交付复核**　FR-027。对应功能已找到测试定义 `devices.test_coordination.ArrangementCoordinationTests.test_ac07_actual_transfer_and_lock_time_recusal` 和原始成功日志第 58 行。按 `FR-027` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 19:28:50，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（19:27:41）为 AI 比较管理员协调与直接裁决，建议调整他人安排前取得受影响组员确认，并对自身用卡进行回避。
- **用户决定**为 **接受**。原话为「只有一名管理员时，也要取得受影响组员确认，不能自行调整让自己优先。」
- **判断依据**为 用户要求保留调整原因、变更前后内容和确认结果，未达成一致时保留原安排继续协调。
- **备选与变化**为 本轮展示过按规则直接裁决的备选，最终采用协调确认。通知和说明原因不能代替组员确认。
- **最终改动**为 管理员先提出方案，相关组员确认后执行。涉及自身用卡时优先交其他管理员协调。故障可先登记不可用，后续改排仍守确认规则。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 5.5、5.6 节，第 6.2.5 节。
- **验证方式**为 MAINT-03、COORD-03 验证未回复和不同意时原安排有效。AUTH-02 核对代办边界及留痕。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 19:27:41 的 AI 回复与 2026-11-13 19:28:50 的用户决定。

### 第 4 条 · DEC-004 · 否决实时剩余显存查询的第一版备选

**交付复核**　FR-002。对应功能已找到测试定义 `devices.test_search.DeviceSearchTests.test_decimal_minimum_and_missing_memory` 和原始成功日志第 73 行。按 `FR-002` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 19:37:07，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（19:36:10）为 AI 建议按管理员登记的单张 GPU 总显存筛选，同时展示查询当前剩余可用显存的另一种口径，并说明其需要实时信息来源。
- **原输出摘录**为「另一种口径是查询时的剩余可用显存」。
- **用户决定**为 **否决**。原话为「GPU 当前还剩多少可用显存，先不接入实时查询。」
- **判断依据**为 用户明确将筛选口径限定为登记的单卡总显存，结合安排判断冲突。实时来源的具体成本没有进一步量化。
- **备选与变化**为 否决对象是 AI 展示的实时查询备选。AI 当轮推荐的登记总显存方案获采用。
- **最终改动**为 采用登记总显存。实时剩余显存查询列为第一版范围外，结果仍展示具体 GPU、型号、服务器和安排。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.1 节、第 9.1 节。
- **验证方式**为 FIND-01 验证 16.5 GB 门槛的筛选。FIND-11 验证缺总显存资料时单列待补充。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 19:36:10 的 AI 回复与 2026-11-13 19:37:07 的用户决定。

### 第 5 条 · DEC-005 · 否决风险存在时突出“未发现已登记冲突”的展示

**交付复核**　FR-003。对应功能已找到测试定义 `devices.test_availability.DeviceAvailabilityTests.test_status_priority_preserves_all_match_ids_and_reasons` 和原始成功日志第 141 行。按 `FR-003` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 19:40:51，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（19:39:36）为 AI 原建议同时显示“未发现已登记冲突”和预计结束晚于计划开始的风险说明。
- **原输出摘录**为「建议同时显示：**“未发现已登记冲突”**」。
- **用户决定**为 **实质修改**。原话为「需确认，可能无法按计划开始」。
- **判断依据**为 用户要求查询者先看到无法按计划开始的风险，再展开登记时段没有重叠的事实和估计依据。
- **备选与变化**为 原先将“未发现已登记冲突”并列显示的表达被用户实质改为风险优先。改变的是页面结论和判断顺序。
- **最终改动**为 有预计释放风险时，顶部改为“需确认，可能无法按计划开始”，详情保留预计值、独立更新时间、姓名和登记时段。预计值更新只更新估计，续用另申请。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.1 节、第 6.2.2 节。
- **验证方式**为 FIND-09 验证登记 14:00–15:00、预计 15:30、查询 15:10–17:10 时的顶部和详情。USE-01 核对修改估计不延长确认时段。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 19:39:36 的 AI 回复与 2026-11-13 19:40:51 的用户决定。

### 第 6 条 · DEC-006 · 确定查询时间边界及估计时效参数

**交付复核**　FR-001、FR-004。对应功能已找到测试定义 `devices.test_search.DeviceSearchTests.test_scheduled_crosses_year` 和原始成功日志第 90 行。按 `FR-001` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 19:51:35，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（19:50:30）为 AI 建议允许跨日、跨月和跨年，完整显示起止时间，并请用户选择找卡是否设置跨度上限。前轮讨论预计值较旧阈值和首尾相接。
- **用户决定**为 **接受**。原话为「找卡阶段暂不设置“最远查询日期”和“单次使用时长”的业务上限。」
- **判断依据**为 用户将查询范围和申请限制分开，申请公平性参数留到申请环节讨论。
- **备选与变化**为 本轮列出设置查询上限或暂不设上限两种口径，采用后者。技术可表达范围留到 PRD 或架构明确。
- **最终改动**为 允许跨日、跨月、跨年，首尾相接无重叠，统一北京时间。预计值满 2 小时提示较旧，预计结束已到但未释放优先提示。查询不设上述业务上限，申请限制在查询结果提示。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.1 节。
- **验证方式**为 FIND-04 至 FIND-08 覆盖时间重叠、跨日跨年、2 小时等号和预计结束已到。FIND-13、FIND-14 覆盖无效输入。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 19:50:30 的 AI 回复与 2026-11-13 19:51:35 的用户决定。 补充依据为2026-11-13 19:46:14、2026-11-13 19:48:45的用户发言。

### 第 7 条 · DEC-007 · 把查询快照复检和多问题优先级补为明确规则

**交付复核**　FR-006。对应功能已找到测试定义 `devices.test_reservations.ScheduledReservationTests.test_30_live_http_races_preserve_order_and_refresh` 和原始成功日志第 707 行。按 `FR-006` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 21:27:41，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（19:57:00）为 AI 提交 FIND-01 至 FIND-16 审阅稿，输出包含查询起止时间，并把“查询后信息变化的处理”和多问题展示顺序留为未定。
- **原输出摘录**为「查询后信息变化的处理」。
- **用户决定**为 **实质修改**。原话为「申请提交时也要重新检查资源和时段，避免按旧结果确认申请。」
- **判断依据**为 用户明确希望避免按旧查询结果确认申请，并让组员先看到最重要的问题。
- **备选与变化**为 原稿的未决事项变成必须执行的提交检查和固定展示顺序，增加了可验收的行为约束。
- **最终改动**为 新增本次查询时间、刷新或改条件重新查询、提交按最新状态复检。顶部依设备不可用、存在已登记冲突、信息需确认排序，详情保留全部原因，只有无冲突且无风险才显示未发现已登记冲突。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.1 节、第 6.2.2 节。
- **验证方式**为 FIND-17 验证查询后新增预约或预留。FIND-18 验证维护、重叠和预计风险同时存在时的顶部与详情。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 19:57:00 的 AI 回复与 2026-11-13 21:27:41 的用户决定。

### 第 8 条 · DEC-008 · 采用 7 天预约窗口和单次 480 分钟上限

**交付复核**　FR-006、FR-007。对应功能已找到测试定义 `devices.test_reservations.ScheduledReservationTests.test_30_live_http_races_preserve_order_and_refresh` 和原始成功日志第 707 行。按 `FR-006` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 21:45:43，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（21:43:29）为 AI 建议从提交时刻滚动计算最远 7 天预约窗口，提前预约和立即使用单次最多 8 小时。
- **用户决定**为 **接受**。原话为「恰好 480 分钟可以提交。」
- **判断依据**为 作为第一版课程设计参数采用，实际适用性待验证。
- **备选与变化**为 用户采用 AI 推荐值，未另行选定其他数值。找卡查询仍沿用更宽的查询范围。
- **最终改动**为 第 7 天同一时刻可作为预约开始，结束可越过该窗口。两类申请及转等待共用 480 分钟上限，表单先提示限制，超限保留输入。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.2 节。
- **验证方式**为 APPLY-03 验证第 7 天同一时刻和超出 1 分钟，以及 480/481 分钟边界。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 21:43:29 的 AI 回复与 2026-11-13 21:45:43 的用户决定。

### 第 9 条 · DEC-009 · 允许本人多笔安排但确认时段不能重叠

**交付复核**　FR-006。对应功能已找到测试定义 `devices.test_reservations.ScheduledReservationTests.test_30_live_http_races_preserve_order_and_refresh` 和原始成功日志第 707 行。按 `FR-006` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 21:47:48，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（21:46:45）为 AI 展示仅一笔有效申请、允许多笔但本人时段不重叠、仅按 GPU 检查三种做法，推荐第二种。
- **用户决定**为 **接受**。原话为「同一组员可以有多笔已确认的用卡安排，但这些时段不能重叠。」
- **判断依据**为 用户说明，既能保留下午预约，也能利用此前空档做短实验。
- **备选与变化**为 一笔限制会挡住前面的空档，仅按 GPU 检查则允许同人同时占多卡。用户采用第二种，计为接受推荐。
- **最终改动**为 提交时同时检查目标 GPU 占用和本人其他确认时段。12:00–14:00 可与 14:00–16:00 相接，12:00–15:00 则提示本人 14:00–15:00 重叠并保留输入。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 5.3 节、第 6.2.2 节。
- **验证方式**为 APPLY-06 核对跨 GPU 的本人重叠及首尾相接。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 21:46:45 的 AI 回复与 2026-11-13 21:47:48 的用户决定。

### 第 10 条 · DEC-010 · 交接受阻解除后重新起算 15 分钟宽限期

**交付复核**　FR-010。对应功能已找到测试定义 `devices.test_starts.ReservationStartTests.test_scan_deadline_and_post_expiry_obstruction` 和原始成功日志第 737 行。按 `FR-010` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 21:54:36，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（21:53:33）为 AI 在一般 15 分钟宽限期基础上比较前序占用的处理，并建议登记开始时复检预约、时间窗口和交接条件。
- **用户决定**为 **接受**。原话为「如果故障和释放待核实同时存在，等**两个问题都解除**后再起算。」
- **判断依据**为 用户确认不能将设备故障或释放待核实造成的阻碍按普通迟到处理。
- **备选与变化**为 一般宽限期适用于可以交接的情况。前序占用、故障、释放待核实使用例外起点，多个阻碍取全部解除时刻。
- **最终改动**为 原预约有效期内，全部交接阻碍解除后起算最多 15 分钟，最迟到原结束时间。持续受阻到期时按原因记录未能开始，原结束时间保持。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.2 节。
- **验证方式**为 START-01 至 START-04、COORD-02 覆盖一般逾期、晚释放、双阻碍和恢复后的截止。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 21:53:33 的 AI 回复与 2026-11-13 21:54:36 的用户决定。 补充依据为2026-11-13 21:51:29、2026-11-13 21:52:46的用户发言。

### 第 11 条 · DEC-011 · 续用计入累计上限并受有效等待约束

**交付复核**　FR-012。对应功能已找到测试定义 `devices.test_extensions.ExtensionTests.test_original_reservation_duration_and_cumulative_limit` 和原始成功日志第 203 行。按 `FR-012` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:04:02，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:03:23）为 AI 建议同一安排的初始时长与历次续用共计最多 480 分钟，并比较有等待者时允许续用和优先等待者。
- **用户决定**为 **接受**。原话为「第一版提交续用时，如果同一张 GPU 已有其他组员的有效等待记录，续用就不通过。」
- **判断依据**为 用户要求已有等待者时保留原时段结束后的交接机会。累计上限按确认时长，迟到不增加额度。
- **备选与变化**为 没有后续已确认预约也不能绕过有效等待限制。单次续用的新增区间仍检查维护、GPU 及本人安排。
- **最终改动**为 结束前提交续用，复检新增时段和累计时长。同卡存在其他人的有效等待时拒绝续用，保留原结束时间和输入。受影响的等待不计入该项有效等待。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.2、6.2.3 节。
- **验证方式**为 USE-03 至 USE-07 覆盖时段冲突、累计额度、有效等待、提交截止和维护故障。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:03:23 的 AI 回复与 2026-11-13 22:04:02 的用户决定。 补充依据为2026-11-13 22:01:16、2026-11-13 22:02:41、2026-11-13 22:15:37的用户发言。

### 第 12 条 · DEC-012 · 按适配空档分配并预留完整领取窗口

**交付复核**　FR-016、FR-017。对应功能已找到测试定义 `devices.test_matching.GapMatchingTests.test_ac01_actual_recheck_gap_1530_to_1600` 和原始成功日志第 585 行。按 `FR-016` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:08:28，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:07:43）为 AI 建议每人全组最多一笔等待，按先登记且能用当前空档者分配，并比较排到即计时与给 10 分钟领取窗口。
- **用户决定**为 **接受**。原话为「分配前要检查连续空档能否容纳**领取窗口加完整用卡时长**。」
- **判断依据**为 用户接受短空档先给能用的人，前面被跳过者保序，同时确保领取者能用满申请时长。
- **备选与变化**为 比较过一直等待队首和让后续适配者使用，以及排到立即计时和领取后计时。采用适配者先分配、成功领取后计时。
- **最终改动**为 组员主动确认才入队，全组每人一笔。按登记时间、同时间按序号排序。匹配须能容纳 10 分钟窗口加完整时长，空档不足则跳过保序。窗口最终从通知可见起算，见 DEC-014。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.3 节。
- **验证方式**为 QUEUE-01 至 QUEUE-04 核对名额、短空档保序、并列排序和领取起止。申请 30 分钟时 35 分钟空档跳过，40 分钟通过时长检查。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:07:43 的 AI 回复与 2026-11-13 22:08:28 的用户决定。 补充依据为2026-11-13 22:05:38、2026-11-13 22:06:59、2026-11-13 22:25:00的用户发言。

### 第 13 条 · DEC-013 · 领取与取消并发以首次成功确认为准

**交付复核**　FR-018、FR-019。对应功能已找到测试定义 `devices.test_claims.ClaimTests.test_ac03_04_11_12_http_unique_use_idempotence_and_readonly_original_result` 和原始成功日志第 54 行。按 `FR-018` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:14:18，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:13:53）为 AI 建议同一分配只产生一个最终结果，领取处理中允许取消先成功。
- **用户决定**为 **接受**。原话为「以系统最先成功确认的操作为准」。
- **判断依据**为 用户确认处理中只表示复检尚未完成，最终状态必须与先成功的操作一致。
- **备选与变化**为 比较两种成功顺序。请求先发出不直接决定业务结果。
- **最终改动**为 领取先确认则登记使用中，后续取消引导结束使用。取消先确认则立即解预留并重匹配，迟到领取提示资格已结束。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.3 节、第 7.1 节。
- **验证方式**为 QUEUE-06 和 CONS-02 验证领取先确认、取消先确认、领取处理中取消先确认。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:13:53 的 AI 回复与 2026-11-13 22:14:18 的用户决定。

### 第 14 条 · DEC-014 · 以通知可见起算领取窗口并限定处理超时

**交付复核**　FR-017、FR-020。对应功能已找到测试定义 `devices.test_claim_publication.ClaimPublicationTests.test_ac20_no_notification_at_six_seconds_is_failure_with_original_readiness_fact` 和原始成功日志第 160 行。按 `FR-017` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:22:57，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:22:19）为 AI 建议预留与站内通知一起确认，通知可见起算 10 分钟；领取处理最多保留预留 30 秒，超时保序回队。
- **用户决定**为 **接受**。原话为「10 分钟从通知可见时起算」。
- **判断依据**为 用户要求通知生成失败时解除预留，保存结果不明时先核查，避免重复通知、窗口重置和迟到结果重复确认。
- **备选与变化**为 通知生成失败和保存结果不明分别处理。10 分钟领取超时与 30 秒处理超时产生不同的等待结果。
- **最终改动**为 领取未在截止前发起有效请求则标领取超时、结束本次等待并释放名额。有效请求处理中满 30 秒仍未成功，则结束本次分配、解预留并保序回队，原等待继续占名额。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.3、6.2.4 节。
- **验证方式**为 QUEUE-04、QUEUE-07、QUEUE-08 验证可见时刻、通知失败、恰到领取截止及 15:09:58 至 15:10:28 的处理超时和迟到结果。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:22:19 的 AI 回复与 2026-11-13 22:22:57 的用户决定。

### 第 15 条 · DEC-015 · 补齐立即使用的交接检查

**交付复核**　FR-007。对应功能已找到测试定义 `devices.test_immediate.ImmediateUseTests.test_handoff_ignores_estimates_and_respects_contact_visibility` 和原始成功日志第 271 行。按 `FR-007` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:30:43，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:30:14）为 AI 的跨环节表明确提前预约登记开始和排队领取的交接检查，申请栏将立即使用概括为通过即登记使用中。
- **原输出摘录**为「立即使用通过即登记为“使用中”」。
- **用户决定**为 **实质修改**。原话为「立即使用也必须通过设备交接检查。」
- **判断依据**为 用户指出，前一位确认时段到期而未释放时，即使没有预约重叠也不能直接开始。
- **备选与变化**为 给立即使用增加明确的必经判断，防止仅按时段无重叠确认。
- **最终改动**为 提前预约登记开始、立即使用和排队领取执行同一交接规则。无法交接则拒绝登记开始，提示前一位尚未释放并保留输入。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.1、6.2.2、6.2.4 节。
- **验证方式**为 APPLY-10 及 FIND-21 联动验证无时段重叠但仍未释放。组内查询与最终用卡记录保持一致。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:30:14 的 AI 回复与 2026-11-13 22:30:43 的用户决定。

### 第 16 条 · DEC-016 · 把登记截止明确到收到请求的时刻

**交付复核**　FR-010。对应功能已找到测试定义 `devices.test_starts.ReservationStartTests.test_scan_deadline_and_post_expiry_obstruction` 和原始成功日志第 737 行。按 `FR-010` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:45:12，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:44:13）为 AI 的 START-01 至 START-06 审阅稿使用“到截止仍未登记”描述逾期，没有独立覆盖请求接收恰好到截止的例子。
- **原输出摘录**为「到截止仍未登记且无交接阻碍」。
- **用户决定**为 **实质修改**。原话为「如果在 **14:40:00** 才收到请求，且设备已经可以交接，就提示宽限期已过，按逾期规则释放剩余预约时段。」
- **判断依据**为 用户要求将 14:39:59 和 14:40:00 两个相邻时刻区分，形成可重复的边界验收。
- **备选与变化**为 原稿的一般逾期描述补为严格的接收时刻判据，影响截止附近请求是否允许继续复检。
- **最终改动**为 登记截止为 14:40 时，14:39:59 收到可继续复检；14:40:00 才收到且设备可交接则逾期并释放剩余时段。登记成功也不延长原确认结束时间。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.2 节。
- **验证方式**为 新增 START-07，分别记录两笔独立测试的接收时间、提交反馈、最终状态和原结束时间。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:44:13 的 AI 回复与 2026-11-13 22:45:12 的用户决定。

### 第 17 条 · DEC-017 · 将释放丢响应的重试从待定补为幂等结果

**交付复核**　FR-013、FR-029。对应功能已找到测试定义 `devices.test_uses.DeviceUseTests.test_concurrent_release_replays_single_result_on_independent_connections` 和原始成功日志第 746 行。按 `FR-013` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:50:24，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:49:45）为 AI 的 END-01 至 END-06 审阅稿已定义释放时刻和提醒，但把释放结果不明时的重试反馈留为待细化。
- **原输出摘录**为「重试反馈列为待细化」。
- **用户决定**为 **实质修改**。原话为「同一次释放只触发一次队列匹配。」
- **判断依据**为 用户用 15:30 成功、15:31 因未收到反馈而重试的例子，要求保留首次成功时间并避免重复分配。
- **备选与变化**为 拒绝将页面重试解释为新的释放事件。预约与立即申请的其他重试问题继续按各自待定项处理。
- **最终改动**为 同一用卡记录释放已成功时，重试返回“已于 15:30 登记释放”，原释放时间保留，同一次释放只触发一次队列匹配。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.2 节。
- **验证方式**为 新增 END-07，核对两次提交、同一记录的释放时间、队列匹配事件及预留结果。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:49:45 的 AI 回复与 2026-11-13 22:50:24 的用户决定。

### 第 18 条 · DEC-018 · 维护或故障期间暂停新等待并保留原队列

**交付复核**　FR-021。对应功能已找到测试定义 `devices.test_fault_recovery.FaultRecoveryTests.test_ac04_07_20_21_maintenance_with_ready_allocation_at_1600` 和原始成功日志第 244 行。按 `FR-021` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:53:13，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:52:46）为 AI 排队审阅稿保留设备不可用期间能否新增等待的待定项，请用户给出第一版规则。
- **用户决定**为 **接受**。原话为「暂停接受该卡的新等待申请」。
- **判断依据**为 用户要求先显示维护或故障原因并保留时长，设备恢复后原队列按原顺序继续，新申请按实际成功时间入队。
- **备选与变化**为 本轮确定待定项。AI 当轮没有推荐接受新等待，因此此条计为接受确认，不计为否决 AI 推荐。
- **最终改动**为 不可用期间拒绝新等待。原有等待标受影响、占名额、暂停分配且保序。设备恢复且可交接后恢复原等待，新申请在其后正常登记。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.3、6.2.5 节。
- **验证方式**为 QUEUE-09、QUEUE-10 及 FAULT-02 验证暂停、保序恢复、新申请成功与输入保留。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:52:46 的 AI 回复与 2026-11-13 22:53:13 的用户决定。

### 第 19 条 · DEC-019 · 计划维护方案先协调复检再生效

**交付复核**　FR-023、FR-024。对应功能已找到测试定义 `devices.test_maintenance_preview.MaintenancePreviewTests.test_confirmed_use_overlap_survives_earlier_estimated_end` 和原始成功日志第 514 行。按 `FR-023` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:55:49，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:54:29）为 AI 展示管理员拟维护 16:00–18:00、已有 17:00–19:00 预约的影响预览与协调，建议冲突未解决前先保存方案。
- **用户决定**为 **接受**。原话为「拟维护时段也暂不参与冲突检查。」
- **判断依据**为 用户要求未回复或不同意时保留原预约，取得全部确认后再按最新状态一次完成调整和维护生效。
- **备选与变化**为 采用保存拟方案后协调。拟维护和已生效维护在时段判断中有不同作用。
- **最终改动**为 未回复为待确认，不同意为争议。复检发现调整目标已被占用则保留原安排，修改方案后由新受影响组员重新确认。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 5.4 节、第 6.2.5 节。
- **验证方式**为 MAINT-01 至 MAINT-04 覆盖影响预览、确认生效、未回复或争议、协调期间新增冲突。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:54:29 的 AI 回复与 2026-11-13 22:55:49 的用户决定。

### 第 20 条 · DEC-020 · 核实后允许管理员代登记释放并区分两类时间

**交付复核**　FR-026。对应功能已找到测试定义 `devices.test_release_verification.ReleaseVerificationTests.test_ac04_14_15_auth02_four_branches_three_rounds_preserve_use_and_release` 和原始成功日志第 656 行。按 `FR-026` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 22:59:47，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（22:59:05）为 AI 建议由管理员线下核实任务及 GPU 状态、留存核实依据，并请用户决定是否允许代登记释放。
- **用户决定**为 **接受**。原话为「如果已经有释放记录，就保留原释放时间，单独记录核实完成时间。」
- **判断依据**为 用户允许处理使用者忘记登记的情况，要求实际状态清楚且代办责任可追溯。
- **备选与变化**为 代登记仅处理已核实释放，调整他人预约与队列仍需相关组员确认。
- **最终改动**为 确认任务结束且 GPU 腾出后可代登记，记录原使用者、管理员、核实依据及代登记成功时间。已有释放时不改原时间；不清楚时保持释放待核实。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 6.2.5 节、第 7.2 节。
- **验证方式**为 COORD-04、AUTH-02 核对 16:12 代登记后最迟 16:27 前开始，原确认结束仍为 17:00。FAULT-04 验证故障恢复仍需交接确认。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 22:59:05 的 AI 回复与 2026-11-13 22:59:47 的用户决定。 补充依据为2026-11-13 22:57:50的用户发言。

### 第 21 条 · DEC-021 · 采用可复跑的并发、权限、性能与接手验收

**交付复核**　NFR-001、NFR-002、NFR-003、NFR-004。可复核的对应材料为 `docs/requirements-evidence.md`。


- **原决定时间**为 2026-11-13 23:07:13，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（23:05:49）为 AI 提出重叠预约与领取取消的重复测试、权限对照、固定数据并发找卡，以及让未参与开发者修改领取参数并恢复的接手场景。
- **用户决定**为 **接受**。原话为「先作为课程验收目标写入简报，实际结果等测试后再填。」
- **判断依据**为 用户要求逐请求留证、固定环境与数据，并将目标与实测结果分开。
- **备选与变化**为 硬件按实际测试环境记录。AI 示例硬件不是新增交付门槛。测试结果执行后填写。
- **最终改动**为 CONS-01 30 轮；CONS-02 三种各 15 轮；权限每分支 3 次，五类缺陷均 0。30 账号、4 服务器、16 GPU、1000 条预约用卡和 20 等待记录，10 人共 600 次查询，每轮成功 P95 ≤ 2 秒，达到 5 秒超时，超时失败均 0。接手在依赖就绪环境 60 分钟内完成 10→12→10 分钟改参和复跑。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 7.1 至 7.4 节。
- **验证方式**为 按第 7.1 至 7.4 节执行，保留请求编号、业务快照、每轮性能记录、参数差异及接手文档缺口。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 23:05:49 的 AI 回复与 2026-11-13 23:07:13 的用户决定。 补充依据为2026-11-13 23:04:43的用户发言。

### 第 22 条 · DEC-022 · 补齐 AI 交付度量中遗漏的课程材料

**交付复核**　课程过程。可复核的对应材料为 `docs/课程十项核对.md`。该材料用于核对交付口径与现有记录，课堂日期和独立参与者结果按原始证据填写。


- **原决定时间**为 2026-11-13 23:10:25，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（23:09:25）为 AI 原交付表列需求简报、架构、故事、可运行版本、接手文档及验收证据，尚未逐项列全课程过程与决策复盘材料。
- **原输出摘录**为「需求简报、架构说明、史诗与用户故事」。
- **用户决定**为 **实质修改**。原话为「并补齐课程讲义里的交付清单。」
- **判断依据**为 用户要求按课程材料核对齐全性，明确版本对应和接手复跑，并突出决策与复盘要求。
- **备选与变化**为 保留原核对分工，扩大清单覆盖和可查证内容。后续材料仍按实际完成状态登记。
- **最终改动**为 补入 PRD、project-context、sprint-status、decision-log、retrospective、README 与 10 分钟录屏。至少 3 史诗、12 故事；决策至少 15 条且至少 5 条否决或实质修改；复盘包含度量及两个必做实验分析。仓库清单标位置。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 8.1、8.2 节，README.md，decision-log.md。
- **验证方式**为 按第 8.1 节及 README 清单核对文件、位置、版本和证据。逐条检查本日志的原建议、用户判断及变化。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 23:09:25 的 AI 回复与 2026-11-13 23:10:25 的用户决定。

### 第 23 条 · DEC-023 · 为里程碑增加实施前检查和变更影响分析

**交付复核**　课程过程。可复核的对应材料为 `_bmad-output/planning-artifacts/iteration-plan.md`。该材料用于核对交付口径与现有记录，课堂日期和独立参与者结果按原始证据填写。


- **原决定时间**为 2026-11-13 23:14:43，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（23:12:32）为 AI 原四周表的第 2 周列架构、上下文、故事及迭代计划，第 3 周列核心流程演示、验收数据与复跑步骤。
- **原输出摘录**为「三个模块的核心流程可端到端演示，具备验收数据和复跑步骤」。
- **用户决定**为 **实质修改**。原话为「第 2 周完成架构、项目上下文、史诗与用户故事及迭代计划，并通过实施前检查。」
- **判断依据**为 用户按课程安排补充两个阶段核对点，完成时间以实际核对通过为准，延期保留原截止和原因。
- **备选与变化**为 增加了可核对的阶段完成条件，AI 原表的演示和文档任务继续保留。
- **最终改动**为 第 2 周增加实施前检查，第 3 周增加变更影响分析。四个里程碑全部按时完成。采用已登记释放且可交接到通知可见 5 秒内的业务交接目标，无合格者单独记录。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 8.3 节。
- **验证方式**为 第 8.3 节按周记录计划、实际核对时间和产物。业务交接按释放事件与分配编号核对，通知可见起算领取窗口。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 23:12:32 的 AI 回复与 2026-11-13 23:14:43 的用户决定。

### 第 24 条 · DEC-024 · 采用目标模拟与接手后日常维护演练

**交付复核**　NFR-004、FR-022、FR-023。可复核的对应材料为 `docs/真人接手与使用者记录.md`。该材料用于核对交付口径与现有记录，课堂日期和独立参与者结果按原始证据填写。


- **原决定时间**为 2026-11-13 23:22:02，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（23:19:27）为 AI 建议 6 人辨别两张卡的冲突与释放风险，并提出接手后登记 GPU-C、安排维护和核对组员视图的三步演练。
- **用户决定**为 **接受**。原话为「日常维护演练单独记录耗时」。
- **判断依据**为 用户保持 60 分钟为接手门槛，日常维护按三步独立完成且结果一致验收。模拟中正确提出联系使用者不算向测试人员求助。
- **备选与变化**为 独立答对与有协助分开记录。日常维护不另设 60 分钟上限，耗时单列。
- **最终改动**为 模拟至少 5 人独立答对两卡，至少 5 人在 2 分钟内完成，额外求助总计最多 1 次。日常维护验证登记信息、16:00–18:00 维护、17:00–19:00 的重叠和 18:00 相接，结果待演练。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 8.4、8.5 节。
- **验证方式**为 按第 8.4、8.5 节留逐人判断、耗时求助、GPU 与维护编号、两次查询及文档缺口。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 23:19:27 的 AI 回复与 2026-11-13 23:22:02 的用户决定。 补充依据为2026-11-13 23:18:22的用户发言。

### 第 25 条 · DEC-025 · 采用两处反例补充并将三张图写入报告

**交付复核**　FR-003、FR-016。对应功能已找到测试定义 `devices.test_availability.DeviceAvailabilityTests.test_status_priority_preserves_all_match_ids_and_reasons` 和原始成功日志第 141 行。按 `FR-003` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-13 23:28:13，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（23:27:10）为 AI 经反向多视角检查指出确认到期未释放的独立风险提示，以及立即使用遇新预留时重叠区间的验收缺口。
- **用户决定**为 **接受**。原话为「我确认采用两处验收补充。」
- **判断依据**为 用户要求两处规则同步进入详细需求和用例，三张图与正文一致，整稿一次完成审阅候选。
- **备选与变化**为 两处补充由 AI 提出后获用户接受，按接受计数。实测仍待验证。
- **最终改动**为 新增 FIND-21、APPLY-12，补强 APPLY-10 和 APPLY-05。到期未释放即使预计早于查询开始仍提示确认。新有效预留使 15:05–15:35 的立即申请显示类型和区间并保留输入。三张 Mermaid 图进入第 6.1、6.2.3、6.2.4 节。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) 第 3.2、6.1、6.2.1 至 6.2.4 节。
- **验证方式**为 核对 87 个验收编号和三张图的语法及规则对应。FIND-21、APPLY-10、APPLY-12 执行结果后填。
- **验证结果**为 已写入分析报告，功能测试、模拟或演练结果待执行后填写。
- **证据来源**为原分析对话 2026-11-13 23:27:10 的 AI 回复与 2026-11-13 23:28:13 的用户决定。

### 第 26 条 · DEC-026 · 确认第一阶段报告正式交付并保留待验证状态

**交付复核**　FR-001、NFR-004。可复核的对应材料为 `_bmad-output/planning-artifacts/product-brief.md`。


- **原决定时间**为 2026-11-13 23:38:24，分析阶段，2026-11-15 追溯补录。
- **AI 原建议**（23:37:20）为 AI 交付整稿修订候选、九项内容核对表、两处验收补充和三张图，说明原 85 个编号保留并新增 2 个。
- **用户决定**为 **接受**。原话为「状态改为 `final`」。
- **判断依据**为 用户明确确认该报告作为第一阶段交付稿，并要求继续保留待调研、待测试和 PRD 待决定标注。
- **备选与变化**为 本条确认分析阶段材料完成。实际业务效果和测试结果继续按各自证据状态填写。
- **最终改动**为 product-brief.md 状态为 final，标题为《课题组 GPU 预约与排队系统｜产品报告分析》。确认规则、87 个编号和三张图保留，后续 PRD、架构与故事按阶段推进。
- **落地位置**为 [product-brief.md](<_bmad-output/planning-artifacts/product-brief.md>) product-brief.md 全文，README.md。
- **验证方式**为 检查状态字段、九项章节、全部编号、三张图和未决事项标注。文档核对已完成，业务实测待执行。
- **验证结果**为 文档状态与内容核对已完成，业务测试和真实效果待验证。
- **证据来源**为原分析对话 2026-11-13 23:37:20 的 AI 回复与 2026-11-13 23:38:24 的用户决定。

# 项目上下文阶段

本阶段记录 2026-11-15 在「项目上下文」对话中作出的决定。具体时分秒未记录。定稿中的技术栈、十条工程约定和验收计划见 [project-context.md](<_bmad-output/planning-artifacts/project-context.md>)。

## 记录要求与统计

- 本阶段共 7 条决定，其中接受 5 条、实质修改 2 条。实质修改为 DEC-027、DEC-028。
- 含分析阶段共 33 条，其中接受 23 条、否决 1 条、实质修改 9 条。授权代选和直接指定的工程约定记录在本节末尾。
- 项目上下文已定稿。运行与验收结果在实施后补充。

## 决定顺序索引

| 第几条 | 决策编号 | 原讨论日期（北京时间） | 主题 | 用户决定 |
| --- | --- | --- | --- | --- |
| 第 27 条 | DEC-027 | 2026-11-15 | 选择 A，并改为前后端分离网页 | 实质修改 |
| 第 28 条 | DEC-028 | 2026-11-15 | 将真实业务闭环纳入正式故事交付 | 实质修改 |
| 第 29 条 | DEC-029 | 2026-11-15 | 开发可分端口，演示同源且资源预置本机 | 接受 |
| 第 30 条 | DEC-030 | 2026-11-15 | 使用 Django 数据库会话、Cookie 与 CSRF | 接受 |
| 第 31 条 | DEC-031 | 2026-11-15 | 共享接口与状态约定 | 接受 |
| 第 32 条 | DEC-032 | 2026-11-15 | 离线演示就绪检查 | 接受 |
| 第 33 条 | DEC-033 | 2026-11-15 | 故事验收证据与同版交付 | 接受 |

## 逐条记录

### 第 27 条 · DEC-027 · 选择 A，并改为前后端分离网页

**交付复核**　ADR-001、NFR-004。可复核的对应材料为 `_bmad-output/planning-artifacts/project-context.md`。


- **原决定时间**为 2026-11-15，第三轮技术方向选择。
- **AI 原建议**为采用 Python 3.13、Django 5.2 LTS、Django Templates 和 PostgreSQL 17，减少前端构建链及框架搭建工作。
- **用户决定**为 **实质修改**。原话为「A,但是我现在建议前后端分离开，然后还有一个，我们做成网页形式」。
- **判断依据**为用户明确选择 A，并指定前后端分离和浏览器网页形式。进一步理由未记录。
- **备选与变化**为原 A 使用 Django 模板，B 使用 Java/Spring Boot 服务端页面。将 A 的主业务页面改为独立前端后，需要额外处理构建、接口、会话和联调。B 提供应用内调度和 JAR 交付，初期学习成本较高。
- **最终改动**为采用 Python/Django 后端、PostgreSQL 和独立网页前端。后端按 ADR-001 至 ADR-005 落实事务、并发和权限。
- **落地位置**为 [project-context.md](<_bmad-output/planning-artifacts/project-context.md>) 的项目边界和工程约定 1。
- **验证方式**为在 Windows 上通过独立前端完成登录、查卡和预约，检查接口、持久状态及断网复跑。
- **验证结果**为已写入上下文，待实测。
- **证据来源**为本聊天 2026-11-15 第二轮 Party Mode 方案比较与第三轮用户回复。前轮对比参考 [Django 版本支持](https://www.djangoproject.com/download/)、[Spring Boot 系统要求](https://docs.spring.io/spring-boot/system-requirements.html) 和 [PostgreSQL Windows 安装](https://www.postgresql.org/download/windows/)。

### 第 28 条 · DEC-028 · 将真实业务闭环纳入正式故事交付

**交付复核**　FR-029、ADR-004。对应功能已找到测试定义 `devices.test_recovery.ApplicationRecoveryTests.test_read_is_readonly_retry_requires_owner_csrf_binding_and_exact_parameters` 和原始成功日志第 70 行。按 `FR-029` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-15，第五轮确认假设审计 T1。
- **AI 原建议**为先安排计划内技术闭环和能力样例，按结果调整分工。建议预算为一个工作日。
- **用户决定**为 **实质修改**。原话为「这个闭环计入正式故事和交付成果。当前先确定检查清单，实现安排进后续冲刺。」
- **判断依据**为用户要求技术验证产出直接计入课程交付，后续由 BMAD 智能体辅助开发。
- **备选与变化**为直接按功能并行开发可较早推进各模块，但联调风险暴露较晚。用户将独立样例改为真实业务交付，具体用时留给冲刺安排。
- **最终改动**为先贯通预配账号登录、查卡、提交预约、查看结果和丢响应后按原请求编号恢复。复用故事 1.1、1.3、1.4、2.1、2.2 和 2.10。
- **落地位置**为 [project-context.md](<_bmad-output/planning-artifacts/project-context.md>) 的正式业务闭环与失败预演复核。
- **验证方式**为使用真实浏览器、后端和 PostgreSQL，在事务提交后中断响应，按原编号查询及同参重试，核对原业务编号、确认时段和唯一记录。
- **验证结果**为故事和验收编号已对照，待后续冲刺实施。
- **证据来源**为本聊天 2026-11-15 第四轮假设审计与第五轮用户回复。对应 FR-029、ADR-004 和故事 2.10。

### 第 29 条 · DEC-029 · 开发可分端口，演示同源且资源预置本机

**交付复核**　ADR-001、NFR-004。可复核的对应材料为 `tests/evidence/course-quality/offline-caddy.json`。


- **原决定时间**为 2026-11-15，第五轮确认假设审计 T2。
- **AI 原建议**为允许开发分端口，演示时同源发布，提前将构建产物和资源放在本机。
- **用户决定**为 **接受**。原话为「开发时可以分端口，演示时采用同源发布。前端构建产物和所需资源提前准备在本机，启动后可以断网演示。具体发布工具随后选择。」
- **判断依据**为用户选择同源演示和本机资源预置。AI 推荐考虑的是降低跨域、Cookie、CSRF 和端口配置的排错成本。
- **备选与变化**为演示也使用不同来源，可沿用开发运行方式，但需要额外验证跨域凭证和来源配置。同源发布仍需配置静态文件和接口路由。
- **最终改动**为独立前端和后端通过同一浏览器来源提供演示服务，启动所需资源提前准备在本机。
- **落地位置**为 [project-context.md](<_bmad-output/planning-artifacts/project-context.md>) 的工程约定 5、9 和断网冷启动复核。
- **验证方式**为在目标机关闭外网、清缓存后冷启动，验证静态资源、页面刷新、登录、真实预约及原请求恢复。
- **验证结果**为发布方案已记录，目标机待实测。
- **证据来源**为本聊天 2026-11-15 第四轮假设审计与第五轮用户回复。

### 第 30 条 · DEC-030 · 使用 Django 数据库会话、Cookie 与 CSRF

**交付复核**　FR-028、ADR-005。对应功能已找到测试定义 `accounts.tests.AuthTests.test_member_login_and_current_account` 和原始成功日志第 106 行。按 `FR-028` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-15，第五轮确认假设审计 T3。
- **AI 原建议**为复用 Django 数据库会话、Cookie 与 CSRF 机制。
- **用户决定**为 **接受**。原话为「采用 Django 数据库会话、Cookie 和 CSRF。前端处理身份展示和登录过期反馈，后端校验身份、角色、记录归属及当前业务条件。」
- **判断依据**为用户明确同意会话方案及两端职责。AI 推荐依据为浏览器网页和同源演示可复用框架能力。
- **备选与变化**为 Token 认证需另行处理保存、过期、续期和注销。采用数据库会话后需明确 CSRF 初始化和会话失效反馈。
- **最终改动**为登录沿用数据库会话，前端集中处理会话和 CSRF，后端从会话取可信身份并校验权限与业务条件。
- **落地位置**为 [project-context.md](<_bmad-output/planning-artifacts/project-context.md>) 的工程约定 5。
- **验证方式**为测试预配组员、管理员与兼任登录、过期反馈、缺 CSRF 拒绝、记录归属及直接接口越权，核对拒绝后业务状态。
- **验证结果**为登录约定已写入上下文，待实测。
- **证据来源**为本聊天 2026-11-15 第四轮假设审计与第五轮用户回复。对应 FR-028、ADR-005、NFR-002 和故事 1.1。[Django 会话](https://docs.djangoproject.com/en/5.2/topics/http/sessions/)、[Django CSRF](https://docs.djangoproject.com/en/5.2/howto/csrf/)

### 第 31 条 · DEC-031 · 共享接口与状态约定

**交付复核**　FR-028、FR-029、ADR-004、ADR-005。对应功能已找到测试定义 `accounts.tests.AuthTests.test_member_login_and_current_account` 和原始成功日志第 106 行。按 `FR-028` 查 `tests/evidence/course-quality/requirements.json` 可定位文件。


- **原决定时间**为 2026-11-15，第六轮确认失败预演 P1。
- **AI 原建议**为用一份共享契约约定接口、登录、CSRF、错误和原请求恢复，在真实业务闭环中联验。
- **用户决定**为 **接受**。用户确认采用「共享接口与状态约定」。
- **判断依据**为AI 预演发现，前后端独立实现时可能对字段或状态理解不一，导致联调返工。用户未另述理由。
- **备选与变化**为到最终联验再统一接口可减少前期契约工作，但接口和会话故障暴露较晚。
- **最终改动**为规定共享契约的位置、接口前缀、两端职责和请求恢复语义。
- **落地位置**为 [project-context.md](<_bmad-output/planning-artifacts/project-context.md>) 的工程约定 1、5、6、7。
- **验证方式**为在开发代理与演示同源环境核对登录、过期反馈、CSRF、权限、真实预约及原编号恢复。
- **验证结果**为工程约定已写入上下文，待实测。
- **证据来源**为本聊天 2026-11-15 第五轮失败预演与第六轮用户确认。对应 FR-028、FR-029、ADR-004、ADR-005 和故事 1.1、2.10。

### 第 32 条 · DEC-032 · 离线演示就绪检查

**交付复核**　NFR-004、NFR-005。可复核的对应材料为 `tests/evidence/course-quality/offline-caddy.json`。


- **原决定时间**为 2026-11-15，第六轮确认失败预演 P2。
- **AI 原建议**为用正式演示构建提前断网冷启动，检查数据库、后端和扫描任务。
- **用户决定**为 **接受**。用户确认采用「离线演示就绪检查」，并要求覆盖最近成功扫描时间。
- **判断依据**为AI 预演发现，开发机运行正常时仍可能出现发布资源缺失、数据库未就绪或扫描漏启。用户未另述理由。
- **备选与变化**为演示前集中联验所需前期工作较少，发现故障后的可用修复时间也较少。
- **最终改动**为列出本机资源预置、启动检查、断网冷启动、扫描漏启及重启的检查步骤和证据。
- **落地位置**为 [project-context.md](<_bmad-output/planning-artifacts/project-context.md>) 的工程约定 9、10 和失败预演复核。
- **验证方式**为清缓存后断网冷启动并完成真实闭环，模拟漏启、停扫和重启，核对就绪提示、持久截止、补扫与唯一结案。
- **验证结果**为复跑计划已写入上下文，待实测。
- **证据来源**为本聊天 2026-11-15 第五轮失败预演与第六轮用户确认。对应 DEC-029、ADR-003、NFR-004、NFR-005 和故事 3.3、4.3。

### 第 33 条 · DEC-033 · 故事验收证据与同版交付

**交付复核**　NFR-001、NFR-004、NFR-005。可复核的对应材料为 `docs/requirements-evidence.md`。


- **原决定时间**为 2026-11-15，第六轮确认失败预演 P3。
- **AI 原建议**为按故事保留对应的 AC/NFR 实测证据，使源码、文档和构建产物对应同一版本，并安排接手复跑。
- **用户决定**为 **接受**。用户确认采用「故事验收证据与同版交付」。
- **判断依据**为AI 预演发现，仅完成顺利流程演示会留下边界未测、版本不一致和接手困难。用户未另述理由。
- **备选与变化**为只保留最终演示可减少记录工作，但难以追溯具体通过条件、持久结果及接手故障。
- **最终改动**为明确证据字段、同版交付要求，以及三条故障路径对应的故事和验收条件。
- **落地位置**为 [project-context.md](<_bmad-output/planning-artifacts/project-context.md>) 的正式业务闭环与失败预演复核。
- **验证方式**为核对提交、构建与配置版本，执行 NFR-004 接手和领取窗口 10→12→10 分钟复测，并记录实际结果。
- **验证结果**为文档对照已完成，运行和接手待实测。
- **证据来源**为本聊天 2026-11-15 第五轮失败预演与第六轮用户确认。对应 NFR-001 至 NFR-005、故事 2.10 和 VAL-NFR004-01/02。

## 用户指定的工程约定与授权代选

2026-11-15 第六轮，用户指定十条工程约定，并授权直接完成选型与兼容性核对。下表记录授权后确定的技术细节。选型依据、锁定方式和验收计划随 [项目上下文](<_bmad-output/planning-artifacts/project-context.md>) 交付。

| 授权代选范围 | 技术细节 | 验证状态 |
| --- | --- | --- |
| 前端及工具链 | Vue 3.5.45、JavaScript ESM、Vite 8.3.8、Vue 插件 6.0.10、Node.js 24.22.3 LTS、npm 11.19.1 | 官方版本及兼容范围已核对，Windows 构建待实测 |
| 后端及数据库 | CPython 3.14.10、pip 26.3、Django 5.2.19 LTS、DRF 3.18.3、PostgreSQL 17.12、Psycopg 及二进制扩展 3.3.9、tzdata 2026.6 | 官方包和声明已核对，组合安装、接口及并发待实测 |
| 发布、扫描与测试 | Caddy 2.11.9、Uvicorn 0.54.0、Django 管理命令与 Python 标准库扫描、Django/DRF 测试工具、Playwright Python 1.65.2、Chromium 159.0.8154.6。Windows 11 x64 为自动化基线，初始扫描间隔 1 秒，健康阈值 3 秒 | 官方资料已核对，目标机就绪、断网、计时和恢复待实测 |

# 冲刺实施准备

## 2026-11-15 · 文档修订与开工检查

- **用户要求**为补齐首条预约闭环的故事 1.2 前置依赖，明确 NFR-005 的页面自动更新和端到端计时步骤，再运行 `bmad-sprint-planning` 生成冲刺状态表。
- **依据**为故事 1.2、1.3、2.2 已记录的设备前置依赖，以及 PRD NFR-005、故事 3.3 和 END-01、END-03、QUEUE-04 的领取通知时效口径。
- **最终改动**为在项目上下文补充闭环依赖、NFR-005 验收步骤和 BMAD 开发流程，更新 README 的交付状态与实际文件链接。 [项目上下文](<_bmad-output/planning-artifacts/project-context.md>)、README（工程内 `README.md`）
- **开工检查结果**为通过。30 项功能需求、5 项非功能需求均可追溯到史诗覆盖表。24 个故事均有依据、实现约束和验收条件，涉及后续模块的独立验收按原故事使用测试数据，再做跨史诗联验。
- **冲刺状态核对**为原生成器未直接识别中文「史诗」「故事」标题。生成时逐项按原编号映射标题标记，保留中文标题和源文档。4 个史诗与 24 个故事均为 `backlog`，另有 4 个史诗回顾占位为 `optional`。YAML 校验通过，重新预检显示状态表与映射后的故事同步。 冲刺状态表（工程内 `_bmad-output/implementation-artifacts/sprint-status.yaml`）
- **后续验证**为从故事 1.1「使用预配账号登录」开始，再做故事 1.2「登记设备与补填资料」。通知的 5 秒时效及其他业务验收仍待实施后实测。
- **目录整理**于 2026-11-15 将项目上下文归入规划产物目录，并同步修正本日志、README 和上下文内的相对链接。 [项目上下文](<_bmad-output/planning-artifacts/project-context.md>)

## 2026-11-15 · V1.0 规划基线

- **用户要求**为将项目上下文、交付清单和冲刺计划整理为 V1.0，沿用两轮实施冲刺，逐故事跟踪排期和实际时间。
- **依据与安排**为 PRD §6 和产品简报 §8.3 确定第 3 周贯通核心流程并分析变更影响，第 4 周完成其余故事、测试和课程交付。本轮按故事依赖提出 17 条和 7 条的冲刺分组。日历日期与团队投入待确认。
- **开工检查与状态复核**为通过。以相同中文标题映射刷新现有 YAML，保留原生成时间，更新最后更新时间。4 个史诗和 24 个故事均为 `backlog`，4 个回顾占位均为 `optional`。未发现独立故事准备文件或实施代码。 冲刺状态表（工程内 `_bmad-output/implementation-artifacts/sprint-status.yaml`）
- **落地位置**为 V1.0 迭代计划、项目上下文和交付清单。排期变化另记版本、原因和受影响故事，日常进度更新同一份 YAML 并通过 Git 追溯。 迭代计划（工程内 `_bmad-output/planning-artifacts/iteration-plan.md`）、[项目上下文](<_bmad-output/planning-artifacts/project-context.md>)、README（工程内 `README.md`）

> 本文件是课程要求的根目录完整交付日志，前33条转载自规划阶段记录；原文件保留原状用于追溯。新增验证状态从本节末尾读取。


# 2026/11/21 实施后的验证索引（不改原决策日期）

原 33 条含否决或实质修改 10 条，其中分析阶段为 8 条。以下根据已验收材料补记验证状态，不把实施时补充伪称原讨论内容。

| 决定 | 当前验证或限制 | 来源 |
|---|---|---|
| DEC-002/003/005/007/015–020 | 单组双角色无身份加成、风险优先级、立即交接、截止、释放幂等、维护核实和本人确认/回避有自动实测 | 1.4、2.3、2.6、2.7、3.3、4.2–4.5故事；最终FR/NFR证据表 |
| DEC-004 | 实时剩余显存仍属范围外；按登记总显存筛选是本版行为 | PRD范围、1.3故事和查卡接口 |
| DEC-008–014/021 | 7天/480、并发、队列、通知窗口、处理超时有实测 | 2.2–3.5及4.5完整546后端/299Chromium |
| DEC-001/024/025 | 页面/规则测试有证据；真实使用者效果、6人模拟与真人维护仍待测 | PRD SM01/SM02；NFR004 |
| DEC-022/023/026 | 文档和故事已齐，最终课程实验、课堂记录及录屏不齐 | docs/final-delivery-audit.md |
| DEC-027/028/030/031 | Python/Django/PG/Vue组合、数据库会话CSRF、共享接口与恢复有构建/接口/浏览器证据 | 4.5最终验证及接口契约 |
| DEC-029/032 | 本机Windows自动化及正式构建有证据；评审机断网清缓存同源启动尚未测 | project-context；交付缺口G4 |
| DEC-033 | 源码/构建ZIP和哈希已保留，但无Git提交；NFR004自动参数分支通过，真人接手缺失 | evidence/4-5/final-verification.json、checksums.json |

4.5新入队规则由本聊天用户明确选第一方案：旧方案挂起，当前有效队列不变；修订纳入新人并逐人重新确认，旧确认不沿用。规则、实现及三个重点场景已验收，见4.5故事、接口契约、review-4-5-code-r1.md及最终矩阵。没有将这条事后政策填进2026-11-13的原决定。

课程实验B原变更和影响分析、历史精确模型及关键会话导出仍缺，不从已成功功能倒推实验已执行。


# 2026-11-21 小组交接补记

本节为交接整理记录，不计入原33条决策，也不改变原讨论日期。

- 根据用户给出的课程红框和同学聊天截图，将 `decision-log.md`、`iteration-plan.md`、`sprint-status.yaml` 和新的 README 直接放到包顶层；源码和测试分别保留于 backend、frontend。
- 新增独立本地数据库启动和测试脚本、虚构演示数据初始化入口。业务源码不变，新增工具位于 tools；复跑证据另记 `docs/handoff-validation.json`，不改写历史测试结果。
- 同学聊天截图中的旧附件大小不代表本包需要凑到同样字节数。本包依据提供ZIP的最新内容整理。
- 原 33 条中否决或实质修改合计 10 条，详见开头汇总。原始引用会话未随截图提供，不能凭本次整理伪造新的人类决策。
- 历史截图仅保留4.5最终浏览器/关键NFR截图；其余历史图片清单见 omitted-historical-images.json，完整图片仍在原462MB ZIP。文字、JSON、日志、复审记录与源码归档保留，脱敏记录一并保留。
- 计划的Git多次真实提交、实验A/B、未参与开发同学的60分钟接手测试、真实团队信息仍需团队补齐。未来录屏中的虚构账号操作不能替代这些要求；本次按用户要求不再录制视频，改为提供逐步录屏操作说明。

用户随后明确取消本次录屏，改为提供逐按钮的10分钟操作说明；本包不附视频，不将录制标为完成。


## 本次小组交接实跑结果

2026-11-21 21:06:56（北京时间）核对：546项完整后端测试通过，前端正式构建及原请求恢复校验通过；独立演示库的3个账号登录、3张GPU及两项扫描进程启动通过。本次没有重跑完整Chromium套件，也未制作视频。详见 本次验证（工程内 `docs/handoff-validation.json`） 和 后端实跑日志（工程内 `docs/handoff-test-backend.log`）。

# 2026-11-27 管理系统 V2 决策（本轮实际实施）

本节是本轮用户需求及 Codex 代选的实施记录，原 33 条含否决或实质修改 10 条，其中分析阶段为 8 条。下列“实施选择”不伪称小组成员逐条做过口头确认；各项落地由本版源码、真实测试和生成物核对。旧节“无视频/无提交”是 11/21 当时状态，以本节和 docs/v2-validation.json 为本版入口。

## DEC-034 · 否决所有模块纵向堆叠的旧呈现

**交付复核**　FR-001、FR-008。可复核的对应材料为 `docs/v2-validation.json`。


- 日期/来源：2026-11-27，本轮用户引用组员“像公众号、一直向下拉、功能展示不清楚”，明确要求像学校管理系统。
- 决定：重做固定侧栏、顶栏、工作台及独立功能页，15 个模块按角色显示。
- 被否决方案与理由：仅加颜色、卡片、背景仍保留所有模块同页，不能解决寻找入口和重复长滚动。
- 落地/验证：frontend/src/App.vue、style.css；导航选中页、浏览器返回、外层无长滚动、手机导航及单个可见模块检查通过。需要团队实际体验后给出易用性反馈。

## DEC-035 · 保留真实后端，重新组织前端

**交付复核**　ADR-001、FR-007。可复核的对应材料为 `docs/v2-validation.json`。


- 日期/性质：2026-11-27，Codex 在授权改造范围内的实施选择。
- 决定：Vue 工作台调用已有 API，Django 继续校验权限、占用和持久事实；不改变原调度政策。
- 被否决方案与理由：另做静态假后台、用固定数字或前端数组演示，会让界面与实际预约/队列脱节；全面重写后端则引入本次需求没有要求的业务风险。
- 落地/验证：SystemDashboard.vue 和原业务组件；A 使用 → B 冲突排队 → A 释放 → B 领取均有实际 HTTP 回执。完整后端回归另记，不用 UI 截图代替。

## DEC-036 · hash 路由及组件保留

**交付复核**　FR-005、FR-029。可复核的对应材料为 `docs/v2-validation.json`。


- 日期/性质：2026-11-27，实施选择。
- 决定：使用实际 hash URL、导航守卫及 v-show，角色不具备的管理组件用原角色条件控制；切换模块保留草稿和原申请恢复上下文。
- 被否决方案与理由：纯按钮改标题而不改变地址不支持浏览器返回；每次 v-if 销毁业务组件容易丢未提交参数及恢复状态。
- 落地/验证：App.vue 的 route 解析、角色过滤及独立 module-page；草稿保留、返回同步、组员直达管理员页拒绝、未知路由回退通过。权限最终仍由服务端判断。

## DEC-037 · 下载设计技能，使用本地样式及图标

**交付复核**　NFR-004。可复核的对应材料为 `docs/ui-skill-verification.json`。


- 日期/来源：2026-11-27，用户要求下载 UI skill；已通过 skill-installer 安装并阅读 anthropics/skills 的 frontend-design。
- 决定：采用适合课程资源平台的蓝白管理界面，本地 SVG 图标和字体栈、统一筛选/表格/状态样式；用实际截图检查桌面与手机。
- 被否决方案与理由：临时替换为另一套 UI 框架会同时改变现有表单语义、焦点及定位，不利于保留业务与依赖基线；装饰性大标题和营销长页不符合这次管理操作需求。
- 落地/验证：SystemIcon.vue、style.css、登录/工作台/查询/用卡/管理截图；前端正式构建通过。技能来源：https://github.com/anthropics/skills/tree/main/skills/frontend-design 。

## DEC-038 · 分目录交付与可恢复 SQL

**交付复核**　ADR-001、NFR-004。可复核的对应材料为 `database/export-verification.json`。


- 日期/来源：2026-11-27，用户明确要求前端、后端、数据库分开，数据库导出为 SQL。
- 决定：frontend/、backend/、database/ 独立；分别提供 schema.sql 和包含虚构演示数据的完整 SQL，不导出登录会话与本机数据库密码。
- 被否决方案与理由：只提供 Django migrations、JSON 或“有数据库”截图不能满足 SQL 交付，也不能证明可导入。
- 落地/验证：tools/database.py 真正调用 pg_dump，在唯一新建数据库执行 ON_ERROR_STOP 导入并核对 52 表及业务行数；验证后删除该临时库。结构/快照 SHA 见 database/export-verification.json。

## DEC-039 · 点击测试覆盖真实服务，并隔离数据

**交付复核**　NFR-001、NFR-002。可复核的对应材料为 `tests/evidence/backend-full`。


- 日期/性质：2026-11-27，用户要求 README 点击测试；Codex 选择隔离实现。
- 决定：01-test.cmd 包含构建、JS 恢复校验、56 项核心后端与新版浏览器流程；04-full-test.cmd 扩展到完整 546 项。测试库名唯一，完成后清理；演示库保留。
- 被否决方案与理由：README 只列命令不能满足点击入口；在同学演示库反复测试会累积预约、等待和测试 GPU。首次人工联验的写入促使本轮改为正式独立测试库。
- 落地/验证：tools/check.py、tests/system_e2e.py；54 个检查点在新库通过，报告含实际预约/用卡/领取回执，quick 入口失败返回非零。历史 299 项浏览器专项不冒充此次重跑。

## DEC-040 · 正常速度纯网页十分钟演示

**交付复核**　FR-007、FR-013、FR-018。可复核的对应材料为 `demo/video-verification.json`。


- 日期/来源：2026-11-27，用户最新要求十分钟视频；沿用其无解说/字幕、只录页面、不录 Codex 的约束。
- 决定：在另一个独立虚构演示库中，通过本机 Chromium 记录网页视口。正常真实经过时间依次操作登录、查询、预约/改期、立即使用、冲突排队、释放/领取、设备登记和维护预览。
- 被否决方案与理由：原约一分钟快速短片不能展示本次新版及十分钟要求；整屏捕获会把 Codex 和其他桌面内容录入；后期倍速/字幕或额外说明页也不符合用户要求。
- 落地/验证：tests/system_e2e.py --record、demo/10分钟系统演示.mp4；成片实际时长、解码、视频轨/无音轨及抽帧检查见 demo/video-verification.json。不能用自动操作代替真人接手实验。

## DEC-041 · 如实区分本轮 Git 与历史贡献

**交付复核**　课程过程。可复核的对应材料为 `docs/小组贡献记录.md`。该材料用于核对交付口径与现有记录，课堂日期和独立参与者结果按原始证据填写。


- 日期/性质：2026-11-27，实施及交付选择。
- 决定：本轮先提交原始代码基线，再按 UI、SQL/测试、文档和验证分次提交；作者使用 Codex，交付真实 bundle 和 log。
- 被否决方案与理由：修改提交日期、作者或生成原 24 故事假提交会伪造过程和贡献。ZIP 的 SHA 只能证明归档一致，不能替代过去的开发记录。
- 落地/验证：process/git-log.txt 和 gpu-system-v2.bundle；git bundle verify 及从 bundle 还原检查。历史缺口仍在 DELIVERY-MISSING.md。

## DEC-042 · 复盘使用证据，不填造课程实验

**交付复核**　课程过程。可复核的对应材料为 `docs/课程实验采集.md`。该材料用于核对交付口径与现有记录，课堂日期和独立参与者结果按原始证据填写。


- 日期/性质：2026-11-27，文档选择。
- 决定：retrospective.md 给出本轮前后对比和实测度量，单列实验 A/B 缺少资料的结论及影响范围，列后续行动。
- 被否决方案与理由：由最终成功功能倒推 BMAD 净收益、虚构老师变更或把自动测试当真人接手，无法由现有材料支持。
- 落地/验证：retrospective.md、docs/v2-validation.json、DELIVERY-MISSING.md；历史 NFR 性能/通知数字保留原日期，没有声称重做本版 P95。

## DEC-043 · 首次运行探测实际版本与成对工具

**交付复核**　NFR-004。可复核的对应材料为 `tests/evidence/relocation-check`。


- 日期/性质：2026-11-27，干净中文目录测试发现并修正；属于 Codex 的实施决策。
- 事实：开发目录已有虚拟环境时通过，但去掉调试环境变量及现成虚拟环境后，PATH 中的 Node 缺 npm，默认 Python 也不是要求的 3.14；旧版本断言的引号还被 Windows PowerShell 处理，遮蔽了实际版本提示。
- 决定：先实际探测 Python 版本再选择，支持标准安装和这台机器已有的任务工具缓存；Node/npm 成对查找。转发给其他同学仍按 README 安装指定版本，不捆绑 Codex 或整套本机依赖。
- 被否决方案与理由：把我调试时的个人绝对路径或虚拟环境直接发给同学，会依赖原机器；只在已有环境复跑不能证明首次运行。
- 验证：无调试变量的入口及不含原虚拟环境/node_modules/.local 的中文搬迁目录实际安装依赖后复跑；结果与修正前失败见 tests/evidence/relocation-check/。不倒改失败日志。

## DEC-044 · 中文路径仍做精确数据库归属校验

**交付复核**　NFR-004、ADR-002。可复核的对应材料为 `tests/evidence/relocation-check`。


- 日期/性质：2026-11-27，中文目录搬迁验证发现并修正；不修改业务模型。
- 事实：本机 PostgreSQL 的 data_directory 设置返回 Windows 本机编码字节，直接按数据库 UTF8 文本解码失败；首次尝试 SQL convert_to 仍触发编码校验，也未通过。
- 决定：初始化脚本通过 libpq 读取该只读设置的原始字节，在 UTF8 / Windows ACP 下解码，必须与当前项目 .local/postgres-data 的完整规范路径相等；SQL 导出器仅在单次路径探测使用原始字节，正式导出仍为 UTF8。
- 被否决方案与理由：删除归属检查或只比较目录名会让演示夹具可能写入其他库；给所有业务连接改成 SQL_ASCII 会损害正常中文数据语义。
- 验证：中文目录中建立新实例、迁移、演示夹具与真实浏览器流程；SQL 导出/恢复另外验证。libpq 原始字节 API 依据 https://www.psycopg.org/psycopg3/docs/api/pq.html ，以本机实际返回字节和规范路径对比确认。

# 2026-11-27 V2.1 系统化与逐项落实

## DEC-045 · 按管理业务记录继续重做界面

**交付复核**　FR-008、FR-022。可复核的对应材料为 `docs/v21-validation.json`。


- 用户原话：“再系统化一点”“每个要求都要做到”；本轮进一步实现，不把前一次答复当作用户已验收。
- 决定：预约、用卡、等待和设备用真实业务表格展示，支持关键词、状态和分页，选中记录后办理；登录改为预配账号门户，加入已打开页面标签。
- 被否决方案与理由：只调颜色或把所有详情卡片换个边框，仍不能清楚区分查询、选择和办理。
- 实施者：Codex 在用户授权内代选；没有冒称用户逐条选过技术细节。
- 证据：ManagementTable.vue 与四个业务页面；新版实际截图和72个浏览器检查点。

## DEC-046 · 详情按需显示，办理状态继续保留

**交付复核**　FR-005、FR-008、FR-029。可复核的对应材料为 `docs/v21-validation.json`。


- 决定：表格与记录详情分层，详情仅显示选中的一条；已存在组件继续保留草稿和原请求核对状态。办理中禁切换记录，关闭表单后可切换。页面标签关闭重开保留草稿。
- 被否决方案与理由：按选中记录销毁全部组件可能丢原申请/续用/取消的未确认结果；只有外观折叠而无记录筛选也不能完成管理流程。
- 验证：查询草稿与表格筛选跨页保留、标签关闭后重开、预约改期、真实释放领取和设备登记后补填通过。没有把 UI 显示状态当作服务端事实。

## DEC-047 · 要求逐项对照并给出核对路径

**交付复核**　NFR-004。可复核的对应材料为 `00-要求逐项验收.md`。该材料用于核对交付口径与现有记录，课堂日期和独立参与者结果按原始证据填写。


- 决定：根目录新增00-要求逐项验收.md，将原要求拆成R01–R14，每项提供实现、核对位置和状态，README直接链接。
- 被否决方案与理由：笼统说“已完成”不便核对源码目录、SQL、测试入口、三个过程文件、复盘与视频是否各自落实。
- 边界：软件/交付要求逐项验收；真实成员、真人实验与历史贡献是尚未收到的事实，不用自动操作补造。

## DEC-048 · 新界面重新录制，同后端证据说明复用范围

**交付复核**　FR-007、FR-013、NFR-004。可复核的对应材料为 `docs/v21-validation.json`。


- 决定：用V2.1真实页面重新录制十分钟正常速度视频，维持无解说、无字幕、只录网页；旧V2.0视频不作为本轮界面演示。
- 被否决方案与理由：复用旧界面短片或成片会与交付源码不一致；重复声称原299项浏览器专项全部通过也没有本轮证据。
- 验证口径：本轮56项核心后端和72个界面检查点；后端业务源码未变化，546项完整测试保留同日原实跑时间和日志，不改写为本轮重新执行。

## DEC-049 · SQL 文件不变也重新验证可导入

**交付复核**　NFR-004。可复核的对应材料为 `tests/evidence/v21-sql-restoration.json`。


- 决定：保留已导出的真实结构和演示快照，校验SHA，并在新的临时库用ON_ERROR_STOP重新导入；核对52表、6GPU、2服务器、3账号、3预约、0登录会话。
- 被否决方案与理由：只检查.sql文件存在不能证明数据库可恢复；为凑统计数修改演示事实会让报告与源码脱节。
- 实测：tests/evidence/v21-sql-restoration.json，本轮还原PASS，完成后删除本次临时库，不清空原演示库。

# 2026-11-30 V2.2 · UI UX Pro Max界面美化

以下为用户授权内由Codex作出的实施选择，未冒称用户逐条作过技术决定。原 33 条保留原记录，否决或实质修改合计 10 条，其中分析阶段为 8 条。

## DEC-050 · 指定技能固定来源并实际导入

**交付复核**　NFR-004。可复核的对应材料为 `docs/ui-ux-pro-max-installation.json`。


- 用户要求：使用nextlevelbuilder/ui-ux-pro-max-skill，先下载到本地并导入Codex。
- 决定：用skill-installer官方脚本安装指定提交8dcc92c1970fa40d204dcdcce42bda9862371501，保留本地源码克隆；核对SKILL.md与Git blob，运行本地搜索。
- 被否决方案与理由：只收藏网页或复制一句提示不能证明技能已安装；下载后不核对实际目录会遗漏数据和脚本。
- 验证：docs/ui-ux-pro-max-installation.json；本机技能目录含36个CSV、27个Python文件、2个参考文档。技能不是同学运行系统的依赖。

## DEC-051 · 检查搜索结果是否适合管理业务

**交付复核**　FR-001、NFR-004。可复核的对应材料为 `docs/ui-v2.1-design.md`。


- 决定：两次全局搜索的Hero营销页建议均不采用；使用匹配的简洁风格和调色方向，现有角色侧栏、页面标签和表格结构继续承担业务导航。
- 被否决方案与理由：把生成建议原样套用会重现用户指出的公众号长页面问题；不能把不匹配的结果写成已验证设计系统。
- 验证：docs/ui-research中的原始结果及design-system/gpu-resource-console/MASTER.md的逐项取舍。

## DEC-052 · 统一语义颜色并优先中文离线可读性

**交付复核**　FR-003、NFR-004。可复核的对应材料为 `docs/v22-validation.json`。


- 决定：CSS根变量统一主操作、文本、状态、侧栏、输入边界与焦点；本地中文字体栈，工作台减少重复说明，列表设备信息分主次。
- 被否决方案与理由：远程Fira字体不提供适当中文覆盖且依赖网络；每个业务页继续硬编码颜色会难以维护统一层次；无数据的趋势图不能代表系统事实。
- 验证：style.css与Vue局部样式、13组代表性色对；375/768/1024/1440、横屏和200%文字放大截图。没有声称完整无障碍认证。

## DEC-053 · 详情键盘行为尊重业务草稿

**交付复核**　FR-005、FR-008。可复核的对应材料为 `docs/v22-validation.json`。


- 决定：记录详情打开聚焦标题、关闭返回原行，覆盖底表inert；Escape仅在允许关闭时生效。手机导航增加焦点循环与返回。密码显示切换保留输入值及自动填充语义。
- 被否决方案与理由：仅加键盘关闭而忽略编辑状态可能丢草稿或未确认请求；把整个业务模块销毁会影响原请求恢复。导航仍可切页并保留组件。
- 验证：tests/system_e2e.py中实际键盘、草稿保持和焦点断言；预约/等待/领取等真实API流程继续通过。

## DEC-054 · 冻结源文件后回归与录制

**交付复核**　NFR-004。可复核的对应材料为 `tests/evidence/v22-attempts`。


- 决定：最终82点回归后按同一前端重新录制600秒，保留源码哈希、回执、编码/完整解码和抽帧核对。56核心后端本轮通过，546完整后端明确沿用11月27日同代码实跑。
- 被否决方案与理由：录制期间再改前端会触发热更新，令画面或草稿与交付不一致；复用旧界面视频也无法体现本次美化。测试失败不删改为成功。
- 过程证据：tests/evidence/v22-attempts保留一次新测试按钮文案错误及一次格式整理触发热更新的失败；冻结后独立重跑通过。报告docs/v22-validation.json，成片demo/video-verification.json。

## DEC-055 · 文件校验入口使用原生.NET哈希

**交付复核**　NFR-004。可复核的对应材料为 `tests/evidence/v22-artifact-audit.log`。


- 事实：新桌面包逐文件哈希一致，但在独立Windows PowerShell启动环境中，Get-FileHash未被识别，入口在功能验证前退出。
- 决定：校验脚本直接调用.NET的SHA256和文件流，仍返回一致的Hash字段，不依赖PowerShell哈希模块自动发现。源码/SQL/视频哈希及失败非零语义保留。
- 被否决方案与理由：只在开发会话里通过便交付，不能覆盖同学双击入口的环境；要求用户修复模块路径不是这个无依赖文件核对入口的必要前提。
- 验证：Windows PowerShell 5.1清理继承模块路径后直接执行通过，桌面包重新生成再验。失败日志保留于tests/evidence/v22-attempts/desktop-audit-before-native-hash.log。本修正只改校验脚本和文档，录制期间的前端源码未变。

# 2026-11-30 V2.3 · 从样式细调到实际管理界面

## DEC-056 · 接受上一版改动不足的反馈，重做结构

**交付复核**　FR-001、FR-008、FR-022。可复核的对应材料为 `docs/Steer变更文件清单.md`。


- 用户反馈：感觉没有实质变化，追问是否真正使用了skill。上一版确有安装和搜索，但实现过于保守。
- 决定：采用明确命中的Data-Dense Dashboard指导，重做工作台、查询布局、导航和办理信息层次；保存前后实际截图。
- 被否决方案与理由：继续只调色、字号或边框仍无法回应反馈；两次全局搜索的营销Hero/OLED建议也不适合本系统。
- 证据：docs/ui-research-v23、design-system/gpu-campus-console-v23/MASTER.md、docs/history/v22-screenshots与本轮截图。

## DEC-057 · 预约图和设备分组只表达可验证的事实

**交付复核**　FR-002、FR-004。可复核的对应材料为 `docs/v23-validation.json`。


- 决定：时间轴只显示当前组员可见的本人已确认预约，支持日期/列表切换并点击进入实际记录；管理员按服务器显示台账型号和总显存。
- 被否决方案与理由：现有权限下的数据不能伪装全组实时占用或GPU利用率，不能用虚构图表制造系统感。
- 证据：真实API数据、日期与记录编号断言、管理员两服务器六GPU分组检查及录制回执。

## DEC-058 · 让新外观对应真实可操作状态

**交付复核**　FR-008、FR-023。可复核的对应材料为 `docs/v23-validation.json`。


- 决定：查询页左筛选/右结果，可切换列表与卡片；表格升降序、状态快捷筛选、角色功能搜索均实际工作。详情结构化展示关键事实并保留原办理逻辑。
- 被否决方案与理由：静态按钮或装饰开关无法支撑演示；重挂载业务组件会丢草稿和未确认请求。
- 修正：实操发现搜索输入框原生Escape事件会重开建议、右侧详情会挡住列表刷新。阻止相应原生取消事件，并在详情头部提供刷新；95点最终回归通过。

## DEC-059 · 用同版录制和前后截图验证交付

**交付复核**　FR-007、FR-018。可复核的对应材料为 `demo/recording-run.json`。


- 决定：前端冻结后按V2.3重录正常速度600秒，展示日期、列表/卡片、功能搜索、排序和原业务链。新版独立放桌面，按用户最新要求保留原版和上一版视频。
- 被否决方案与理由：复用旧画面不能体现本轮重做；再次删除旧视频会违背用户“原版先不用删”的新指示。
- 证据：demo/video-verification.json、recording-run.json，当前源码哈希及桌面ZIP旁校验结果。

## DEC-060 · 中文字体随包提供并核对实际渲染

**交付复核**　NFR-004。可复核的对应材料为 `tests/evidence/v23-ui/browser/typography.json`。


- 决定：本地提供官方Noto Sans SC可变字体及OFL，明确字号层次，浏览器核对实际使用的自定义字体，不请求远程字体。
- 被否决方案与理由：只列系统字体栈会依赖不同机器的回退字形，远程字体会增加课堂演示对外网的依赖。
- 证据：frontend/public/fonts/source-verification.json、OFL.txt，tests/evidence/v23-ui/browser/typography.json。未据此宣称完整无障碍认证或新的性能测量。


## DEC-061 · 再次录制最新版并同步对应交付

**交付复核**　FR-008、FR-023。可复核的对应材料为 `demo/video-verification.json`。


- 用户要求：录一个最新版的视频放桌面，文件对应更新。
- 决定：对已通过验证的同版源码执行新的独立数据库录制，保持正常速度、纯网页、无解说和字幕；同步成片、回执、状态、计划、README与复盘，生成新的桌面工程包。
- 被否决方案与理由：直接把上一段成片改名不能代表本次重新录制；把历史测试标成新跑会误导同学；覆盖旧视频违背用户保留原版的要求。
- 证据：docs/latest-delivery-refresh.json、demo/video-verification.json、demo/recording-run.json；源码哈希一致，桌面视频与包内视频SHA256一致。


## DEC-062 · 调整 NFR-004 为运行复现验收

- **决定日期**：2026-12-07；适用 NFR-004、原 VAL-NFR004-01/02 的当前验收口径。
- **触发**：评分复核中用户指出系统已在本机运行，额外真人和新机器不必再做，并确认“改一下”。
- **智能体原建议**：沿用原“未参与开发的同学仅按文档独立完成且不超过 60 分钟”的项目自定门槛，并将未完成作为评分风险。
- **用户决定**：实质修改验收要求。改为 在依赖已具备的 Windows 环境中，按 README 启动交付版本和加载案例数据，完成登录、查卡及预约；刷新后预约编号、GPU、确认时段和状态与后端记录一致。保留版本、环境、操作或自动化回执、页面及持久记录证据。
- **判断与依据**：讲义要求按 README 可运行、每条 NFR 有证据，未指定真人资格、60 分钟或必须再换机器。现有本机实测可支持运行复现；不据此声称完成过独立真人接手或证明所有未知机器均能运行。
- **被否决方案与理由**：继续把自定真人计时作为交付门槛增加无必要采集；直接把脚本用时标成真人通过会改变事实；只改验收状态而不改 PRD 会造成文档不一致。
- **落地**：同步简报 §7.4 及关联度量、PRD、架构 NFR 映射、史诗需求索引、项目上下文、迭代计划、当前冲刺政策、验收表、证据索引及复盘。业务规则和 338 条功能验收编号不变。
- **事后验证**：`tests/evidence/live-recheck-20261202/summary.json`、`quick/browser/run.json`、`quick/` 下的测试日志和截图；既有记录为真实 PostgreSQL 与 Chromium 本机运行，56 项后端快速回归及 95 个浏览器检查通过。本次仅调整需求和证据映射，未新增业务测试或真人参与。
- **边界**：SM-01、SM-02、实验 A 及变更分析的独立执行条件不随本决定取消；历史评审和原始 JSON/日志保持原文。课程整体验收状态不因本项变更自动设为完成。


### 第 63 条 · DEC-063 · 增加离线课程材料导航页

- **日期与来源**：2026-12-07，用户先回复「采用材料导航页」，完整方案保存后回复「批准，按方案完成」。记录时间见 `tests/evidence/material-navigation-20261207/approval.json`，不把记录时间冒充原消息时间。
- **智能体建议与用户决定**：接受本地 HTML 导航，十项材料和24故事可点击，两段视频直接播放；源码和SQL继续独立打包。
- **备选及取舍**：仅扩写 README 不利于直接双击阅览；将导航接进 Vue/API 增加启动依赖，延后。此为代理的方案分析，不伪造为用户逐条否决原话；本条按“接受”计，不增加否决数量。
- **依据**：本轮真实交付需求、现有 BMAD 目录和离线演示约定；不改变 FR、NFR、ADR、原四史诗与24业务故事。
- **事前记录**：先保存影响表、取舍、40分钟新增代理时间估算与 NAV-01～06，再获批准实施。分析 SHA-256：`0acb24f3f908fd0aee492b7f51498defa6190fc3f80e1de13ddafab35f7a43b8`。证据 Git 初始提交见 `analysis-git.json`。
- **验证与边界**：页面检查及原材料哈希比对通过，详见 `tests/evidence/material-navigation-20261207/`。未重跑GPU业务测试；没有新增真人试次，也未声称教师批准或历史冲刺按时完成。


# 历史补录：PRD、架构与史诗（DEC-064～084）

## 补录顺序索引

- DEC-064（旧 DEC-027，PRD，接受）：采用预配账号和角色，限定首版账号管理范围。
- DEC-065（旧 DEC-028，PRD，接受）：采用设备登记与缺项补填，已有字段更正后议。
- DEC-066（旧 DEC-029，PRD，接受）：提前预约与立即使用支持原请求查询和重试。
- DEC-067（旧 DEC-030，PRD，接受）：争议按原生效安排判断，调整须逐人确认具体版本。
- DEC-068（旧 DEC-031，PRD，接受）：已确认对象与时点的非领取类提醒采用站内通知。
- DEC-069（旧 DEC-032，PRD，接受）：跨卡排序与联系人缺失后的联络入口留待后续。
- DEC-070（旧 DEC-033，PRD，接受）：补充同卡多种风险同时出现的验收。
- DEC-071（旧 DEC-034，PRD，接受）：补充管理员自身用卡和必要信息采集展示的验收。
- DEC-072（旧 DEC-035，PRD，接受）：拟维护冲突先挂起，已生效维护到点终止未完成领取。
- DEC-073（旧 DEC-036，PRD，接受）：有效预约受阻后重算宽限期，已逾期预约不恢复。
- DEC-074（旧 DEC-037，PRD，接受）：登记开始按接收时间判定，处理上限 30 秒且不超过原结束。
- DEC-075（旧 DEC-038，PRD，接受）：采用完整方案设计，按四周两冲刺统一跨模块规则。
- DEC-076（旧 DEC-039，PRD，接受）：确认第二阶段 PRD 正式交付并保留待验证状态。
- DEC-077（旧 DEC-040，架构，接受）：采用模块化单体与共享数据库。
- DEC-078（旧 DEC-041，架构，实质修改）：重叠的提前预约按受理顺序复检。
- DEC-079（旧 DEC-042，架构，接受）：采用后端定期处理到点任务。
- DEC-080（旧 DEC-043，架构，接受）：用原请求编号恢复提交结果。
- DEC-081（旧 DEC-044，架构，否决）：否决重启后统一结束申请并重新排队。
- DEC-082（旧 DEC-045，史诗与故事，接受）：以三份定稿为依据按用户结果拆分故事。
- DEC-083（旧 DEC-046，史诗与故事，接受）：分别验收取消和两种领取超时。
- DEC-084（旧 DEC-047，史诗与故事，接受）：按 BMAD 模板合并交付并定稿。

## 逐条记录

### 第 64 条 · DEC-064 · 【历史补录】采用预配账号和角色，限定首版账号管理范围

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-027】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 PRD 初稿 D-01 中比较按文档预配置账号角色与提供系统内成员、授撤权和停用入口，建议课程首版采用预配方案 A。
- **用户决定**为 **接受**。原话为「第一版先由负责人按文档配好组员账号和角色。系统能登录、能按角色判断权限就行。」
- **判断依据**为 用户选定满足登录和角色校验的第一版范围，把具体登录方式和兼任管理员的操作交互交给后续设计。
- **备选与变化**为 采用 AI 推荐的 A。系统内成员管理、角色授撤及账号停用页面退出第一版，相关业务权限仍需在提交入口校验。
- **最终改动**为 负责人按交付文档预配组内账号和角色，系统支持登录并按角色、记录归属判断权限。具体登录与兼任操作保留后续设计项。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) §1、FR-028、NFR-002、§5.1、§6。
- **验证方式**为 AUTH-01、AUTH-02 的补充分支使用预配组员、管理员和兼任账号，核对登录、管理员专属操作和兼任者用卡无优先级。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，用户以「有几项我已经想好了，可以直接写进 PRD」开头的修订请求第 1 项，以及此前 AI 初稿 D-01 方案。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-027。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 65 条 · DEC-065 · 【历史补录】采用设备登记与缺项补填，已有字段更正后议

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-028】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 D-02 中比较允许更正已有字段的 A 与仅登记、补填缺项的 B，建议先确认 B 是否满足课程首版，并保留 GPU-C 演练。
- **用户决定**为 **接受**。原话为「管理员可以登记 GPU，也可以补填缺失的信息。已经填过的字段怎么改，后面再讨论。」
- **判断依据**为 用户选 B，同时要求写明重复登记反馈并保留 GPU-C 登记演练。
- **备选与变化**为 采用已有 B 建议，首版只新增登记与缺项补填。重复登记的反馈在 PRD 修订中明确为同服务器、同 GPU 标识提示已有记录，不新增设备。该口径随候选稿整体审阅及定稿获确认。
- **最终改动**为 FR-022 支持四项基础资料登记和缺项补填，重复登记指向已有记录，原记录和已填字段保留。GPU-C 的登记后组员查询演练继续执行。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-002、FR-022、SM-02、§5.1、§6。
- **验证方式**为 FIND-01、FIND-11 及产品简报 §8.5 演练，检查重复登记记录数不增、缺总显存补填后重新筛选，以及 GPU-C 两侧信息一致。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一修订请求第 2 项、AI 修订稿说明重复登记的识别口径，以及随后确认第二阶段正式交付的用户消息。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-028。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 66 条 · DEC-066 · 【历史补录】提前预约与立即使用支持原请求查询和重试

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-029】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 D-03 中比较原请求结果查询及同请求重试 A，与先人工查本人业务记录再重提 B，建议 A，并列出 15:05 立即使用丢响应的例子。
- **用户决定**为 **接受**。原话为「已经成功就返回原记录和原确认时段，还在处理就告诉用户当前状态，别再生成一笔记录。」
- **判断依据**为 用户选 A，要求页面未收到成功响应后仍可查回同一笔用卡记录。
- **备选与变化**为 采用推荐 A，补充了成功、处理中、同请求重试及请求归属的可验证反馈。人工查看后重新发起一笔申请的 B 未采用。
- **最终改动**为 FR-029 对本人原请求查询和重试返回既有记录与原确认时段，处理中返回当前状态，同一请求只产生一次业务结果。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-006、FR-007、FR-029、NFR-001、§5.1。
- **验证方式**为 APPLY-01、APPLY-02、CONS-01 扩展丢响应、处理中重试和非本人请求分支。15:05 成功的 30 分钟立即使用恢复后仍返回原记录及 15:05–15:35。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一修订请求第 3 项，以及 AI 初稿 D-03 和修订稿中 FR-029 的反馈。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-029。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 67 条 · DEC-067 · 【历史补录】争议按原生效安排判断，调整须逐人确认具体版本

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-030】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 D-04 中比较争议只标记、按生效安排与实际交接判断的 A，与争议期间增加冻结的 B，建议 A 并提出逐人确认方案版本。
- **用户决定**为 **接受**。原话为「没谈妥之前保留原安排。能不能新申请、能不能开始使用，还是看已经生效的时段和 GPU 实际能不能交接。」
- **判断依据**为 用户选 A，并要求验收原约 16:00–17:00、拟改 17:00–18:00 未确认时，原预约开始和另一人新申请两个独立分支。
- **备选与变化**为 采用推荐 A。拟调整方案在生效前不成为冲突占用，方案改版后重新确认，新增冻结的 B 未采用。
- **最终改动**为 FR-027 保留原安排，记录方案版本并逐一取得受影响组员确认。FR-006、FR-010 以已生效时段和当前交接状态判断申请及开始，维护调整也按版本确认与最新状态复检。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-006、FR-010、FR-024、FR-027、§5.1。
- **验证方式**为 COORD-03、START-06、APPLY-01、APPLY-05 验证两类操作。MAINT-02 至 MAINT-04 验证缺确认、改版重确认和新冲突出现时保留现有安排。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一修订请求第 4 项及 AI 初稿 D-04，最终行为在修订稿 §5.1 中落地。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-030。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 68 条 · DEC-068 · 【历史补录】已确认对象与时点的非领取类提醒采用站内通知

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-031】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 D-05 比较复用站内通知的 A，与页面提示配合人工通知的 B，建议 A 并核对接收人的可见性和相关记录入口。
- **用户决定**为 **接受**。原话为「已经定好提醒谁、什么时候提醒的，就用站内通知，能点到相关记录和处理入口。」
- **判断依据**为 用户选 A，要求验收该收到的人能否看到，并将已读、外部渠道及额外维护提醒延后。
- **备选与变化**为 采用推荐 A，补齐已有提醒事件的渠道与可见性验收。排队领取的站内通知沿用分析阶段已确认规则。
- **最终改动**为 FR-030 将已确定时点和对象的到期未释放、交接受阻、故障和核实代登记事件形成站内通知，关联记录及处理入口。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-014、FR-025、FR-026、FR-030、NFR-002、§5.1、§6。
- **验证方式**为 END-04、END-05、FAULT-01、COORD-01、COORD-04、AUTH-02 按各分支核对触发条件、预期接收人可见、关联记录和处理入口。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一修订请求第 5 项与 AI 初稿 D-05 方案。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-031。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 69 条 · DEC-069 · 【历史补录】跨卡排序与联系人缺失后的联络入口留待后续

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-032】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 将 D-06 跨卡默认排序、同级提示次序和缺联系人后的入口列为后续讨论，保留已确认的卡内等级及联系人待确认反馈。
- **用户决定**为 **接受**。原话为「跨卡排序和缺少联系人怎么办（D-06）先放一放。」
- **判断依据**为 用户同一项要求单卡风险仍按既有规则展示，详情列出所有原因。
- **备选与变化**为 接受 AI 的延后建议。首版继续沿用卡内风险和缺联系人反馈，后续增强尚未形成新的验收承诺。
- **最终改动**为 PRD §6 保留 D-06，FR-003、FR-004 继续展示设备不可用、登记冲突和信息需确认的优先级及全部详情。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-003、FR-004、§6。
- **验证方式**为 FIND-10、FIND-16、FIND-18 的现有分支按原规则验收。跨卡排序和缺联系人后的入口在后续明确后再扩展验收。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一修订请求第 6 项及 AI 初稿关于 D-06 的后续讨论建议。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-032。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 70 条 · DEC-070 · 【历史补录】补充同卡多种风险同时出现的验收

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-033】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 Q-04 指出同级风险并存和模拟答题的展示口径，建议卡片保持信息需确认、详情保留无登记时段重叠与全部风险依据。
- **用户决定**为 **接受**。原话为「请补上 Q-04 里多种风险同时出现的例子」
- **判断依据**为 用户要求将已确认展示规则转成组合验收例，避免只检验单一风险。
- **备选与变化**为 接受 Q-04 的补例建议。该请求扩展验收覆盖，未把示例建议作为对旧规则的否决。
- **最终改动**为 PRD §5.1 增加确认时段已到而未释放，同时预计结束晚于查询开始的组合。卡片顶部归信息需确认，详情逐项显示原因、使用者及预计值更新时间。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-003、FR-004、SM-01、§5.1。
- **验证方式**为 FIND-18、FIND-21 及 SM-01 扩展例。前一位确认至 15:00，15:05 查询 15:08 开始，预计结束 15:10，核对顶部与两条风险详情。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一修订请求第 6 项中的用户原话片段，以及 AI 初稿 Q-04 的具体例子。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-033。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 71 条 · DEC-071 · 【历史补录】补充管理员自身用卡和必要信息采集展示的验收

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-034】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 Q-05 建议对既有回避、公平性和必要信息规则增加独立验收，分别测试有其他管理员与只有一名管理员的情形。
- **用户决定**为 **接受**。原话为「Q-05 里管理员涉及自己用卡、页面只收集和展示必要信息的验收分支。」
- **判断依据**为 用户要求两类既有规则在 PRD 中都有可复跑的独立验收分支。
- **备选与变化**为 接受 Q-05 的扩展验收建议。原规则来自第一阶段，该阶段新增的是验收分支及需求映射。
- **最终改动**为 PRD §5.1 补上管理员不能单方改排使自己优先，以及申请与组员视图仅使用办理和判断所需信息的分支。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-001、FR-003、FR-006、FR-007、FR-027、FR-028、NFR-002、§5.1。
- **验证方式**为 COORD-03、AUTH-01 测回避和确认。APPLY-01、APPLY-02、FIND-01、FIND-18 测表单与视图，实验内容和训练数据无需填报或公开。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一修订请求第 6 项的用户原话片段及 AI 初稿 Q-05。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-034。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 72 条 · DEC-072 · 【历史补录】拟维护冲突先挂起，已生效维护到点终止未完成领取

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-035】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 Q-01 决策表推荐 A。拟维护等释放、预留解除或协调后复检，已生效维护到点直接结束未完成领取并保序。备选 B 延后到复检返回或原处理超时回收。
- **用户决定**为 **接受**。原话为「比如 15:59:58 收到领取请求，16:00 还没处理完，就在 16:00 结束这次领取、解除预留，把等待标成「受影响」，保留名额、原登记时间和顺序。」
- **判断依据**为 用户明确确认 Q-01 按推荐 A，要求区分拟方案生效和已生效维护开始两个环节。
- **备选与变化**为 采用推荐 A。拟维护冲突未解决则保持挂起，到了拟定开始仍未解决须重确认可执行时段。维护已生效时按时处置，迟到复检不能确认用卡。
- **最终改动**为 FR-024 补齐使用中时段、有效预留的挂起及复检。FR-021 在维护到点结束有效待领取或未确认的处理中领取，解除预留并保留原等待名额、时间及顺序。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-016、FR-018、FR-020、FR-021、FR-023、FR-024、NFR-001、§5.2。
- **验证方式**为 MAINT-01 至 MAINT-04 增加拟维护生效分支。QUEUE-05、QUEUE-08 至 QUEUE-10 增加 15:59:58 收到、16:00 未完成及迟到复检、超时事件与恢复复配的分支。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，用户以「这版我看过了，Q-01 到 Q-03 都按你推荐的 A 方案走」开头的确认消息第 1 项，及前一轮 AI 决策表 Q-01。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-035。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 73 条 · DEC-073 · 【历史补录】有效预约受阻后重算宽限期，已逾期预约不恢复

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-036】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 Q-02 推荐 A，仍有效预约保留至全部障碍解除后重算 15 分钟，原结束为上限。备选 B 保留原登记截止。
- **用户决定**为 **接受**。原话为「比如预约是 14:00–16:00，14:10 故障，14:20 恢复并可交接，就可以在 14:35 前登记开始，结束时间仍是 16:00。」
- **判断依据**为 用户确认仍有效预约受阻时保留，并明确已经在 14:15 逾期、14:16 才故障的预约恢复后也不恢复资格。
- **备选与变化**为 采用推荐 A，补齐原窗口中途发生故障与逾期后故障两个对照场景。
- **最终改动**为 FR-010 等所有交接障碍解除、GPU 可交接后重新给最多 15 分钟。FR-025 故障恢复保留已经逾期的结果。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-010、FR-025、§5.2。
- **验证方式**为 START-01、START-03、START-04 分别验收到 14:35 截止、多重阻碍至 14:25 才解除、原结束截断，以及 14:15 已逾期后故障的原预约不恢复。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一 Q-01 至 Q-03 方案确认消息第 2 项与前一轮 AI 决策表 Q-02。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-036。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 74 条 · DEC-074 · 【历史补录】登记开始按接收时间判定，处理上限 30 秒且不超过原结束

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-037】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 在 Q-03 推荐 A，按有效请求收到时间判定，处理截止取收到后 30 秒与原预约结束的较早者，补齐取消、自动逾期和失败结案。备选 B 在原登记截止统一回收未确认请求。
- **用户决定**为 **接受**。原话为「14:40:01 复检通过可以登记一次，到了 14:40:29 还没确认就结束处理。」
- **判断依据**为 用户确认按时收到的请求获得有限处理时间，并要求同一预约只有一个生效结果。
- **备选与变化**为 采用推荐 A。自动逾期等待有效处理中请求结案，取消和登记开始按先确认者生效。失败、超时及原结束按已确认规则收尾，迟到结果不得生效。
- **最终改动**为 FR-010 增加处理截止、失败后重提或逾期、适用交接受阻时保留及原结束结案规则。FR-009 明确取消竞争，NFR-001 核对唯一生效结果。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) FR-009、FR-010、NFR-001、§5.2。
- **验证方式**为 START-07、CHANGE-07 扩展按时接收及自动逾期、取消竞争、复检失败或超时、原预约先结束四组分支。14:39:59 收到时通常截止 14:40:29，原预约 14:40:10 结束时处理截止缩短到该时刻。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一 Q-01 至 Q-03 方案确认消息第 3 项与前一轮 AI 决策表 Q-03。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-037。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 75 条 · DEC-075 · 【历史补录】采用完整方案设计，按四周两冲刺统一跨模块规则

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-038】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 按讲义第 12 页建议完整方案设计，并结合第 38 页四周安排说明三个模块共享时段、状态及交接规则，需要先统一关键交互和并发验收。
- **用户决定**为 **接受**。原话为「BMAD 的规划深度也采用讲义里的「完整方案设计」。」
- **判断依据**为 用户在同一确认消息补充，三个模块共用时段、设备状态和交接规则，先对齐关键交互、并发和验收口径，再按四周两冲刺推进。
- **备选与变化**为 接受已提出的规划深度建议，并将理由和阶段安排写入 PRD。后续架构、故事和迭代计划另按各阶段开展。
- **最终改动**为 PRD §6 确定完整方案设计。第 1 周 PRD 评审，第 2 周关键交互、架构决策、故事和迭代准备，第 3 周冲刺 1 贯通核心流程与变更分析，第 4 周冲刺 2 完成剩余交付及复盘。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) §6。
- **验证方式**为 核对 PRD 写明讲义档位、三个模块共享规则的理由及四周两冲刺安排。具体课程日期、后续交付与运行证据在相应阶段核验。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，同一 Q-01 至 Q-03 方案确认消息的规划深度说明及 AI 修订稿 §6。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-038。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 76 条 · DEC-076 · 【历史补录】确认第二阶段 PRD 正式交付并保留待验证状态

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-039】2026-11-14，规划阶段，2026-11-15 追溯补录。消息的具体时分秒未记录。
- **AI 原建议**为 AI 完成 Q-01 至 Q-03 正文与 8 个新增验收分支，交付定稿候选，核对 30 项功能需求、5 项非功能需求及 87 个原验收编号。
- **用户决定**为 **接受**。原话为「这版我确认了，就用它作为第二阶段的正式交付稿。请把 `PRD.md` 的状态从 `draft` 改成 `final`。」
- **判断依据**为 用户明确完成候选稿整体审阅，确认 Q-01 至 Q-03 和完整方案设计，并要求真实使用及实际验收结果继续待验证。
- **备选与变化**为 候选稿状态从 draft 改为 final。需求、验收数量及待验证标注按用户确认的内容保留。
- **最终改动**为 PRD.md 成为第二阶段正式交付稿，Q-01 至 Q-03 与完整方案设计均已确认，保留 30 项 FR、5 项 NFR、原 87 个验收编号及 8 个新增分支。
- **落地位置**为 [PRD.md](_bmad-output/planning-artifacts/PRD.md) 文首状态、§2、§3、§5、§5.2、§6、§7。
- **验证方式**为 静态核对 status 为 final，FR、NFR 编号唯一，87 个原编号齐全，§5.2 八个扩展分支及待验证标注齐全。
- **验证结果**为 已写入定稿 PRD，需求及验收引用已核对，实际功能、性能、模拟或演练结果待验证。
- **证据来源**为本次 PRD 规划聊天中，用户确认第二阶段正式交付并要求改 final 的消息，以及 AI 随后确认定稿的回复。阶段摘要与日期交叉依据为 [.prd-memlog.md](docs/BMAD修订过程/历史来源/PRD阶段摘要.prd-memlog.md) 及 PRD 文首日期。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-039。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 77 条 · DEC-077 · 【历史补录】采用模块化单体与共享数据库

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-040】2026-11-14 16:36:49，第一轮模块协作讨论中确认方案 A。
- **AI 原建议**为 BMAD 从领取复检与维护到点竞争的场景出发，比较同一后端共享数据库与查询、预约排队、维护分别部署并各自持库。
- **用户决定**为 **接受**。项目成员在核对简报与 PRD 后确认采用前者。具体确认以架构定稿的讨论摘要为准。
- **判断依据**为 查询、领取和维护需要读取同一张卡的最新状态。分别持库会增加跨服务同步、失败补偿和协调成本。
- **备选与变化**为 排除三套服务分别持库的备选。因本轮采纳推荐方案，按接受记。
- **最终改动**为 三个业务模块明确写入边界，共用后端和数据库。维护到点导致的预留解除及等待状态更新在同一事务提交。
- **落地位置**为 [architecture.md](_bmad-output/planning-artifacts/architecture.md) 第一轮讨论、ADR-001。
- **验证方式**为 在领取仍复检时触发维护到点，核对用卡、预留和等待状态。对应 AC-4.3-12、AC-4.3-23、AC-4.3-24。
- **验证结果**为 架构规则已定稿，联调待实施后执行。
- **证据来源**为 `bmad-architecture` 第一轮模块协作讨论及 ADR-001，AI 建议和项目成员决定均按架构定稿摘要记录。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-040。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 78 条 · DEC-078 · 【历史补录】重叠的提前预约按受理顺序复检

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-041】2026-11-14 17:04:31，预约并发讨论中最终确认先提交者优先。
- **AI 原建议**为 BMAD 建议锁定同一张 GPU 记录来处理两笔新的重叠预约，最初提出先完成复检并提交成功者优先。
- **用户决定**为 **实质修改**。项目成员指出「看到有空时段，所以申请，然后提交申请，谁先提交申请，就是谁，你能理解我的意思吗」，后续确认「对，就按照谁先提交的申请，就先锁定给谁」。
- **判断依据**为 复检耗时和调度可能让后到请求先结束。项目成员的要求是以服务端收到申请的顺序确定优先权。
- **备选与变化**为 保留短事务加锁和最新状态复检，替换按复检完成先后的优先规则。
- **最终改动**为 持久化受理序号。同卡重叠的提前预约优先复检先受理者，先受理者失败后，后续申请继续复检。
- **落地位置**为 [architecture.md](_bmad-output/planning-artifacts/architecture.md) 第二轮讨论、ADR-002。
- **验证方式**为 分别使先受理者复检较慢或复检失败，检查最终确认的是哪一笔。对应 AC-2.2-07、AC-2.2-08。
- **验证结果**为 架构规则与验收断言均已写入定稿，并发测试待执行。
- **证据来源**为 `bmad-architecture` 第二轮「从并发写入追问预约先后」。AI 原建议依据架构定稿的讨论摘要，用户引文来自本会话关于先提交、后台处理和复检时点的消息。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-041。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 79 条 · DEC-079 · 【历史补录】采用后端定期处理到点任务

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-042】2026-11-14 16:44:10，第三轮到点处理讨论中回复「A」。
- **AI 原建议**为在 `bmad-architecture` 第三轮，围绕「15:59:58 收到领取申请，16:00 维护开始时复检未结束」的场景，比较后端定期处理数据库记录与引入独立延迟任务队列。此处为架构定稿中的讨论摘要。
- **用户决定**为 **接受**。项目成员选择后端定期处理，以架构定稿所记的讨论结论为依据。
- **判断依据**为 ADR-003 记载，数据库定期处理可以复用现有持久状态，独立队列还需处理事件投递、重复送达和重启补偿。业务截止仍由确认事务核对。
- **备选与变化**为独立延迟队列可单独调度到点任务，采用后端定期处理后，需要测量扫描延迟，并校验迟到结果。
- **最终改动**为持久化截止时间，由后端检查到点记录，重启后可补处理。最终确认时重新检查维护状态和分配资格，避免迟到的结果产生有效用卡记录。
- **落地位置**为 [architecture.md](_bmad-output/planning-artifacts/architecture.md) 第三轮讨论及 ADR-003。
- **验证方式**为暂停到点扫描，让维护开始后的复检结果先返回。按原分配编号检查新增用卡数为 0、预留仅解除一次、等待状态为「受影响」。对应 AC-4.3-12、AC-4.3-23、AC-4.3-24。
- **验证结果**为架构决定及验收标准已定稿，实际到点处理测试待执行。
- **证据来源**为架构定稿「第三至五轮 · 顺着异常场景确认规则」第 3 轮记录及 ADR-003。本条以定稿中的讨论摘要为证据。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-042。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 80 条 · DEC-080 · 【历史补录】用原请求编号恢复提交结果

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-043】2026-11-14 16:45:29，第四轮请求结果恢复讨论中回复「A」。
- **AI 原建议**为在 `bmad-architecture` 第四轮，针对 15:05 的立即使用申请已成功但用户没收到响应的情况，比较按用户、GPU 和申请参数判断重复，与按唯一请求编号找回原结果。此处为架构定稿中的讨论摘要。
- **用户决定**为 **接受**。项目成员选择用唯一请求编号，以架构定稿所记的讨论结论为依据。
- **判断依据**为 ADR-004 记载，两笔独立申请可能有相同参数，仍在处理的申请也可能没有业务记录可供匹配。原编号能让查询和重试找到同一笔结果。
- **备选与变化**为采用请求编号后，客户端须保留并复用编号，服务端须校验归属并保存请求结果。按参数匹配的备选无需携带编号，但可能把独立申请误判成重试。
- **最终改动**为提前预约和立即使用均按原请求编号查询或重试。已确认的返回原业务记录和原时段，处理中返回原状态。
- **落地位置**为 [architecture.md](_bmad-output/planning-artifacts/architecture.md) 第四轮讨论及 ADR-004，[epics.md](_bmad-output/planning-artifacts/epics.md) 故事 2.10。
- **验证方式**为模拟成功后丢失响应，再用原编号查询与重试。核对提前预约返回原预约编号，立即使用返回 15:05–15:35，并发重试只对应一条生效记录。对应 AC-2.10-01、AC-2.10-02、AC-2.10-04。
- **验证结果**为架构和故事均已定稿，实际重试测试待执行。
- **证据来源**为架构定稿「第三至五轮 · 顺着异常场景确认规则」第 4 轮记录及 ADR-004。本条以定稿中的讨论摘要为证据。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-043。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 81 条 · DEC-081 · 【历史补录】否决重启后统一结束申请并重新排队

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-044】2026-11-14 18:05:01，确认重启后保留原顺序。18:11:22 确认将 30 秒恢复窗口写入记录。
- **AI 原建议**为 `bmad-advanced-elicitation` 在重启恢复的失败情景推演中比较 A 和 B。A 沿用已保存的受理顺序恢复复检，B 在重启后统一结束未确认申请，让组员重新提交并排序。
- **用户决定**为 **否决**。项目成员问「这个重启是重启什么？」后选择「保留原顺序吧」，明确排除方案 B。项目成员又追问 30 秒用于系统检查还是用户提交，后来确认时间可以写入记录。
- **判断依据**为 恢复顺序不能因后端重启而改变先到者的优先权。同时需要超时机制，避免后到请求无限等待。
- **备选与变化**为 方案 B 恢复流程更简单，但会让先提交者因系统中断而失去原优先权。采用方案 A，并明确恢复窗口起点。
- **最终改动**为 对已保存但未确认的提前预约按原受理序号复检。从后端恢复且数据库可访问时起计 30 秒，超时结案，迟到的结果不得确认原申请，后续请求可继续。
- **落地位置**为 [architecture.md](_bmad-output/planning-artifacts/architecture.md) 失败情景推演、ADR-002、ADR-004。
- **验证方式**为 模拟重启后原顺序恢复、30 秒超时、拒绝迟到结果及后续请求获准。对应 AC-2.10-06 至 AC-2.10-09。
- **验证结果**为 恢复方案和测试断言已写入定稿，实际重启测试待执行。
- **证据来源**为 本会话中重启对象、保留原顺序与 30 秒起算的确认。A／B 原建议依据架构定稿「进阶引导 · 失败情景推演」的摘要。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-044。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 82 条 · DEC-082 · 【历史补录】以三份定稿为依据按用户结果拆分故事

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-045】2026-11-14 23:42:43，史诗范围复核后确认继续故事 2.10。
- **AI 原建议**为 BMAD 故事工作流建议按查卡、预约用卡、等待领取、维护与异常交接拆为四个史诗，并逐条展开已有需求的验收场景。
- **用户决定**为 **接受**。项目成员问「你预计的这24个故事，都是前面的定稿中有提到的吗？是在范围内的吗？有没有调用bmad中的什么角色来判定一下范围」。Mary 逐项核对范围后，项目成员确认继续 2.10，并在随后各轮确认故事。
- **判断依据**为 产品简报提供场景，PRD 给出已确认需求，架构定稿给出事务、受理顺序与状态边界。故事数量是拆分结果。
- **备选与变化**为 课程下限为 12 个故事。团队在现有范围内拆开可单独验收的用户任务，具体到最终 24 条。
- **最终改动**为 按四个史诗补齐 24 个故事，并给出工程约束、需求依据与协作记录。
- **落地位置**为 [epics.md](_bmad-output/planning-artifacts/epics.md) 需求覆盖表、史诗与故事。
- **验证方式**为 核对 30 项功能需求、5 项非功能需求及五条 ADR 都有故事或跨故事验收对应。
- **验证结果**为 已完成文档追溯核对，实际业务验收待实施后执行。
- **证据来源**为 `bmad-create-epics-and-stories` 故事拆分期间调用 `bmad-agent-analyst` 核对 24 个故事的范围，以及用户随后确认继续 2.10 的消息。定稿的需求覆盖表和故事 2.10 协作记录可交叉核对。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-045。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 83 条 · DEC-083 · 【历史补录】分别验收取消和两种领取超时

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-046】2026-11-14 23:54:48，故事 3.5 讨论中回复「c」。
- **AI 原建议**为在 `bmad-create-epics-and-stories` 的故事 3.5 确认轮次，Mary 建议用结案状态、等待名额和原登记顺序区分主动取消、到点未领取和按时提交后处理超时。
- **用户决定**为 **接受**。项目成员在看到故事 3.5 的三类场景及并发验收方案后回复「c」，确认写入该故事。
- **判断依据**为 FR-019 和 FR-020 对三种结果规定了不同的状态、名额和保序处理，测试时分别观察这些结果。
- **备选与变化**为本轮未提出新的业务规则。原有领取并发与超时约束按具体时点和状态展开为可执行的验收标准。
- **最终改动**为主动取消与到点未领取各自结案并释放名额。按时提交后处理超时则只结束本次分配、解除预留，原等待保序并继续占名额。领取与取消竞争按先确认的结果结案。
- **落地位置**为 [epics.md](_bmad-output/planning-artifacts/epics.md) 故事 3.5「取消等待与超时处理」。
- **验证方式**为分别检查取消后的「已取消」、到点后的「领取超时」和处理超时后的保序回队。对应 AC-3.5-01、AC-3.5-02、AC-3.5-04、AC-3.5-17 至 AC-3.5-20。
- **验证结果**为故事和验收标准已定稿，三类流程及并发测试待执行。
- **证据来源**为本会话 BMAD 故事拆分步骤的故事 3.5 确认轮次。AI 以 Mary 视角提出验收场景，项目成员回复「c」，随后写入 epics.md。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-046。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。

### 第 84 条 · DEC-084 · 【历史补录】按 BMAD 模板合并交付并定稿

- **原决定时间**为 【2026-12-08 历史补录；原记录旧号 DEC-047】2026-11-15 09:35:09，确认史诗与故事定稿。
- **AI 原建议**为 BMAD 故事拆分操作要求把每条故事追加到所属史诗下，以 epics.md 一并交付。AI 核对模板后说明了现有文件的组织方式。
- **用户决定**为 **接受**。项目成员核对单文件格式、工程细节与逐步引导证据，并确认「好的可以定稿了」。
- **判断依据**为 PPT 要求交付史诗和故事，本项目的 BMAD 模板把两者组织在同一个文件。验收标准和协作记录会随故事一起交付。
- **备选与变化**为 讨论中比较过把故事拆成独立文件的形式。本轮按现有 BMAD 模板确认单文件交付。
- **最终改动**为 完成最终验证，将 epics.md 标记为 final，文件包含 4 个史诗、24 个故事、338 条故事验收标准和 10 条跨故事验收标准。
- **落地位置**为 [epics.md](_bmad-output/planning-artifacts/epics.md) 文件头、史诗与故事、跨故事验收。
- **验证方式**为 检查文件头的 final 状态、流程步骤和故事数量，并检查验收编号与引用。
- **验证结果**为 文档已定稿，实际系统测试留待实施阶段。
- **证据来源**为 `bmad-create-epics-and-stories` 最终验证步骤、本会话中项目成员确认定稿的消息，以及 epics.md 文件头的最终状态。

> 迁入来源：[旧54条决策日志原档](docs/BMAD修订过程/历史来源/decision-log-旧54条原档.md)中 DEC-047。以上原建议、用户决定及验证结果保留原记录的历史语境；本轮未补造用户确认，也未将当时“待验证”改写成新测试通过。
