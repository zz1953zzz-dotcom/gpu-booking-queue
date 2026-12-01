# 规划深度受控补测的原始材料

`protocol.json` 是实施前冻结的配对、主机约束和统一门槛。`公开实验对话.json` 收录同日四个会话可导出的公开进度、最终答复及两组任务原稿。X 含工作流中的实施子会话，两个实施任务使用同一位独立评审。模型与推理档的实际值在 `result.json`。两组分别观察一个故事；正式同一真人操作者条件另行登记。

`X.patch` 和 `Y.patch` 从冻结前端导出。分别将随包 Git 切到 `3e05048` 的两个独立副本，对各自副本运行 `git apply <补丁文件>`。X 的就绪故事见 `X-story.md`。`X-local-browser.log` 是该侧工作流额外完成的组件验证。

从准备好 Playwright 的 Python 运行同一个评审脚本。将路径替换为复现机的副本和已缓存的工具目录。预先准备 Node 24、npm 的离线依赖缓存及 Playwright 对应的 Chromium。每次给输出目录单独命名。统一浏览器评审使用相同合成读适配器，实际发布应用的完整浏览器回归在上层 `full/`。

```text
python review_browser.py X/frontend reservation run-X --node-dir NODE目录 --browsers 浏览器目录
python review_browser.py Y/frontend usage run-Y --node-dir NODE目录 --browsers 浏览器目录
```

逐项比对 `X-browser.json`、`Y-browser.json`。首轮独立评审答复位于公开会话的 `/root/common_reviewer`。配对中 left 对应 Y，right 对应 X。
