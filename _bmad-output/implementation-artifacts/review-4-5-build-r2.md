# 4.5 回环1后三层审查逐条裁决

差异18文件，+2173/-5，169619字节，SHA256 8a70c55913dab2923d8ebb3a123711f4b8f634b4bd9ae966566155bac0be156d。三个独立审查者均返回后才裁决；blind floor=min(floor(sqrt(169619/1024)+1),10)=10。

| ID/来源 | 发现 | 裁决及证据 | 路由 |
|---|---|---|---|
| L1B1 blind | edit在检查原预约缺失前改selected等，可能混入上一方案草稿 | medium：edit先赋selected/version/reason再return，未清旧adjustments；切到不可改方案后保存会把旧草稿绑到新方案 | patch，先验证再原子替换草稿 |
| L1B2 blind | 重开仅恢复编号不恢复原表单 | medium：restore仅pending/uncertain，entry.data完整却未重建字段；已结案失败后输入丢失 | patch，恢复创建/改版原输入并保版本 |
| L1B3 blind | 自动查回遇瞬时网络/503停止 | medium：schedule回调的catch不再次schedule，在线恢复后仍停在未知 | patch，保号、有上限退避查回 |
| L1B4 blind | Number精度舍入使不同显存值被认作相同回执 | medium：validateAction使用Number相等，长十进制尾数可不同而比较相等；违背已补的原参数校验 | patch，精确十进制规范化 |
| L1B5 blind | 极小合法正数下溢为0，整个options被拒 | high：parse_memory允许任意正十进制，reservation验证Number>0不等价，原0.000…正值可阻断整页面 | patch，与L1B4同根因但保留本条独立裁决 |
| L1B6 blind | 修改已取消/关闭历史字段也失效当前方案 | false：当前业务没有更新历史登记事实的入口，取消重放返回原结果、维护/恢复仅处理有效名额；有效→取消的generation递增正是所需。所述后续手工修改历史不是本次可达业务操作 |
| L1B7 blind | 所有操作锁完整管理员集合，跨卡串行 | low，carried：与首轮B8同位置同事实，仍按已记录P3处理，不重复修补；资格快照正确性保持 | 已有P3，复杂优化本轮拒绝 |
| L1B8 blind | recover在共享循环中同步等业务锁，拖延后续恢复及普通扫描 | high：recovery_loop依次scan_recovery/scan_due/recover；recover逐笔settle会等GPU/User锁至处理截止，一笔阻塞可使其他卡请求不必要超时 | patch，沿既有扫描原则非阻塞跳过，下一轮补扫并隔离单笔异常 |
| L1B9 blind | 已到点/已开始原预约仍可选并保存，要求无效确认 | medium：options仅过滤CONFIRMED，content不查到点/started_at；执行才必拒，造成无法实施的确认任务 | patch，选项与保存同步检查可编辑性，执行仍再查 |
| L1B10 blind | 可转交当前协调人产生无效历史/版本 | low：target可以等于当前coordinator，重复改变revision但责任不变 | patch，直接拒绝同人并排除下拉项 |
| L1E1 edge | 编辑不可用原预约时草稿串方案 | medium：同L1B1，明确可达两份方案切换 | patch，根因组L1B1/L1E1 |
| L1E2 edge | device_id=true在GPU1时被字典当成整数1 | medium：devices.get(True)可命中已锁的原GPU1，类型保护只在lock_set收集目标时，content无严格类型校验 | patch，两种方案目标卡均严格正整数 |
| L1E3 edge | 唯一管理员有多个旧有效等待时只检查首个，后一个可自行提前 | high：recusal以user_id列表index取第一处；迁移兼容保留同账号多条旧等待，不能靠新入队防重替代旧数据安全 | patch，每条本人等待ID逐一验证原先在前者 |
| L1E4 edge | 重开PROCESSING原号不恢复自动轮询 | medium：restore只缓存，watch只refresh列表，无schedule；在线页面仍未知到手动查回 | patch，组L1B3/L1E4，保存/改版原输入另由L1B2处理 |
| L1V1 verification-gap | 批次真实写入后跨过截止的回滚路径没有测试 | medium：预验证缺口，现有在settle前过期或注入DatabaseError，不能证明内层CoordinationError超时回滚 | patch，写入后推进时钟，核对全批/用卡/占用/版本不变、applied_at空及原号冻结超时 |

无新的产品待决事项。除上表拒绝项及已有P3外，均为已演示状态上的内部直接修补/测试，不新增公共响应或入口，按patch交同一回环实现者。原始裁决逐条保留，再按根因合并工作项。
