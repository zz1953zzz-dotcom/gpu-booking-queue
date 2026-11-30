---
title: '4.1 预览计划维护影响'
type: feature
created: '2026-11-19'
status: done
route: dispatch
baseline_commit: NO_HEAD
review_loop_iteration: 0
implementation_started_at: '2026/11/19 19:54:30'
implementation_review_finished_at: '2026/11/19 21:21:58'
acceptance_status: accepted
actual_completed_at: '2026/11/19 21:21:58'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-4-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/verification-4-1.md'
---

<frozen-after-approval reason="用户授权条件齐即实施并审查修补">

## Intent

管理员在保存方案前，预览目标GPU拟维护会影响的预约、用卡确认时段、有效领取预留及等待，核对拟调整前后；预览期间原安排照常有效。

## Boundaries & Constraints

admin及兼任，会话/CSRF/设备会话绑定；服务器从统一只读快照取真实归属、版本和交集。复用半开时段及完整有效预留规则，含PROCESSING/未落库及时入站。拟改只展示；不写维护/预约/用卡/预留/队列/回执/通知，不调用扫描或匹配，不锁定原安排。修改输入、查询失败、身份未核实撤下旧结果；保留可编辑草稿，旧响应不得恢复。

## I/O & Edge-Case Matrix

| 给定/操作 | 结果 |
| --- | --- |
| 16–18维护；17–19预约、15–17用卡、15:50–16:30有效预留 | 分别交集17–18、16–17、16–16:30，编号/成员/原时段齐全 |
| 预约恰好16结束或18开始 | 不入重叠集合 |
| 小周17–19拟改18–20，目标卡两笔WAITING | 显示真实原值及草案、只列本卡队列，业务快照不改 |
| 原安排在预览期间被本人合法办理 | 仍能预约/登记开始/领取；前次预览只代表当时快照，重查最新 |
| 变更/失败/乱序/换号 | 隐藏旧预览，草稿保留或按身份清理，晚到结果丢弃 |
| 非管理员/缺CSRF/旧绑定/无效输入 | 明确拒绝，无业务写入，不显示过期成功 |

</frozen-after-approval>

## Code Map

- `backend/devices/views.py` admin_api、json_object、device_data及search只读事务模式；`availability.py`共享period/current_use/valid_hold/person谓词，勿改其业务规则。
- `frontend/src/App.vue`管理员gate；`DevicePanel.vue`身份绑定；`DeviceSearch.vue`同步草稿代次失效。`api.js` request/beijingStart可复用，device write()不适合只读POST。

## Tasks & Acceptance

- [x] `backend/devices/maintenance_preview.py`：校验和只读快照计算，真实前后及全部重叠/队列。
- [x] `backend/devices/views.py`、`backend/config/urls.py`：绑定的管理员只读POST及明确错误。
- [x] `frontend/src/MaintenancePreview.vue`、`App.vue`、`api.js`：表单、拟调整、结果、失败/竞态/身份保护。
- [x] `docs/api-contract.md`、`README.md`：预览契约与复跑。
- [x] `backend/devices/test_maintenance_preview.py`、`frontend/tests/browser_maintenance_preview.py`：10AC、有效预留/事务快照/权限/原安排仍可用和浏览器回归。

## Implementation Notes

首版12后端专项PASS19.333秒、最终同版Chromium9 PASS75.929秒；基线统一差异10文件1290行已由根会话逐段读取。矩阵覆盖：三类/相接/拟改/快照由test_ten_acceptance_criteria_and_all_overlaps_are_read_only及独立类型专项；原安排真实并行由test_preview_does_not_block_member_booking_start_or_claim；权限由三轮专项；浏览器变更/失效/乱序/身份由9项专项。build首轮审查13项已逐项判定：12条修补行（B03/E01同因合并），1条低影响拒绝。修补后15后端PASS20.755秒、16Chromium PASS121.877秒，JS BUH29TFk/CSS CqFo-E76；根会话继续完整回归及独立bmad-code-review。

实际开工2026/11/19 19:54:30（北京时间）。隔离PG16417/story41_control已启动，源码基线168文件，完整约定先于代码写入；本轮render已完成一次，不得重跑。

## Spec Change Log

## Review Triage Log

