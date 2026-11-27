# 后续观察

2026/11/19史诗3关闭确认：大历史匹配事件/业务记录扫描成本继续列为后续优化。3.5新增的非到期活跃卡重复预扫描及新候选排后放大已修复；后续基于代表性历史规模测预算再优化已完成事件重放，保持完整锁集、原事件回放、默认1秒及通知5秒标准。

## Deferred from: code review of spec-3-4-claim-confirmation.md (2026-11-19)

- source_spec: `spec-3-4-claim-confirmation.md`
  summary: C05：保守计入全部RTT的既有3.3时钟上界可提前禁用领取。
  evidence: 这是已验收的慢旧快照防延窗策略；如后续优化，需同时验证接近响应末尾采样的慢响应和旧快照，且不得延长真实领取窗口。本轮保留现策略，不阻塞3.4。
# 3.5 Build 审查补充

- source_spec: `spec-3-5-cancel-wait-and-timeouts.md`
  summary: 大量历史业务行及已完成匹配事件逐秒重读的扫描成本需单独测量优化。
  evidence: 既有 matching 即完整锁定及逐来源重放，本次领取预扫描也要完整锁集；本轮600次查询达标，但不代表大历史扫描预算已验证。以真实历史规模、扫描耗时和锁集合不变性验证后再优化，避免减少锁集破坏结案一致性。

## Deferred from: code review of spec-4-2-maintenance-coordination.md (2026-11-21)

- source_spec: `spec-4-2-maintenance-coordination.md`
  summary: R05：既有后台扫描在多卡历史及并行回归下的新卡通知预算观察，medium未验证，续留3.5历史扫描优化待办。
  evidence: `root-backend-attempt04-claims.log`中原45轮等待下一位5秒后无active allocation；独立原45轮/原5秒断言通过105.822秒，`root-claim45-isolated/`为新证据。claims、matching、availability及原45断言与已验收4.1字节相同；新卡若callback撞锁须等旧受阻卡与历史tail扫完，仍需逐卡耗时、扫描顺序、首次可见的失败轨迹确认因果。当前16卡/20并发查询600次及独立通知3.310683秒达标，不把成功复跑当作大历史预算已经验证，不减锁集或放宽截止。

- source_spec: `_bmad-output/implementation-artifacts/spec-4-4-release-verification.md`
  summary: B05（medium未验证）：核实历史增长后的管理员列表刷新预算与分页/批量读取。
  evidence: 新列表包含所有verification_version>0历史，case_data逐行取关联；需代表性历史规模、SQL数及端到端时延确认预算，当前不能据此认定NFR失败。
- source_spec: `_bmad-output/implementation-artifacts/spec-4-4-release-verification.md`
  summary: B06（medium未验证）：跨卡管理员操作完整账号锁集的等待预算。
  evidence: 每卡事务锁当前/历史相关账号及有效管理员，共享账号可能串行；需锁等待和吞吐实测。未证明预算违规前不缩锁集，保留角色复检与统一锁序。
- source_spec: `_bmad-output/implementation-artifacts/spec-4-4-release-verification.md`
  summary: B10：为既有损坏维护写缓存提供安全导出和原号查回UI。
  evidence: readMaintenanceWrites既有公共警告会阻止新写，4.4沿用。保留记录与安全阻断，后续允许核对编号及账号后解决，不能直接清缓存或重造编号。

## Deferred from: code review of spec-4-4-release-verification.md (2026-11-21)

- C07（medium未验证）：代表性历史规模下测管理员核实列表SQL数、关联读取及刷新预算；现有逐行查询尚无预算违规实测，对应原B05测量待办。
- C08（medium未验证）：按历史增长数据测响应体/渲染成本，再确定分页或按需历史展开；对应原B05的容量维度，保持业务查询完整。
- C09：沿原B10保留公共维护写缓存损坏后的安全导出和账号绑定原号查回UI；当前保留原记录并禁止新写，不能静默丢号。属4.2/4.3既有交互。
# 4.5 独立审查保留的P3（2026/11/21）

- `spec-4-5-arrangement-coordination.md` B8：普通确认跨卡锁完整管理员集合，后续收窄非回避操作锁范围，仍须保留管理员资格变更锁竞争安全；当前正确性不受影响，最终性能实测另核。
- 同故事B9：协调列表全量历史和逐项查询，按代表性历史测量后预取/分页；不改变本人脱敏、当前版确认或原号结果。属于本轮低优先级观察，未作为已解决项。
