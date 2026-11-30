---
title: '4.3 设备故障、维护到点与保序恢复'
type: feature
created: '2026-11-21'
status: done
route: dispatch
baseline_commit: NO_HEAD
review_loop_iteration: 0
implementation_started_at: '2026/11/21 02:04:04'
acceptance_status: accepted
implementation_review_finished_at: '2026/11/21 02:58:53'
actual_completed_at: '2026/11/21 02:58:53'
accepted_at: '2026/11/21 11:48:42'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-4-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/readiness-4-3.md'
  - '{project-root}/_bmad-output/implementation-artifacts/integration-3-2-3-3.md'
---

<frozen-after-approval reason="用户授权条件齐即实施、审查修复并复跑">

## Intent

管理员可以登记设备故障及修复结果，组员可以看到影响及关联记录。故障或生效维护到点时，结束未完成领取、解除预留，保住已有队列。设备恢复后按真实交接事实决定何时重新分配。

## Boundaries & Constraints

以 [史诗 4.3 的 27 条验收标准](<../epics.md#故事-43--设备故障维护到点与保序恢复>) 和 PRD FR-010、021、025、030 为准。按服务端实际时刻比较半开区间，挂起维护不生效。所有关联写入在 PostgreSQL 事务内按 GPU、账号、业务行顺序加锁，幂等记录初次通知、原分配结案、预留解除。历史记录保留原编号、确认时段、登记时刻和队列序号。

| 初态与操作 | 验收结果 |
| --- | --- |
| 使用中且有后续预约/等待，管理员登记故障 | 当前使用中显示受故障影响，保留时段。故障通知按受影响成员关联真实故障，可打开，非收件成员无权查看。 |
| 尚未领取，或 15:59:58 已受理、16:00 未确认 | 故障或维护起点结束原资格、解除一次预留。所有受影响等待保序占额，停止新入队和领取通知。 |
| 扫描延迟/重启、迟到确认和旧超时与新分配竞争 | 依实际起点及原分配编号裁决。迟到操作的新增用卡为零，不能改变原结案、等待或后继分配。 |
| 维护结束/故障修复但前人未释放、释放待核实或另有障碍 | 继续受阻。最后障碍解除后重读最新空档、原序和需求时长；新的领取窗口从新通知首次可见起算。 |
| 14:00–16:00 预约宽限内故障，14:20 可交接或核实到 14:25 | 新截止 14:35 或 14:40，上限 16:00；故障前已逾期的预约保持原状态。 |

保留 4.4 的核实/管理员代登记和 4.5 的改排边界。

</frozen-after-approval>

## Code Map

- `backend/devices/models.py`、迁移、故障服务和 HTTP：沿用 DeviceIssue，保存原因、处理结果及操作者；扩展现有收件箱的关联记录和归属。允许按原请求恢复，防旧恢复关闭后继故障。
- `claims.py`、`matching.py`、`waiting.py`、`starts.py`、`uses.py`、维护扫描及 recovery：沿用原分配结案及通知可见时间，覆盖没有分配的等待和漏扫时段。恢复按当前占用、核实及其他障碍复检。2.6 的 registration_window 已处理多段和截止上限。
- `frontend/src` 管理员登记/修复入口和成员通知、用卡、预约、等待，复用当前身份与原号恢复；`docs/api-contract.md` 写真实协议。
- 真实 API、受控时钟、独立连接和 Chromium 用例与原有 3.3–3.5、4.2 写入联验，保留可追溯记录。

## Tasks & Acceptance

- [x] 管理端及成员端的故障记录、授权、关联通知与历史展示。
- [x] 到点、补扫、迟到及重复结案；受影响等待名额和次序。
- [x] 最新可交接后的原序重配、新通知截止及有效预约宽限。
- [x] PostgreSQL、Chromium、迁移、构建、原有回归；审查修补后复跑，保存逐条 27 AC 证据。

## Implementation Notes

验收过的 4.2 源包是变更基线。隔离本机 PostgreSQL 17.12，端口 16437；PowerShell 从 `$env:TEMP/gpu-story43-current.txt` 读取本次目录，点入其中 `env.ps1` 后使用 `$py`。每个测试进程指定不同的 `POSTGRES_TEST_DB`。仅操作本条隔离实例，源代码放当前仓库；专项日志入本次目录。浏览器运行真实构建和接口。完成证据由根会话统一归档。

## Review Triage Log


已复核全部 27 项 AC。完整证据、审查裁定及失败后修复记录见 验收记录（工程内 `_bmad-output/implementation-artifacts/verification-4-3.md`） 和 证据总表（工程内 `_bmad-output/implementation-artifacts/evidence/4-3/final-verification.json`）。

- [x] 恢复后立即申请越过尚未补扫旧READY队列。
- [x] 时钟回拨重复故障。
- [x] 重叠障碍显示已结束的最近故障。
- [x] 更新预计结束丢故障标记。
- [x] 确定失败永久阻断pending。
- [x] 同号POST按钮应明确重试行为。
- [x] Python与JS文本去空白规则不一致。
- [x] 修复成功回执缺必需时刻及操作者。
- [x] 原号换不存在目标校验顺序。
- [x] 单次补扫吞处理失败。
- [x] 首次到点扫描缺即时断言。
- [x] 不同UUID并发报告缺数据库独立连接断言。
- [x] 修复后状态仅子串断言。
- [x] 修复不得倒填到较晚释放事实之前。
- [x] 回拨入队不得倒填到已修复故障之前。
- [x] 原受理时故障已修复后最终确认仍须查历史。
- [x] 升级前无影响关联的原AFFECTED队列不能被跳过。
- [x] 当前障碍排序When两个位置条件导致等待列表500。
- [x] 故障冲突回执决定时刻纳入已知事实下界。
- [x] 未来历史故障起点不能阻断此前合法业务。
- [x] 漏扫处理超时后回队候选仍享原序。
- [x] 维护恢复与普通超时采用独立扫描阶段，恢复状态提交不受通知发布失败回滚。

### 审查裁定

- 历史取消结束边界。3.5已验收明确要求最终取时在半开区间结束可取消，4.3保留；历史领取与超时仍结故障/维护。
- 修复后入队。新入队按当前有效故障/维护阻止；修复后仍有普通未释放/核实阻碍时允许等待，匹配保持受阻，原队列保序。
- 普通等待取消到点。成员显式取消自己的等待，WAITING/AFFECTED均为允许取消的占额状态；原号与预期快照保护为3.5合同，本条无强制先扫描后取消要求。
- 过期后才开始维护但取消先到。与已验收3.5主动取消最终取时合同相同，原用例明确要求按当下有效障碍；本条不改变取消优先级。

本条完成开发复核，等待用户验收。Git 工作副本没有 HEAD，采用已验收 4.2 源包作差异基线，源码和构建包保存 SHA-256。

## 用户验收关闭

2026/11/21 11:48:42（北京时间）用户确认通过，实际完成时间按实施复核完成记录回填为 2026/11/21 02:58:53。

首轮失败与复跑说明如下。

- 全量后端464项首轮有1项通知回滚断言失败。维护恢复与普通超时扫描时钟来源不同，通知失败后恢复状态回滚。修复为独立恢复阶段并保留原超时入口，原断言未改，相关50项复跑通过。单一时钟尝试引出的旧领取状态差异也保留日志。
- 广浏览器账号切换隐藏顺序断言首轮失败。同一预约修改测试类独立复跑11项全部通过，代码及断言未改。
- 首轮日志、修复差异及复跑结果见 evidence/4-3/root-backend-first-full-result.json、root-publication-before-fix.log、shared-clock-publication-fault.log、disruption-clock-publication-fault.log、root-browser-first-full-result.json 与 root-browser-identity-rerun.log。
