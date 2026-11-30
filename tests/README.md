# V2.3 测试与证据

最新交付20261130-191758重新构建前端、执行请求恢复校验并录制真实流程；此次录制没有重跑完整95点回归或后端测试，以下原报告保留各自执行时间。新录制结果见 [录制结果](evidence/v23-recording-20261130-191758/result.json)。

[01-test.cmd](../01-test.cmd)运行构建、恢复校验、56核心后端及新版真实浏览器；[04-full-test.cmd](../04-full-test.cmd)扩展为546完整后端。失败返回非零，日志在.local/check-日期时间。

本轮95浏览器检查点通过，含重复导航检查，不是95个独立场景。新范围包括：预约日期/时间轴/列表与目标记录跳转、按服务器分组台账、设备列表/卡片、表头排序、状态快捷筛选、按角色功能搜索、字体实际渲染；同时覆盖原角色保护、草稿、筛选、分页、预约改期、立即使用、冲突入队、释放领取、刷新持久记录、设备登记补填、维护交集。另查13组代表性色对、四种宽度、横屏、200%文字放大和减少动态效果。

最终结果见 [v23-ui](evidence/v23-ui/result.json)，实际字体和截图在其browser目录。[56核心后端](evidence/v23-backend/result.json)从当轮后端通过日志单列，原总流程随后发现前端问题，未把总流程失败伪写为PASS；最终浏览器另行独立通过。两项发现和修正前日志保留在evidence/v23-attempts。

测试/录制均使用唯一临时PostgreSQL库、真实API和扫描进程，无业务响应模拟、不改业务时钟，结束后删除本次测试库，持久演示库保留。SQL再次还原见 [v23-sql-restoration.json](evidence/v23-sql-restoration.json)。

```powershell
python .\tools\check.py --ui-only
python .\tools\check.py --record-only
```

录制正常速度600秒，1440×900纯网页，无解说、音轨和字幕。记录和成片核对见demo目录。00入口使用.NET内置SHA256做文件核对，功能测试仍请运行01。

完整546后端采用2026-11-27同业务代码实跑，本轮未重跑。历史299项Chromium和11项联验未全部迁移，历史NFR003/NFR005保留原日期；没有新的性能或精确通知时效结论。真人接手、SM测量和实验A/B仍需原始资料。完整NFR口径见 [requirements-evidence.md](../docs/requirements-evidence.md)。
