# 4.5 显式 bmad-code-review 四层裁决

范围：18文件，+2395/-5，188859字节，SHA256 4abd6e8413ce066e5775300a819ca70b4edbf843d62e58f0b8b21e22a50448fd。full模式，故事和技术上下文已加载。盲审、边界、验证缺口、验收对照均已启动并返回后才逐条裁决；无失败层。边界层返回合法空发现，不作为审查失败。blind floor=min(floor(sqrt(188859/1024)+1),10)=10，实际提出11项。

| ID/来源 | 发现 | 裁决与证据 | 路由 |
|---|---|---|---|
| C1 blind | 无效时段抛InvalidPreview绕过持久回执 | medium：content的period异常继承ValueError，未进mutate的CoordinationError保存分支；同UUID可改参再建方案 | patch，转换到既有持久错误路径 |
| C2 blind | 所有写锁完整管理员，跨卡串行 | low，carried：首轮B8及L1B7同事实，按既有P3不再改锁集协议 | 已有P3，本轮复杂优化拒绝 |
| C3 blind | 非执行写没有事务/锁等待上限 | medium：只有receipt存在才bound_transaction，create/version/decision/transfer可无限等锁且无回执；明确等待预算可按现有窗口处理，未知保原号 | patch，内部有限预算与真实锁超时验证 |
| C4 blind | 本人等待确认没有GPU标识 | medium：valueText等待分支只有wait_id/名次/账号/时长，设备ID已有但未呈现，无法直接辨识被调整哪张卡 | patch，显示实际GPU标识至少设备ID |
| C5 blind | 管理员预约前后项不显示所属人 | medium：数据user_id已有，预约valueText省略；多预约与逐人确认不能对上 | patch，显示原所有者ID |
| C6 blind | 转交下拉仍提供受影响管理员 | low：后端已拒绝这些目标，前端却可选，直接过滤即可 | patch |
| C7 blind | 丢掉冲突详情，仅通用提示 | medium：ARRANGEMENT_CONFLICT返回具体source及overlap，run只保message；管理员无法就本次失败核对哪笔和何时冲突 | patch，呈现具体预约/来源/卡/重叠段 |
| C8 blind | 存储恢复后按钮仍因storageBlocked不能用 | medium：清终态记录异常会设storageBlocked，refresh只lists且不重新restore；存储恢复也须重开才解锁 | patch，明确重查存储，未知原号不可丢 |
| C9 blind | 历史只显示原始JSON | medium：history使用JSON.stringify的pre，既有前后项/意见数据具备但没转成用户可读记录 | patch，可读版本/原后安排/意见历史 |
| C10 blind | 未展示真实转交历史 | medium：plan.transfers已返回previous/coordinator/actor/revision，但模板不显示，无法在页面复核实际承接 | patch，展示既有审计字段 |
| C11 blind | 全量历史及N+1增长 | low，carried：首轮B9同事实，无本轮新变化，保持历史性能P3 | 已有P3，本轮复杂分页拒绝 |
| CV1 verification other | 改序后的维护预览被旧登记排序校验拒绝 | high：maintenance_preview服务按effective_order排序，但api.js仍要求registered_at/sequence/id；反转两名有效等待即使响应合法也RESPONSE_UNREADABLE | patch，约定数组为服务端有效顺序，去除不再成立的原登记顺序推导，保留逐项/去重/隐私/时段校验；真实改序→预览联验 |
| CA1 acceptance | member角色撤回未与本人确认提交串行 | medium：只锁admin Group及关系，member关系可在identity之后删除，意见仍写入；违背M9锁内资格 | patch，保护本人member角色关系/相关Group，真实PG角色撤回竞争 |

无decision-needed。patch共11项，低优先级carried两项；不增加新HTTP入口/响应字段或改变冻结政策。用户已明确授权修复影响验收问题，本轮直接实施、只跑相关验证，最终再全量。同号丢响应及原安排不变仍须保持。

## Rejected

- C2 low：已有完整资格锁正确，收窄多处协议属于复杂优化，当前未证实验收性能超限，保留既有P3；C3有限等待预算单独修复。
- C11 low：当前数据未产生验收错误，新增分页公共接口不属直接修正；保留既有P3并实测现有NFR。
