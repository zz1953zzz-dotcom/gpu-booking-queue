# 4.1 实施与验收补充

用户授权条件齐直接实施、审查并修补。只读预览没有不可逆操作、迁移、外部发布或产品待决；完成先review待验收。3.1–3.5及史诗3已done，原证据不改。

## 接口与范围

POST `/api/maintenance/preview/`，仅当前admin/兼任，复用admin_api(POST)：真实CSRF中间件、X-CSRFToken、X-Device-Session必需，普通member403，失效会话401，旧绑定409 SESSION_CHANGED。不改变组员本人列表权限，不向响应加入电话/邮箱。

JSON严格只收`device_id,start_at,end_at,reason,adjustments`。前四项必填，adjustments默认[]；目标ID为正整数（拒绝bool），起止是带时区ISO8601且end>start，原因去两端空白后1–1000 Unicode字符，可多行、不得NUL/非法Unicode。维护预览不套申请7天/480分钟，过去/跨年/长时段亦可只读分析，不能被当成可生效。

每条adjustment收`reservation_id,start_at,end_at`，可带`device_id`指拟改目标卡，不传沿原卡；拒绝多余字段、重复reservation_id、无效时段/ID。原记录必须仍为维护目标GPU上的CONFIRMED预约；真实成员、原设备/时段/版本从服务器读取，不能传入伪造before/owner。目标卡须存在。仅展示假设，不检查或承诺其未来可被批准，不代办修改/缩短/换卡。可多条，不静默只显示第一条。保存时最新复检及原版本确认留4.2。

200完整结构：`{server_time,preview_only:true,device,maintenance:{start_at,end_at,reason},reservations:[],uses:[],holds:[],waiting:[],adjustments:[],handoff_blockers:[]}`。device沿device_data。前三类每条含`id,device_id,person:{id,name},start_at,end_at,overlap:{start_at,end_at}`；预约额外version/status，用卡保留实际释放/预计信息但确认交集只用确认start/end，预留额外status/visible_at/expires_at/processing_started_at/processing_deadline_at/allocation_id（可null）。同类ID唯一，按原开始/ID稳定排序；全部符合的记录都列出，不截断。

waiting只列目标卡WAITING，按原registered_at/sequence/id，保留历史null时长/时间/序号；含id/person/status/registered_at/sequence/duration_minutes，不授予新顺序，不预测未来能否匹配。READY/PROCESSING通过有效预留列出，不重复作为等待人数。

adjustments每条`{reservation_id,person,before:{device,version,start_at,end_at},after:{device,start_at,end_at}}`，before为同一快照当前原值。即使拟改已避开维护，也保留原重叠列表，不伪装已改。handoff_blockers单列未释放及释放待核实（包括确认已结束但未释放）记录编号/人/原确认时段/原因，不把预计结束当实际释放，不虚造与维护的确认交集。

400 INVALID_INPUT与字段错误，目标卡404 DEVICE_NOT_FOUND，原拟调整预约已非本卡CONFIRMED或不存在404 RESERVATION_NOT_FOUND；读取失败503 PREVIEW_UNAVAILABLE。HTTP方法405。失败不返回可用的旧成功结果。

## 只读与并发

顶层事务先SET REPEATABLE READ READ ONLY，再以数据库时钟（search.now可复用）建立统一快照，所有业务查询与序列化在其中完成；不要在任意已有事务里静默降为多快照，生产无ATOMIC_REQUESTS，测试用TransactionTestCase/LiveServer而非外层TestCase假装RR。不select_for_update，不保存plan/version/approval，不调用预约/领取修改、结案、匹配、通知或扫描。

预约取CONFIRMED；用卡取current_use_at且确认时段交集，STARTED预约不与其use重复统计；holds复用valid_hold_at，覆盖READY、及时PROCESSING及尚未落库的有效入站保护。已释放用卡/无效或未可见预留/其他GPU不入主交集。统一[开始,结束)，交集max(start)/min(end)。pg_locks是实时外部登记，不宣称其属于MVCC快照；沿既有共享保守规则。先提交的占用必须可见，读取期间才提交的下一次预览可见，不混合业务表旧新状态。

## 页面

新增独立MaintenancePreview组件，App管理员gate包含兼任，沿设备会话binding/key和身份事件。明确“仅预览，原安排保持不变，尚未保存或生效”。表单选择GPU、北京时间起止、原因，多个可添加/移除拟改项（原预约ID、拟改目标GPU及起止）。每条显示真实原安排和草案；原预约ID可从预览重叠项获取，不虚构自动改排。没有保存/生效按钮，无localStorage变更请求或匹配事件。

api.js不能直接调用设备write()（POST要求201+device且带写入未知文案）；用独立只读CSRF POST：request csrf→检查abort→绑定header+JSON POST、期望200并校验完整schema/输入回显/精确交集/同卡/身份及before/after。缺字段、矛盾ID/时段等保持“预览尚未核对，请重试”，不显示成功。

改任何草稿字段、提交刷新、失败、身份pending/unverified均立即隐藏旧预览；同步flush watcher、代次+AbortController及请求草稿副本，只有同代同binding同输入的返回可用，迟到finally不得覆写新busy/error。身份错误先隐藏全部旧私有结果/列表再核对，确认换号丢弃旧草稿；常规校验/网络失败保留可编辑输入。同账号重核后可重新提交。控件有label/error关联，loading/status/alert和键盘路径，Vue转义原因/人名。

