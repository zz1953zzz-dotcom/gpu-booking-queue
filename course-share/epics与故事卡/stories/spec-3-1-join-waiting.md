---
title: '故事 3.1 · 主动入队与名额校验'
type: feature
created: '2026-11-18'
status: done
route: dispatch
baseline_commit: NO_VCS
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/planning-artifacts/project-context.md', '{project-root}/docs/api-contract.md']
---

<frozen-after-approval>
## Intent

将立即使用拒绝后的只读等待选项接成真实主动登记。依据 FR-015、ADR-002/005、APPLY-09/11、QUEUE-01/10、FAULT-02，执行 epics.md 全部 16 条 AC（说明中的 9 条不作为上限）。组员和兼任账号明确确认后登记，单管理员不可提交。

## Boundaries & Constraints

沿用原 GPU 和时长，等待表单允许修改时长；打开选项不写库。服务端以会话识别本人，校验 CSRF 和账号绑定，1–480 整数分钟；锁内按 GPU→账号→业务记录复查设备、当前有效资格和全组名额。WAITING、READY、PROCESSING、AFFECTED 均占本人跨卡唯一名额。当前生效且到点的维护/故障拒绝并保留输入；未来维护、未生效方案不拒绝。普通占用、未释放、释放待核实或空档不足允许等待。

成功原子保存 WAITING、登记成功时刻和递增序号及原请求结果；历史和旧空字段保留。原 UUID 同参返回原登记或原拒绝，不再排队、不重取时间/序号；异参拒绝且无原内容。失败后明确新申请使用新号，原号重试保持旧结果。丢响应保留本人编号/参数，通过本人查回或同号重试核对；仅验证后的当前身份终态清本笔缓存，切页/换号不泄露旧数据。当前等待列表与原确认快照分开。

用户补充决定（2026/11/18 独立内审后）：服务端时钟回拨、不能确认新登记时间晚于已有队列及本人历史登记时，暂不登记，保留原编号/参数；时钟恢复后原号重试重新复检。不伪造递增的未来时间，不写等待或终态拒绝回执；已结案原编号仍优先重放原结果。

不实现取消、领取、匹配、预留或领取通知写入；AC08/09/16 用隔离 PostgreSQL 已提交的恢复/取消初态测试，后续真实写入按 integration-3-2-3-3.md、3.5/4.3 联验。登记本身不占时段，只让 WAITING 参与现有等待计数/优先权/续用规则。

## I/O & Edge-Case Matrix

| 场景 | Given / When | Then |
| --- | --- | --- |
| AC01/02/10/11 | 打开选项、随后确认 GPU-A/90 | 打开为零写入；确认一条同 GPU、90、WAITING |
| AC03/12/13/14 | 1、480、0、481 分钟分别提交 | 前两者各一条，后两者零新增且保留输入 |
| AC04/05 | 四种占名额初态；同账号两卡并发 | 拒绝第二笔；从零名额并发仅一条生效 |
| AC06/07/15 | 填 90 后维护/故障先提交再放锁 | 原因「维护」/「设备故障」，90 保留，零新增 |
| AC08/09/16 | 两笔原队列恢复后新入队；原等待已取消再登记 | 原两笔顺序不变，新笔在后；新成功时间/序号更大 |
| 重复/丢响应 | 同号并发、成功丢响应后刷新/重试，及改参重放 | 同等待 ID/成功时间/序号；唯一记录，异参拒绝 |
| 时钟异常（用户补充） | 当前采样未晚于受保护的目标卡/本人历史登记，随后恢复时间并重试 | 先 503、零等待/零终态回执、原号保留；恢复后原号登记一次；旧终态仍重放 |
| 权限/联动 | 越权身份、失去组员角色、CSRF/换号；登记后刷新 | 不新增/不泄露；本人列表和查卡人数更新，无预约/用卡/预留/通知新增 |
</frozen-after-approval>

## Code Map