首轮build三层均已完成；edge层按现有追踪及claims输出，无层空缺。逐项验证和判定在去重前完成：

| ID | 来源 | verdict | route | 证据与处理 |
| --- | --- | --- | --- | --- |
| B01 | blind-hunter | medium | patch | 身份核对成功后设备列表读取失败仍维持verifying=true，模板把错误和重试一起隐藏；跟踪identityFailure→App.checkSession→watch→loadDevices可达。 |
| B02 | blind-hunter | medium | patch | 实际Python解析2026-12-31T16:00+08:99为+09:39，正则允许错误偏移分钟；对维护及拟改统一收紧偏移格式。 |
| B03 | blind-hunter | medium | patch | Python strip包含U+0085和U+001C–1F而JS trim不同且额外剥U+FEFF，合法原因回显不等导致整个结果拒绝；以现有服务器规则直接对齐。 |
| B04 | blind-hunter | medium | patch | format将全部时间交Intl秒精度，实际允许的一微秒交集起止显示成相同时间；保留原字符串小数秒显示。 |
| B05 | blind-hunter | medium | patch | 验证只有uses→blockers单向，删除uses但保留对应blocker仍通过且UI显示0；用共享确认时段及未释放条件补反向一致性。 |
| B06 | blind-hunter | low | patch | JSON.stringify把对象键顺序当语义；相同设备重排字段会拒绝合法拟改；直接按既定设备字段比较。 |
| B07 | blind-hunter | medium | patch | 每条拟改重复读原预约和目标卡，N条产生2N次查询且列表不截断；批量加载后沿原请求顺序核对和输出，保留404顺序。 |
| B08 | blind-hunter | low | rejected | 大于JS安全整数的编号无法被当前全部设备/登录客户端表示，属于既有全系统数字ID边界；日常不会达到2^53，解决需新增ID表示/范围分支而非直接纠正。本轮不扩大系统ID迁移，也不声称支持该边界。 |
| B09 | blind-hunter | low | patch | 多条拟改的错误显示adjustments.0.start_at内部路径，真实多行错误不便定位；直接映射已有行和中文label、关联并聚焦错误控件。 |
| V01 | verification-gap | medium | patch | 按该层已验证证据：后端覆盖PROCESSING，但浏览器仅READY；新增真实过原领取截止且处理截止尚未到的浏览器断言。 |
| V02 | verification-gap | medium | patch | 按该层已验证证据：已有非null预计结束案例和确认时段均在维护前，不能发现误用预计结束筛选；补确认仍重叠而预计已结束的精确交集断言。 |
| E01 | edge-case-hunter | medium | patch | 独立核实同B03的strip/trim差异，代码实际无报告中建议的pythonCompatibleStrip函数；因同一原因回显被拒而保留，分类后才与B03分组。 |
| R01 | root-real-browser | high | patch | 真实切成组员+旧CSRF得到403 CSRF_FAILED，auth/me证实member，但旧admin表单仍在；root-csrf-repro.json及PNG证实。加入身份失败路径先隐藏再重核，换号靠App key清旧草稿。 |

分类后仅B03/E01按共同原因合并修补，其余独立。所有保留项均为现有意图内的局部代码/验证纠正，无公共接口新增、无新产品状态或规则，不改frozen段；同一实现代理局部修补。B08按低影响且需扩展系统表示规则拒绝，不列为验收障碍。


### 独立 bmad-code-review（full，四层齐全）

验证层无新缺口；验收层静态核对10AC、只读、原安排并行均通过。下列逐条判定先于任何去重：

