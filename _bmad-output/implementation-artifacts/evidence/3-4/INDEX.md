# 3.4 验证证据

状态review，待用户验收。实际开工2026/11/19 13:23:55；实现与复审完成记录14:49:41（北京时间），实际完成栏未提前填入。

| 验证 | 最终结果 | 证据 |
| --- | --- | --- |
| 完整后端 | 363/363，336.826秒 | [日志](root-final-backend.log) |
| 既有浏览器 | 128/128，各组独立库 | [汇总](root-final-browser128.json) |
| 领取浏览器 | 19/19，112.874秒 | [日志](review2-targeted-browser.log) · review2-targeted-browser下JSON/截图 |
| 发布与时效浏览器 | 6/6，46.096秒 | [日志](root-final-claimbrowser-v2.log) · root-final-claimbrowser-v2下JSON/截图 |
| CONS-02 | 45轮，重复/不一致0 | [独立连接、锁等待和表快照](root-final-claims/test_cons02_forty_five_independent_connection_confirm_orders.json) |
| NFR-005 | 3.572546秒，≤5秒 | [默认扫描、失败重试、2秒旧快照至完整DOM](root-final-claimbrowser-v2/test_daemon_retry_with_old_two_second_snapshot_in_flight_completes_dom_under_five_seconds.json) |
| NFR-003回归 | 600次；P95 553/792.1/764.1ms；错误/超时/不一致0 | [逐请求及环境](root-search-load/browser-load.json) · [日志](root-search-load.log) |
| 历史升级 | 0019合法inactive→0020，无伪造时间 | [独立探针](legacy-migration-probe.json) · root-final-claims下历史迁移JSON |
| 审查 | Build三层、独立code-review四层、原审查者两次限定复核；high/medium未解决0 | [逐条裁决及复核](independent-review.json) · 故事卡Review Findings |

[15条验收映射](ac-mapping.md) · [最终验证及时间记录](final-verification.json) · [同版源包](reviewed-source.zip) · [正式构建](reviewed-build.zip) · [源码清单](reviewed-source-manifest.json) · [构建清单](reviewed-build-manifest.json) · [全部证据校验和](checksums.json)。

最终口径以本索引所列结果为准。旧阶段、首次迁移失败、浏览器夹具错误、并行克隆触发库名保护及只读占位框导致的测试等待错误均保留；最终未削弱精确测试库保护、原窗口或2秒慢响应断言。root-final-browser128.log是失败的克隆汇总尝试，成功结果是root-final-browser128.json及各root-final-browser_*.log；复跑辅助脚本run_isolated_browser128.py与run_browser_class34.py使用各组独立精确库。

数据均为隔离测试记录。NFR-003使用本机正式构建及Django LiveServer WSGI，CPU、逻辑处理器、数据库配置和数据量在原始JSON；物理内存未采样，不替代课程目标机部署验收。隔离实例已核对数据目录、进程、二进制与端口后停止，失败克隆已清理，见[root-postgres-cleanup.json](root-postgres-cleanup.json)。

3.3原910项证据及验收校验和未变：[前期证据完整性](previous-evidence-integrity.json)。真实取消页面/入口、完整维护/核实入口及其他后续联验仍按故事卡保留。