- backend/devices/models.py、migrations/：DeviceWait 加 PROCESSING/取消初态标签、账号+UUID 登记回执；保留旧可空字段。现有测试有同用户重复等待，使用账号行锁约束新写入，不删除/去重或强加会破坏历史的部分唯一约束。
- 新 backend/devices/waiting.py：复用 application 的 UUID/严格同参/ID 校验及 search 的整数时长解析；设备锁后账号锁串行名额，历史参与 Max 序号。复用 effective_issue_at 时补当前起止边界；禁止用 can_handoff 拒绝等待。
- backend/devices/views.py、backend/config/urls.py：会话/CSRF/绑定、本人等待 GET/入队 POST、本人原回执 GET，拒绝详情和原参数不跨账号返回。
- frontend/src/api.js、共享 ApplicationRejectionDetails.vue、DeviceApplication.vue、ApplicationRecovery.vue、App.vue、新 WaitPanel.vue：普通/恢复拒绝都可明确入队，复用持久编号、严格回执、代次与身份隐藏模式，列表刷新和未知结果恢复。

## Tasks & Acceptance

- [x] 模型/迁移和 waiting 服务：完整校验、账号名额串行、持久成功/拒绝结果、原号幂等。
- [x] API 及契约：错误、时钟、本人归属，拒绝不改队列，成功只写登记及回执。
- [x] 真实页面确认、输入保留、缓存恢复/换号、本人等待与查卡刷新。
- [x] PostgreSQL 全 AC、双连接/真实 HTTP 并发、Chromium 边界/重复/丢响应，保存原始证据；完整既有回归及独立审查修补后置 review。

### Review Findings · 独立 bmad-code-review

四路均完成，无失败层。16 个文件、1997 行、122577 字节，full 模式含故事、接口及项目约定。13 条逐条裁定，9 组修补、0 待决、0 延期、4 条低影响建议不采纳。用户已授权修补影响验收的问题，直接执行。

- [x] [Review][Patch] 迟到原 POST 失败不能覆盖已核对终态 [frontend/src/WaitPanel.vue:133]（CR1）。
- [x] [Review][Patch] 非法时长丢响应/CSRF 准备失败仍可纠正，不冻结在无入口状态 [frontend/src/WaitPanel.vue:117]（CR2）。
- [x] [Review][Patch] UUID 大小写规范化并保持原参数身份 [frontend/src/api.js:867]（CR3）。
- [x] [Review][Patch] 前端不固定复制后端可配置上限，历史原回执仍可读取 [frontend/src/api.js:871]（CR4）。
- [x] [Review][Patch] 原终态快速重放不等待无关 GPU 锁 [backend/devices/waiting.py:74]（CR5）。
- [x] [Review][Patch] 等待时长错误与输入关联 [frontend/src/WaitPanel.vue:207]（CR9）。
- [x] [Review][Patch] 恢复故障拒绝显示当时的恢复时间待确认 [frontend/src/WaitPanel.vue:249]（CR10）。
- [x] [Review][Patch] 旧空元数据等待的列表及名额浏览器回归 [frontend/tests/browser_waiting.py]（CR11）。
- [x] [Review][Patch] 跨卡重登序号仍大于本人旧序号 [backend/devices/waiting.py:126]（CR13）。

#### Rejected

- CR6 — low：已有用户/设备外键索引，现有数据规模没有可见锁内查询时延问题；不因未实测的大历史假设增加索引迁移，沿 Build 容量观察。
- CR7 — low：全历史分页属于已有容量观察，新增分页接口和交互不能改善本轮已验证的小规模行为，暂不增加。
- CR8 — low：清缓存失败不改变当前已核对结果，重载后重查仍返回同一结果，不能重复入队；仅移除存储被限制而仍可读的少见场景，新增清理警告/修复流程不属直接修正，保留观察。
- CR12 — low：沿 Build E2，正常登记达 2^63−1 次才遇序号溢出；错误回滚且保留原号，没有重复登记，专门异常接口不影响本轮日常验收。

## Design Notes

开工检查 PASS，前置史诗 1/2 done，无待用户决策。仅新增故事内迁移/接口，迁移只在全新隔离测试库执行；不触达演示/开发数据，不部署或推送。无 HEAD 沿用已验收源码快照 closed210。新请求 receipt 与 WAITING 原子提交，不引入异步受理/新超时规则；已有非法旧夹具不被偷偷修改。

正式审查的兼容细节：480 是当前默认，前端遵守项目上下文规则 8 的集中配置，恢复历史快照按原参数核对，不按当前上限拒绝合法旧结果。登记序号须同时超过目标卡和本人历史最大值，在既有 GPU/账号锁下可实现，不要求全组全局唯一或连续，不修改原记录；这保持 AC-3.1-16 跨卡重登也成立。

## Verification