## 验证与环境

10AC全部逐项映射；独立初态分别测预约17–19→17–18、当前use15–17→16–17、有效hold15:50–16:30→16–16:30；再测同卡多笔三类联合不漏列。边界16结束/18开始不重叠、1微秒/跨年、长维护及不受申请限制、实际释放而非预计、READY/PROCESSING截止和有效未落库入站、其他卡及失效记录排除、私有成员可被管理员识别但不泄露联系方式。

全业务模型前后快照完全不改，无新plan/issue/reservation/use/hold/wait/申请/取消/分配/通知/匹配事件。并发真实成员预约/登记开始/领取在预览期间不被阻止；读取前提交可见，读取中提交不混合、下一次可见；保留旧原编号/确认时段。权限分支各3轮，异常/坏输入/换号无业务写入。Chromium真实admin/dual及member拒绝、表单/拟改/全部交集、失响/坏schema/慢旧响应/改输入/身份变化/键盘，保存JSON/截图。

TEMP/gpu-story41-current.txt是本轮lab，根会话创建独立PG（计划16417、story41_control），env.ps1中有$py/$pg；每套全新POSTGRES_TEST_DB，代理不得停止实例。基线为evidence/3-5/reviewed-source.zip（168文件）及lab/baseline35，Git无HEAD，不暂存/提交全部历史；root做完整accounts/devices、既有178项Chromium及新增、NFR003必要回归、Django/迁移/正式构建/只读PG审计、独立审查和同版归档。相关专项证据统一写当前lab/implementation-*；不要写错为旧env链覆盖的$lab，使用$story41Lab。

## 原编号AC

原文见epics.md 4.1编号表：01目标卡GPU-A；02预约交集17–18；03用卡交集16–17；04有效预留交集16–16:30；05不含16结束预约；06小周原17–19拟18–20；07只含目标卡两笔WAITING；08业务记录快照不改；09维护16–18；10原因更换风扇。序言“8条”是文字计数差异，实际10条均须测试，不删减。


## 最终实测映射（全部PASS）

实际开工2026/11/19 19:54:30，实施/审查完成2026/11/19 21:21:58，状态review待用户验收。后端完整401（最后局部修补前）及最终预览15均过；最终Chromium208、NFR003600次及NFR005均过。34个既有view函数及89份backend文件保持原3.5基线，最后修补只在新预览入口和组件；最终JS Cjro-b47、CSS CZUDV_NR，构建再现与133文件哈希一致。

| AC | 断言与实测证据 |
| --- | --- |
| AC-4.1-01 | 真实目标device_id返回GPU-A；后端test_ten_acceptance_criteria_and_all_overlaps_are_read_only及Chromiumtest_admin_ten_acceptance_criteria_and_snapshot_unchanged |
| AC-4.1-02 | 预约17–19仍完整列出、交集17–18；同上及独立single_category |
| AC-4.1-03 | 未释放用卡15–17交集16–17；预计已结束也按确认时段保留，test_confirmed_use_overlap_survives_earlier_estimated_end |
| AC-4.1-04 | 有效预留15:50–16:30交集16–16:30；PROCESSING过原窗口但处理未到期页面仍列出；真实未落库及时ingress由test_unpersisted_timely_claim_ingress_is_included_until_its_deadline覆盖 |
| AC-4.1-05 | 16结束及18开始均不计重叠，1微秒相交计入且页面展示差异；microsecond_cross_year及one_microsecond_overlap |
| AC-4.1-06 | 小周原17–19/版本7、拟18–20并保留原重叠；多条/换目标显示真实before与草案after，dual_multiple_adjustments |
| AC-4.1-07 | 只含目标GPU两笔WAITING，另一卡及READY排除；历史null保留，multiple_adjustments_truthful_originals_and_null_wait_history |
| AC-4.1-08 | 全devices业务表前后完全一致；真实PostgreSQL拒绝INSERT；预览暂停时本人预约、登记开始和领取实际接口成功；test_preview_does_not_block_member_booking_start_or_claim |
| AC-4.1-09 | 16–18带时区时段保持相同时点，页面北京时间显示；长/过去/跨年不套7天480分钟；非法offset/日历响应拒绝 |
| AC-4.1-10 | 原因“更换风扇”去两端空白回显，Unicode strip/FEFF与服务器一致，页面转义脚本字样；python_reason_whitespace_and_bom_echo |

附加：权限/CSRF/绑定各3轮；缺字段、错交集/顺序/ID/前后版本、真实旧CSRF换号、身份恢复后GET失败/编辑草稿/重试、慢旧响应、所有草稿失效、键盘/逐行首错与保留输入均PASS。合法PROCESSING浏览器展示领取处理中和精确处理截止；超长ID/1988历史夏令显示等低影响拒绝理由保留在故事卡，不扩大既有接口策略。

NFR003三轮P95 859.1/857.8/849.6ms，600次失败/超时/抽样不一致0；NFR0053.568935秒，默认1秒扫描及失败重试/旧GET完整计入。最终证据在evidence/4-1；原失败证明标为修补前，不计为最终未通过。隔离PG16417已核对PID/目录/二进制/端口并停止，原3.1–3.5所有证据校验继续通过。