| ID | 来源 | verdict | route | 原发现 | 核实证据与处理 |
| --- | --- | --- | --- | --- | --- |
| C01 | blind-hunter | medium | patch | 异常日期仍可被Date.parse归一后接受 | root-impossible-date-before.json实测2027-02-30被接受并归一为3月2日；新预览范围局部严格校验ISO语法/日历，不改其他API的isTimestamp。 |
| C02 | blind-hunter | false | rejected | 过期READY仅凭allocation_id被接受 | 这是共享valid_hold_at的服务端权威例外：其SQL在及时未落库ingress仍受有界保护时才返回，已由真实PG专项覆盖，契约明确；客户端无法从MVCC DTO重做pg_locks判定，不能把合法例外拒绝或另造领取截止。 |
| C03 | blind-hunter | low | patch | 空字段仅总括提示无首错定位 | 空表单/未填拟改时inputSnapshot只抛总错误，未写field_errors，先前server字段focus不覆盖该分支；用现有字段错误通道直接定位，无新交互。 |
| C04 | blind-hunter | low | rejected | Number转换超安全整数ID | 同首轮B08：既有全系统数字ID能力边界，日常不会达到2^53；改字符串或新增范围策略会扩展系统契约。本轮不宣称可支持该范围。 |
| C05 | blind-hunter | low | rejected | 拟调整列表无条目限额 | 批量查询已固定，HTTP已有2.5MiB全局body上限，无正常大小超时证据；大数组资源随输出增长属完整列表的预期。新增计数限额/错误策略超出直接纠正，低概率边界不增加分支。 |
| C06 | blind-hunter | low | patch | 多条拟改404无法找到原预约错误行 | 真实并发失效时404只说找不到本卡已确认预约。仅补现有message里的行号/原编号，保留code/status/无写入，不新增JSON字段或公共接口。 |
| C07 | blind-hunter | low | patch | 未显示预计更新时间和释放核实时刻 | DTO已含两字段，但用卡详情未展示；直接补中文标签与既有format，无新业务判断。 |
| C08 | blind-hunter | low | patch | 成功空设备目录缺少空态解释 | 空catalog成功后不报错却仅显示重试按钮；直接补无设备说明，仍保留重新读取能力。 |
| C09 | blind-hunter | false | rejected | 要求在预约行自动创建拟改草案 | 当前手填ID→服务端取真实before→人工核对的流程完整有效，无错误记录自动指向证据；这是便利性新功能建议，不是缺失验收行为。 |
| C10 | blind-hunter | low | patch | 503无服务器异常原因日志 | 已捕获数据库/事务配置错误但只返统一503，维护人员无法区分重试故障与部署配置；局部logger.exception保留安全响应，不记录草稿内容。 |
| E01 | edge-case-hunter | low | rejected | 1988等夏令时历史日期显示+9与输入+8不同 | 两者代表相同时点，架构明确显示Asia/Shanghai，服务端时段回显精确；历史夏令时确有小时显示差，但非当前/未来维护。改固定显示或历史输入需另定策略且违背现有IANA约定，不为极少用法增加新规则。 |
| E02 | edge-case-hunter | low | rejected | 预约ID超过JS最大安全整数 | 逐项保留，证据同C04/首轮B08，分类前未合并；仍为低影响系统ID范围边界，不新增表示/传输策略。 |
| R02 | root-visual | low | patch | 界面直接显示CONFIRMED/WAITING/PROCESSING | 最终真实Chromium截图可见内部枚举，不利于管理员理解；直接替换为已有含义的中文标签，业务枚举和DTO不变。 |

13项中7项局部修补、6项拒绝；无产品待决。Rejected附录即上表6行（C02/C04/C05/C09/E01/E02），每行保留反证或低影响不扩展原因。

复核新增F01（acceptance-auditor，low，patch）：新空目录提示在列表读取失败、编辑草稿清除error后会误称未登记。逐项核实为真；已直接改中性“当前没有可用的 GPU 列表，请核对设备登记或重新读取。”，不增状态分支，原身份恢复用例增加失败后编辑及重试保草稿断言。与C08不是同一个失败原因，独立保留。复核14项合计8条修补、6条拒绝，均已落盘；无影响验收残留。

### Review Findings

- [x] [Review][Patch] C01：仅新预览严格验证ISO语法及日历；真实Node旧版接受2月30日的证明与最终拒绝证明保留。
- [x] [Review][Patch] C03：空表单及未填拟改通过已有字段错误关联、中文标签与首错focus处理。
- [x] [Review][Patch] C06：404现有message注明拟改行号和原编号，原code/status不变。
- [x] [Review][Patch] C07：用卡详情展示预计更新时间和释放核时时刻。
- [x] [Review][Patch] C08：空目录提供说明和重新读取路径。
- [x] [Review][Patch] C10：503服务端记录异常栈，不记录草稿内容，保持原安全响应。
- [x] [Review][Patch] R02：仅呈现改中文状态，原业务枚举不变。
- [x] [Review][Patch] F01：读取失败后的空态改中性提示，保留原数据来源的不确定性。