环境使用 TEMP/gpu-story31-current.txt 指向的 env.ps1，新 PostgreSQL 实例仅绑定回环端口 47670，每套唯一 POSTGRES_TEST_DB。执行 devices.test_waiting、实际 HTTP 同账号跨卡/同号并发、frontend/tests/browser_waiting.py；保留 16 AC 映射、身份/时间边界、初态/回执/库快照及截图。实施代理跑相关专项、Chromium 和 Vite 构建后交回稳定源码；主会话再跑 accounts/devices 全套、既有 Chromium、Django check 和迁移检查；原 3.2/3.3 联验保持待办。证据入 evidence/3-1/，不把历次重复测试相加。

## Implementation Notes

### 最终实现与独立审查验证（2026/11/18 19:30:29，北京时间）

Build 三路审查 8 组及正式 bmad-code-review 四路审查 9 组均修补并复跑；逐条裁定保留，无未解决验收阻碍。原审查者定向复核 PASS，其复核限于源码/测试检查，运行结果另由以下真实测试证明。

| 最终验证 | 实测 | 证据 |
| --- | --- | --- |
| accounts/devices 完整回归 | 264 项 PASS，325.886s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/root-full-final.log`） |
| waiting 后端专项 | 21 项 PASS，15.307s，已含在完整回归内 | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/final-review-fix/backend-final.log`） |
| waiting Chromium | 27 项 PASS，181.838s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/final-review-fix/browser-final.log`） |
| 既有 Chromium | 75 项 PASS，476.804s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/root-legacy75-final.log`） |
| 原请求恢复 Chromium | 25 项 PASS，164.441s | 日志（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/root-recovery25-final.log`） |
| 入队权限分支补充三轮 | 3 个全新数据库独立执行，全部通过；不重复计入264项 | 索引（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/root-nfr002.json`） |
| Django / 迁移检查 | 无问题 / 无未生成迁移 | 检查（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/root-final-check.log`）、迁移（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/root-final-migrations.log`） |
| Vite 最终构建 | 229ms PASS，产物与测试时逐字节一致 | 构建（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/root-final-build.log`） |

最终共有127项 Chromium 场景通过，不累计此前重复阶段。72个后端文件、17个前端源码/产物在最终回归前后摘要一致。原16条AC映射见实施验证（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/implementation-verification.md`），内审新增场景见8组修补（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/review-fix/README.md`）和9组正式修补（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/final-review-fix/README.md`）。初始新增浏览器用例的选择器/事件辅助方法错误另存，不覆盖最终PASS日志。

关键实测：打开选项零写入；0/481可编辑纠正、1/480通过；四种名额状态含旧空元数据不豁免；本人跨卡和同号多轮实际HTTP并发、两种确认顺序都最多一笔，两个不同账号同卡序号递增。新序号大于目标卡及本人历史，跨卡9→10、目标历史30→31，旧行不改。原号丢响应查回/重放不新建等待，在GPU锁未释放时也能返回原终态；角色失效仍拒绝。

等待输入Enter不触发外层用卡，显式按钮键盘确认只登记一次；原POST迟到失败不覆盖已核对终态，身份拒绝仍重新核对。大写UUID规范查询但重试正文保留原值；时长配置600→120后旧600回执仍可恢复（只在隔离测试覆盖配置，仓库默认仍480）。故障拒绝恢复显示待确认，旧空元数据列表不消失。

用户确定的时钟异常策略已验证相等/回拨503零等待及零终态回执，恢复后同号一次成功，旧终态先重放。只创建等待和原回执，无新增预约、用卡、预留或通知。真实匹配/预留/通知、取消和故障恢复写入继续按联验待办（工程内 `_bmad-output/implementation-artifacts/integration-3-2-3-3.md`）、3.5/4.3开展。

实现和独立复核完成于2026/11/18 19:30:29；故事保持in-review、冲刺review，实际完成待用户验收。已记录实际开工2026/11/18 18:09:31。当前无HEAD，不暂存/提交其他故事；保存源码包、构建包、逐文件摘要及最终测试索引（工程内 `_bmad-output/implementation-artifacts/evidence/3-1/final-verification.json`）。隔离PostgreSQL已按所属PID/数据目录核对后停止。



实际开工 2026/11/18 18:09:31（北京时间）。用户已明确授权条件齐备直接实施、审查及修补，无新增待决项，按本故事范围继续。测试实例由主会话拥有，代理不得停止或重启 PostgreSQL。运行环境通过 TEMP/gpu-story31-current.txt 中的 env.ps1 加载，所有测试使用新的独立 POSTGRES_TEST_DB；原进程证据和源码基线在 closed210。


