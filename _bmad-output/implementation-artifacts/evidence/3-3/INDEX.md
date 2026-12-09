# 3.3 验证证据

状态review，待用户验收。实际开工2026/11/19 01:12:17；实现与独立复核完成2026/11/19 02:23:06（北京时间）。3.2已done，原完成2026/11/19 01:02:40，原验收及归档校验和不变。

| 最终测试组 | 通过数 | 耗时秒 | 原始日志 |
| --- | --- | --- | --- |
| accounts/devices完整回归 | 331 | 346.529 | [root-reviewed-backend.log](root-reviewed-backend.log) |
| 既有Chromium | 75 | 374.829 | [root-reviewed-browser75.log](root-reviewed-browser75.log) |
| 原请求恢复Chromium | 25 | 130.459 | [root-reviewed-recovery25.log](root-reviewed-recovery25.log) |
| 主动入队Chromium | 27 | 151.773 | [root-reviewed-waiting27.log](root-reviewed-waiting27.log) |
| 匹配联验Chromium | 1 | 11.457 | [root-reviewed-matching-browser.log](root-reviewed-matching-browser.log) |
| 发布与时效Chromium | 6 | 39.328 | [root-reviewed-claim-browser.log](root-reviewed-claim-browser.log) |

NFR005最终实测 **3.533758秒**：默认1秒常驻扫描循环、释放前已有2秒旧快照、首次通知失败重试、持续2秒读取及浏览器完整DOM；[原始JSON](root-reviewed-claimbrowser/test_daemon_retry_with_old_two_second_snapshot_in_flight_completes_dom_under_five_seconds.json)、截图（历史记录见完整备份：`_bmad-output/implementation-artifacts/evidence/3-3/root-reviewed-claimbrowser/test_daemon_retry_with_old_two_second_snapshot_in_flight_completes_dom_under_five_seconds.png`）。5秒/6秒/未生成另见root-reviewed-publication实际业务时间/表计数专项，常量示例不冒充测量。

- [20AC映射](ac-mapping.md)，[独立审查/逐条分流/回查](independent-review.json)，[机器验证记录](final-verification.json)。
- [10→12→10物理配置结果](config-probe-4c52860e1ff2/result.json)及同目录三次新进程日志；独立源码副本，工作区配置不改。完整真人60分钟接手演练继续待办。
- [最终差异](final-source.diff)、[源码包](reviewed-source.zip)、[构建包](reviewed-build.zip)、[源清单](source-manifest.json)、[证据校验和](checksums.json)。NO_HEAD，未建立提交/推送/部署。
- root-reviewed-matching包含真实业务提交后os._exit(23)及新进程补扫证据、取消/释放/立即和队列联验；root-reviewed-concurrency210及concurrency22保留独立连接原始结果。
- 其他root-full/root-final及review2-browser.log等为历史尝试，包含已修测试故障，不作为末次通过依据。原始日志保留以便追溯。
- 3.4领取写入、3.5等待取消/两类超时、4.3/4.4真实维护核实仍待联验；[中央清单](../../integration-3-2-3-3.md)。
- [环境清理](root-reviewed-cleanup.log)：只停止本任务独立PostgreSQL，其他服务未动。
