# V2.1 测试与证据

根目录 [01-test.cmd](../01-test.cmd) 为推荐快速入口，[04-full-test.cmd](../04-full-test.cmd) 为完整入口。入口失败会退出非零；报告存于 `.local/check-日期时间/`。

| 检查 | 快速入口 | 完整入口 |
|---|---|---|
| 锁定依赖、Vite 正式构建 | 是 | 是 |
| 原请求恢复 JS 校验，9 个回执损坏分支及独立条目检查 | 是 | 是 |
| accounts / application / search / maintenance_preview 核心后端测试 | 是 | 包含在完整回归 |
| accounts devices 全部 546 项后端测试 | 否 | 是 |
| `system_e2e.py` 新版浏览器流程 | 是 | 是 |

浏览器测试使用真实本机 API、数据库和扫描进程，不模拟业务响应，不修改业务时钟。每次新建唯一 `gpu_ui_test_...` 库、迁移和 3 账号 / 6 GPU 夹具，关闭子进程后删除本次库。演示库保留。每一步都验证实际 HTTP 状态或可见页面，报告保存预约、用卡、等待、领取与维护交集回执。

本轮72个检查点覆盖：页面标签关闭重开、四类记录的关键词/状态筛选、分页、选中记录办理、设备登记后补填资料、手机表格；以及独立导航、组员直达管理员页拒绝、未知路由、页面草稿保留、浏览器返回、外层无长滚动、390px 手机导航及无横向溢出；预约及改期、立即使用、冲突入队、释放、领取、刷新后持久记录、管理员设备登记、维护只读预览。本轮 `run.json` 的 72 个检查点包括重复页面切换检查，不称作 72 个独立业务场景。

`evidence/v21-quick/` 是本轮56项核心及66点初版界面回归，`evidence/v21-ui/` 是补齐设备资料和手机表格等后的最终72点，`docs/v21-validation.json` 为当前汇总。旧V2报告明确保留原日期；后端业务代码未变化，完整546项沿用同日实跑，不伪称本轮重跑。单独复跑：

```powershell
python .\tools\check.py --ui-only
# 全流程录制，使用另一个新建的虚构演示库，约 10 分钟
python .\tools\check.py --record-only
```

`--record-only` 生成 `browser/browser-recording.webm`，只包含 1440×900 网页视口。成片 MP4 无音轨、字幕轨、解说和额外页面。章节停留使用真实经过时间，不对业务时钟或视频速度作更改。

## 历史测试的边界

原 `frontend/tests/browser_*.py` 保留为历史专项源码，部分选择器依赖旧的同时显示所有模块的页面。新版主回归改用 `tests/system_e2e.py`；没有把历史 299 项 Chromium 和 11 项专项联验算作本次重新通过。

NFR001/002 的权限、约束、并发和幂等分支继续由完整后端回归覆盖；恢复的前端 JS 校验本次重跑。NFR003 性能和 NFR005 端到端通知时效沿用 `_bmad-output/implementation-artifacts/evidence/4-5/` 的历史测量，不据本次短流程推导新的 P95 或时效结论。NFR004 自动恢复分支有历史记录，真人接手仍未测。完整映射见 [requirements-evidence.md](../docs/requirements-evidence.md)。