## Spec Change Log

2026/11/18 内审 E3 提出时钟回拨会破坏队列先后，用户在本聊天明确选择「暂不登记，保留原编号；时钟恢复后可原号重试」。将该规则追加冻结意图和契约，其他 16 条 AC 与已通过行为保留。实现采用短事务中读取受保护的目标卡及本人历史登记时间后再采样当前时间，异常返回可原号重试的临时失败，不持久结案、不新增等待。KEEP：GPU→账号锁序、旧数据保留、原号回执原子性、真实四状态名额、现有全部成功与恢复场景。

## Review Triage Log

### Build 三路独立审查（14 条，全部返回后逐条裁定）

| ID / 来源 | 发现 | 裁定与证据 |
| --- | --- | --- |
| B1 / blind | 等待输入按 Enter 会提交外层用卡表单 | high / patch。WaitPanel compact 位于 DeviceApplication form 内，输入无 Enter 拦截；默认隐式提交可触发父 submit，原拒绝后 canSubmit 为真。隔离等待键盘操作，真实可用设备场景验证零意外用卡。 |
| B2 / blind | 首次列表未读完就显示没有名额/记录 | medium / patch。waits 初值 []，模板仅检查 listError，加载成功前已作肯定声明。显示加载/待核对状态。 |
| B3 / blind | 刷新失败仍把旧列表和名额当当前 | medium / patch。失败只赋 listError，旧 records/occupied 保留且无过时标识。与 B2 同根因，明确区分当前已核对数据与未确认/旧数据。 |
| B4 / blind | 字段 400 清缓存被另一页当终态，留下幽灵未知请求 | medium / patch。storage 无差别队列化旧数据，displayed 保留全部 state.data；0/481 等从未可受理的原参数也触发 GET404 并留下条目。验证缓存参数后再恢复/处理跨页删除，明确未受理清理不冒充结案。 |
| B5 / blind | 非法缓存时长仍提供无限重试入口 | medium / patch。readWaitCache 只看 string/number，空串、小数/超限均作为可恢复请求。与 B4 同属未验证缓存参数。损坏内容保留并明确提示，不给不可能合法受理的参数发恢复请求；已受理/未知的有效请求仍保留原号，不新增随意丢弃入口。 |
| B6 / blind | 缺 user+status 复合索引 | low / rejected。外键已有 user_id 索引，可先限定单人历史；当前课程规模无可见性能故障。新增迁移和容量策略超出直接修正，本轮保留观察。 |
| B7 / blind | Max(sequence) 缺 device+sequence 索引 | low / rejected。设备外键索引限定本卡历史，现有小规模未测出锁内时延问题。尚无容量故障证据，不为假定极大历史增加索引迁移。 |
| B8 / blind | 本人全历史无分页 | low / rejected。当前课程数据量没有可见退化；分页会新增公共接口/交互，不影响这轮 16 条 AC，保留容量观察。 |
| B9 / blind | 非法方法 Allow 只声明 POST | low / patch。waits 对所有非 GET 转 POST decorator，405 确实漏掉 GET；补合并 Allow 并验证零写入。 |
| B10 / blind | 不同账号同卡的序号竞争缺测试 | medium / patch（验证）。原并发均共享账号锁，不能独立证明 GPU 锁保护序号；增加真实两账号同卡 HTTP 与独立连接，两个成功且序号递增。 |
| E1 / edge | 两个自动刷新时旧的先返回，新的被 prior 引用检查丢弃 | medium / patch。两个请求捕获同一 prior，较早回包替换对象后较新请求必被拒绝。增加刷新代次，当前最后一次刷新才更新，同样保护旧失败不清新结果。 |
| E2 / edge | 达到 bigint 最大序号后溢出 | low / rejected。正常入队须达 2^63−1 笔才触发，当前只有手工极端夹具能到达；数据库错误会回滚等待和回执，客户端保留原号，不会重复登记。新增专门上限业务分支不影响日常验收。 |
| E3 / edge | 时钟回拨导致新等待排到旧队列前 | medium / user decision resolved → patch。now 直接写入可早于历史，用户已明确暂不登记并保留原号；按上方新增决定实现临时失败和恢复重试，不夹带逻辑未来时间。 |
| V1 / verification-gap | 四状态测试直接遍历生产过滤常量 | medium / patch（预验证）。移除 PROCESSING 会让用例同步少测该状态，现有其它用例不覆盖。用独立字面四状态驱动测试并验证 HTTP409/零新增。 |

