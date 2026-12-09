# 4.5 build 独立三层审查逐条裁决

差异：story45-build-r1.diff，18文件，+1837/-5，SHA256 0b664797d777d75fb47112d45bafb29dee2f6da7a26a8ba20d864bd8ece9d8a9。三位审查者均独立、无前序聊天上下文；全部返回后才逐条裁决。blind floor：141660/1024=138.34KB，min(floor(sqrt(138.34)+1),10)=10。

| ID/来源 | 原发现 | 裁决与证据 | 路由 |
|---|---|---|---|
| B1 blind | 旧等待duration_minutes=null使整个options验证失败 | high：模型明确允许null，既有等待兼容用例保留该状态；coordination-api.wait仅接受正整数，连无关预约构建也无法加载 | patch |
| B2 blind | 原预约独立修改后，编辑方案仍复制旧expected_version | medium：edit从旧after取版本，options刷新不更新该字段；虽可手动移除再加入，正常改版入口会持续409 | patch：显式改版时以最新原记录为基线，保留拟议新安排 |
| B3 blind | 成功保存后仍保留新建/旧改版状态，重复新建或下一次改版旧版本失败 | medium：accept仅清pending；selected/draftVersion未更新。成功后清编辑态可直接解决，失败仍保输入 | patch |
| B4 blind | 同号重试收到明确终态拒绝后仍锁住新操作 | medium：recover(true)亦传run(...,true)，catch故意不清pending；查询可解锁但重试本身已明确结案 | patch |
| B5 blind | GET回执未核对操作/目标/版本/意见即清原号 | high：GET只验外UUID、状态整数及code/message；POST已有更强语义校验，恢复不能弱于首次 | patch：复用动作校验 |
| B6 blind | 本人视图仅按本人意见计算READY | medium：plan_data states过滤member_id；其他人未答或反对时本人错误看到READY | patch：全体计算状态后再脱敏 |
| B7 blind | 原预约已变，方案仍显示PENDING/READY | medium：stale仅检查queue_generation；执行会安全拒绝，但刷新状态仍误导继续执行 | patch：只读最新原快照检查 |
| B8 blind | 普通确认也锁全部管理员及组/成员关系，跨卡全局串行 | low：锁集真实过宽，正确性不受损，未证实验收性能超限；优化需改变多处锁集协议 | 留P3，拒绝本轮复杂优化，性能实测另核 |
| B9 blind | 列表加载全部历史与逐项查询，历史增长后变慢 | low：循环N+1真实存在；尚无当前规模超限或丢结果，分页会新增公共接口 | 留P3，拒绝本轮复杂分页，保留后续优化 |
| B10 blind | 多张方案卡共用targetCoordinator，选择会串卡 | medium：单ref绑定所有select，其他卡会同步选中并启用转交 | patch：按方案ID隔离选择 |
| E1 edge | 一人同意、其他人待确认/反对，本人看到READY | medium：同B6独立验证，当前过滤states正会产生该结果 | patch，根因组B6/E1 |
| E2 edge | 不一致恢复回执仍清原号 | high：同B5，错误/成功分支都绕动作语义校验 | patch，根因组B5/E2/V3 |
| V1 verification-gap | 没有真正通过production recovery_loop结案协调请求的测试 | medium：预验证缺口；现有仅直接settle或HTTP轮询，删除loop新调用不会使现有专项失败 | patch：真实PG后台循环成功及超时 |
| V2 verification-gap other | null旧等待使options整体验证失败 | high：与B1同根因，独立核对旧等待测试及模型 | patch，组B1/V2 |
| V3 verification-gap other | 原号恢复验证弱于POST | high：与B5同根因，GET路径代码可确证 | patch，组B5/E2/V3 |

所有发现均先单独裁决再按根因归组。无新的产品规则歧义；修补只纠正既有路径/状态/验证及补测试，不新增公共接口，不改冻结意图。P3保留在故事卡，最终性能结果验证是否影响验收；其余交原实现代理最小修复后针对性复跑。

## 路由更正与回环1

B5/E2/V3在实施时确认必须新增既有回执wrapper.plan_id，属于公共响应字段。因此保留原high裁决和错误回执证据，将该根因组由patch更正bad_spec；其他已实现小修纳入KEEP。补非冻结技术契约、完整归档/校验正向源码后回已验收4.4功能基线，再从修订后的同一故事重建。无需改变冻结意图或向用户重问。初始表及结论保留为真实审查历史，不伪写为始终无bad_spec。
