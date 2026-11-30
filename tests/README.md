# V2.2 测试与证据

根目录 [01-test.cmd](../01-test.cmd) 是快速入口，[04-full-test.cmd](../04-full-test.cmd) 是完整入口。失败返回非零，详细结果保存在.local/check-日期时间。所有浏览器业务请求均访问真实本机API、PostgreSQL和扫描进程，不模拟业务响应，不修改业务时钟。

| 检查 | 快速入口 | 完整入口 |
|---|---|---|
| 锁定依赖、Vite正式构建、原请求恢复JS校验 | 是 | 是 |
| 56项账号/申请/查询/维护预览核心后端 | 是 | 包含在完整回归 |
| 全部546项后端 | 否 | 是 |
| system_e2e.py真实浏览器 | 是 | 是 |

本轮82个检查点涵盖：角色导航/拒绝越权直达、未知路由、页面标签与浏览器返回、草稿/筛选保留、列表关键词/状态/分页/空态、按记录办理；预约与改期、立即使用、冲突入队、释放、领取、刷新后持久记录、设备登记与补填、维护真实交集。新增密码显示切换、详情聚焦/Escape/焦点返回及编辑保护、手机导航焦点、减少动态效果、375/768/1024/1440宽度、844×390横屏、200%文字放大和13组代表性色对。82含重复页面切换，不是82个独立业务场景；色对检查不是完整无障碍认证。

本轮最终浏览器与构建结果见 [v22-ui/result.json](evidence/v22-ui/result.json)，截图和色对在其browser目录。56核心后端的原始日志与独立范围报告见 [v22-backend/result.json](evidence/v22-backend/result.json)。该后端执行所属总流程随后在浏览器阶段失败，未把总流程伪写为PASS；最终浏览器另行独立通过。两次开发期失败保留在evidence/v22-attempts，原因见该目录README.json。最终源文件冻结后再运行测试与录制。

SQL再次还原见 [v22-sql-restoration.json](evidence/v22-sql-restoration.json)。每次测试建立唯一gpu_ui_test_临时库、迁移和3账号/6GPU夹具，关闭子进程后移除本次库，持久演示库不清空。

```powershell
python .\tools\check.py --ui-only
python .\tools\check.py --record-only
```

录制入口约10分钟，另建临时库，输出1440×900网页视口WebM。成片MP4无音轨/字幕轨，不捕获桌面或Codex；停留使用真实经过时间，不倍速。成片验证及回执见demo目录。

## 历史证据边界

V2.1的72点和V2.0的54点保留原日期。完整546项后端采用2026-11-27实跑，当前业务后端树相同，本轮未重做完整回归。历史299项Chromium和11项联验未全部迁移重跑；原frontend/tests/browser_*.py部分依赖旧单页定位。

NFR003性能和NFR005精确通知时效继续引用原日期的历史测量；本轮短流程不产生新的P95或时效结论。NFR004真人接手、SM测量和课程实验仍缺原始资料。完整口径见 [requirements-evidence.md](../docs/requirements-evidence.md)，本轮汇总见 [v22-validation.json](../docs/v22-validation.json)。
