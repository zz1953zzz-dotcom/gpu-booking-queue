# 规划深度受控补测的原始材料

`protocol.json` 是实施前冻结的配对、主机约束和统一门槛。`公开实验对话.json` 收录同日四个会话可导出的公开进度、最终答复及两组任务原稿。X 含工作流中的实施子会话，两个实施任务使用同一位独立评审。模型与推理档的实际值在 `result.json`。两组分别观察一个故事；正式同一真人操作者条件另行登记。

`X.patch` 和 `Y.patch` 从冻结前端导出。分别将随包 Git 切到 `3e05048` 的两个独立副本，对各自副本运行 `git apply <补丁文件>`。X 的就绪故事见 `X-story.md`。`X-local-browser.log` 是该侧工作流额外完成的组件验证。

从准备好 Playwright 的 Python 运行同一个评审脚本。将路径替换为复现机的副本和已缓存的工具目录。预先准备 Node 24、npm 的离线依赖缓存及 Playwright 对应的 Chromium。每次给输出目录单独命名。统一浏览器评审使用相同合成读适配器，实际发布应用的完整浏览器回归在上层 `full/`。

```text
python review_browser.py X/frontend reservation run-X --node-dir NODE目录 --browsers 浏览器目录
python review_browser.py Y/frontend usage run-Y --node-dir NODE目录 --browsers 浏览器目录
```

逐项比对 `X-browser.json`、`Y-browser.json`。首轮独立评审答复位于公开会话的 `/root/common_reviewer`。配对中 left 对应 Y，right 对应 X。

## 让同一位同学从实施前重新做

从工程根目录运行下列命令。目标目录每次新建随机子目录，保留已有实验。脚本核对两个输入包的 SHA-256、Git 提交、相同前端树及干净状态。
```powershell
.\backend\.venv\Scripts\python.exe .\tests\evidence\course-quality\experiment-a\prepare_pair.py D:\GPU-study
```
同一同学在同一天、同一宿主和同一模型各开一个空会话。只打开输出目录中的 X 或 Y 作为当前项目。X 使用预置的就绪故事和 bmad-build，Y 只收到原口述需求“帮我给‘我的用卡’列表加个按 GPU 标识筛选的功能。输一部分标识就能查到，没匹配时提示一下，清空后能看到原来的记录。请直接在项目里实现。”亲自操作期间记录起止、会话数及干预，保存两边首次提交再交同一独立评审。不要向实施会话提供历史补丁、评审答案或另一组目录。

| 现场原始记录 | X | Y |
|---|---|---|
| 操作者代号、日期、宿主、模型及档位 | | |
| 起止时间、会话编号、冻结提交与首次评审文件 | | |
| 实施会话／共同评审会话，首轮通过故事数／总数 | | |
| 触犯规则编号、偏离 ADR 编号、done 后返工故事编号 | | |
| 观察截止、版本、后续复验及证据位置 | | |

学习复现实验时，可以在另外一套干净副本上应用历史补丁，运行相同的六项浏览器检查。本次已从两个随包输入恢复后实际复跑，[复验回执](replay.json) 保留每一项结果。