归并为 8 个修补组（B2/B3、B4/B5 各同根因），4 条低影响容量/极端观察不采纳，无剩余用户待决项。B1 为键盘触发的真实意外写入风险，优先修复。实施前自检 R1（跨页结案排队）、R2（存储未发出失败可重试）、R3（自动查卡失败撤旧结果）已由原实施代理修补，15 后端及 14 Chromium 专项通过；继续补内审新场景并复跑。

### 独立 bmad-code-review 逐条裁定

| ID / 来源 | 发现 | 裁定与证据 |
| --- | --- | --- |
| CR1 / blind | 另一页已核对成功，原 POST 后失败又改未知 | medium / patch。settled 清 attempt 并设 outcome，但原 confirm.catch 随后无终态优先检查而设 unknown；会并列显示成功与原号为空的未知提示。按 UUID 保留已核对终态。 |
| CR2 / blind | 无效时长的首个 400/CSRF 响应丢失后锁死 | medium / patch。confirm 冻结 attempt/unknown，但 readWaitCache 又排除无效时长，原表单和恢复列表均无纠正入口。首次提交前验证确定非法的语法/非正值，并保留服务器明确未受理参数错误的编辑路径。不能抹掉仍可能已生效的有效未知请求。 |
| CR3 / blind | 允许大写 UUID 却不能读取其规范化回执 | medium / patch。缓存 regex 忽略大小写，后端 UUID 归一为小写，而前端回执直接比字符串，URL 转换也应规范化。保持 raw 原参数及缓存身份，仅请求路径/UUID语义比较归一。 |
| CR4 / blind | 前端硬编码 480 与集中配置不一致 | medium / patch。后端读取 APPLICATION_MAX_DURATION_MINUTES，前端缓存/记录上限却固定。规则8明确默认及集中改配；改配或读取旧回执会被错判损坏。保留默认480，由服务端裁决有效上限并正确展示/恢复。 |
| CR5 / blind | 原终态重放仍先等 GPU 锁 | medium / patch。同步回执都是不可变终态，可在目标 GPU 长事务时无谓超时。增加当前本人资格检查下的已存在回执快速路径；新登记仍锁内二次查回执并保留串行化。 |
| CR6 / blind | 历史 Max 缺索引 | low / rejected。未证明日常规模可见退化；已有 FK 索引限定范围，同 Build B6/B7 容量观察。 |
| CR7 / blind | 本人历史列表无分页 | low / rejected。同 Build B8；新增公共接口/交互，无当前容量故障。 |
| CR8 / blind | 移除缓存失败没有额外警告 | low / rejected。当前终态仍展示且不重复业务，重载可查回；该受限存储子场景的额外恢复流程不是直接修正，保留观察。 |
| CR9 / blind | 输入错误无 aria-describedby 关联 | low / patch。输入已有 aria-invalid 但错误无关联 ID，与父申请表模式不一致；直接补属性及现有边界测试断言。 |
| CR10 / blind | 恢复故障拒绝少显示恢复待确认 | medium / patch。compact 显示 FAULT 且 end=null 的待确认，恢复结果只显示 detail，缺同一回执的信息；补一致显示及丢响应查回测试。 |
| CR11 / verification-gap | 旧 nullable 等待未测列表消费 | medium / patch（预验证）。现有 null 初态只测 POST 名额，浏览器列表均完整；增加真实旧行的列表、待确认与仍占名额断言。 |
| CR12 / edge | bigint 序号上限溢出 | low / rejected。与 Build E2 同一极端条件，回滚不会新增业务，日常规模不可达，不另加异常接口。 |
| CR13 / acceptance | 跨卡重登可能序号倒退 | medium / patch。GPU-A 旧9、空 GPU-B 新1，AC16 未限定同卡；用已有 GPU/账号锁保护的目标卡及本人两类历史最大值分配新序号即可满足，不需全局串行或新产品选择。 |


## 用户验收关闭

2026/11/19 00:17:22（北京时间）用户确认通过，状态 done。实际完成按已记录实现及独立复核时刻 2026/11/18 19:30:29 回填，保留原 review 阶段日志、源码及构建包；验收元数据另存 evidence/3-1/acceptance.json。低影响观察保留原裁定，3.2/3.3 联验待办不提前关闭。