Rejected：C02 false（有效入站由服务端共享谓词权威判定）；C04/E02 low（既有安全整数范围，扩展契约非本轮直接纠正）；C05 low（未证实正常请求超时，不增列表限额策略）；C09 false（手填核对流程完整，快捷生成是便利性新功能）；E01 low（IANA历史夏令显示仍为相同时点，保持既定显示规范）。


## Design Notes

无意图缺口、无迁移/外部副作用。NO_HEAD沿已验收3.5源包168文件做隔离差异；用户已授权连续实施、独立审查和修补，不另设中间审批。4.2保存/确认/生效不提前实现。

## Verification

完整accounts/devices回归、现有Chromium及新增预览、真实PG快照/只读约束、原预约/领取接口并行、Django/迁移与正式构建。每条矩阵实际运行并通过。root负责最终整体验证、同版归档及停止本轮隔离实例，状态先review待验收。


## 实测结果与交付状态

实际实施/独立审查完成：2026/11/19 21:21:58（北京时间）。故事保持in-review、冲刺review，沿本聊天用户逐条验收后再done的口径；迭代实际完成栏仍待验收，确认时据本记录回填。史诗4仍in-progress，不开始4.2。

| 验证 | 实测 |
| --- | --- |
| accounts/devices完整回归 | 401 PASS，1066.774秒；随后只在新预览入口/组件做局部审查修补 |
| 最终后端预览专项 | 15 PASS，10.812秒；覆盖最终404行号/只读异常日志、全部10AC、有效预留及真实原安排并行 |
| 最终构建Chromium | 202 + 单独通知专项6 = **208 PASS**；其中新预览17 PASS82.053秒、原设备13、取消等待25、原12套147；默认通知专项6 PASS40.314秒 |
| NFR-003 | 600次，三轮P95 859.1 / 857.8 / 849.6毫秒；失败/超时/抽样不一致均0 |
| NFR-005回归 | 3.568935秒，默认1秒扫描，含通知失败重试和在途2秒旧GET，到完整DOM≤5秒 |
| 静态与同版 | Django check、makemigrations --check、正式构建及相同构建复现均PASS；133项运行文件前后SHA-256一致 |
| 前期证据与清理 | 3.1–3.5原证据及验收哈希未改；只停止本轮16417隔离PG，核对数据目录、binary、PID和端口，未触及其他服务 |

完整401回归发生在最后7项局部修正前；最终15项再次覆盖新预览endpoint。34个既有view函数AST与89份既有backend文件同时与已验收3.5基线一致，旧预约/登记/领取/取消业务未修改，证明见root-existing-business-parity.json。最终208浏览器、性能及构建复现均对index-Cjro-b47.js/index-CZUDV_NR.css实测；不把前版17项79.533秒重复计入208。

build审查原13条逐项记录，11个共同根因修补、1条低影响拒绝；独立code-review四层和最终复核14条逐项记录，8条修补、6条拒绝，无未解决high/medium及产品待决。原CSRF失败和异常日期误受理证据同修复后证明一起保留。源包基线为3.5已验收168文件，无Git HEAD，不暂存全部历史或创建混合初始提交。

证据：最终核验（工程内 `_bmad-output/implementation-artifacts/evidence/4-1/final-verification.json`）、208浏览器汇总（工程内 `_bmad-output/implementation-artifacts/evidence/4-1/root-final-browser-combined.json`）、三轮压测（工程内 `_bmad-output/implementation-artifacts/evidence/4-1/root-nfr003-final/browser-load.json`）、源码及构建清单（工程内 `_bmad-output/implementation-artifacts/evidence/4-1/reviewed-source-manifest.json`）、校验清单（工程内 `_bmad-output/implementation-artifacts/evidence/4-1/checksums.json`）。10AC逐项映射及复跑见verification-4-1.md。维护保存/版本确认/生效留4.2，真实故障/维护及核实入口联验继续按前期待办保留。


## 用户验收关闭

2026/11/20 22:10:28（北京时间）用户确认4.1通过，故事和冲刺done，实际完成按实施/复审记录2026/11/19 21:21:58回填。原702项证据校验全部一致，源码/构建包及原失败证明不改；新增acceptance.json与acceptance-checksums.json单独记录关闭。
