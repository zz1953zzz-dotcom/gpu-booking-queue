# GPU预约与排队系统｜小组交接

本包对应课程红框要求，并补充同学要求的迭代计划、运行测试说明及详细录屏操作脚本。先解压完整文件夹再操作，不能直接在ZIP内运行。历史证据文件名较长，建议解压到较短目录（如 `D:\GPU课程`）。

本次实跑：**546项后端测试通过**，前端构建、原请求恢复校验及3账号/3GPU演示启动检查通过。完整Chromium套件本次未重跑，视频按用户要求不制作。

## 交给同学的内容

| 文件或目录 | 用途 |
|---|---|
| [decision-log.md](decision-log.md) | 原33条决策及实施验证索引，其中8条否决/实质修改；追加本次交接说明 |
| [iteration-plan.md](iteration-plan.md) | 两轮冲刺、24个故事及已有实际起止时间；计划日期待团队确认 |
| [sprint-status.yaml](sprint-status.yaml) | 4个史诗、24个故事均done；复盘仍optional |
| [backend](backend/) / [frontend](frontend/) | 完整业务源码、迁移、锁定依赖、后端测试和浏览器测试 |
| [01-test.cmd](01-test.cmd) | 双击：独占测试库 → 后端完整测试 → 构建/JS校验；任何步骤失败会返回失败 |
| [02-start-demo.cmd](02-start-demo.cmd) | 双击：独立数据库 → 迁移 → 演示数据 → 服务和扫描任务 |
| [录屏操作说明.md](录屏操作说明.md) / [demo](demo/) | 约10分钟录屏脚本：逐步输入、按钮和预期结果（本包未附视频） |
| [docs/requirements-evidence.md](docs/requirements-evidence.md) | 30FR/5NFR逐项测试证据；NFR004真人部分仍未完成 |
| [docs/handoff-validation.json](docs/handoff-validation.json) | 本次整理后实际复跑结果，和历史验收分别记录 |

## 第一次运行

1. 使用 Windows 10/11，先安装 **Python 3.14、Node.js 24（含npm）、PostgreSQL 17**。原项目锁定基线为 Python 3.14.10、Node 24.22.3/npm 11.19.1、PostgreSQL 17.12；项目依赖使用包内锁文件安装。
2. 安装时将 Python / Node 加入 PATH；PostgreSQL 安装在默认 `C:\Program Files\PostgreSQL\17` 时会自动识别。无需创建数据库或填写现有数据库密码。首次安装项目依赖需要联网。
3. 双击 `01-test.cmd`，等待控制台完成。看到 `OK` 且最终退出码为0才表示通过，窗口会保留结果。新测试日志保存于 `.local/test-日期时间/backend.log`，同目录 `result.json` 记录退出码和结论。
4. 双击 `02-start-demo.cmd`。启动就绪后自动打开 `http://127.0.0.1:5173/`；使用 `.local/demo-accounts.json` 中本机随机生成的演示账号密码。`demo-member`、`demo-waiter` 是组员，`demo-admin` 是管理员。
5. 演示数据是3个虚构账号、3张GPU。原数据再次启动保留；结束时在启动窗口按 Ctrl+C，会关闭本次启动的前后端、扫描任务及本包数据库。

找不到依赖时请按错误提示安装；自定义安装路径可在 PowerShell 设置 `GPU_PYTHON`（python.exe）、`GPU_NODE`（node.exe）、`GPU_NPM`（npm.cmd）、`GPU_PG_CTL`（pg_ctl.exe），再执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\launch.ps1 -Mode test` 或 `-Mode start`。启动端口8000/5173须空闲。

脚本在 `.local/postgres-data` 内初始化独立、仅监听127.0.0.1的演示实例，使用随机数据库密码；完整测试用每次唯一的新测试库。`.local/`、`.venv/`、`node_modules/` 是本机生成内容，不应转发或提交。不要把POSTGRES变量指向业务库。

## 测试包含什么

`01-test.cmd` 依次安装锁定依赖（仅首次/锁文件变化）、构建前端、执行 `frontend/tests/recovery_validation.mjs`，再运行 `python backend/manage.py test accounts devices --noinput -v 2`。后端包含真实PostgreSQL事务、并发、权限、截止、迁移和请求恢复检查。全量测试用时较长，请不要同时做性能测试。

本入口不自动重跑全部浏览器专项；原Playwright脚本完整保留。需要复跑时，在项目虚拟环境执行 `python -m playwright install chromium`，根据 [详细技术说明](docs/original-README.md) 配置每套独占测试库和证据目录，执行对应的 `frontend/tests/browser_*.py`。原546个后端、299项Chromium和11项跨故事联验结论属于原包验收；本次结果只按本次实跑记录说明。

## 课程提交前还要补的材料

源码故事完成与课程材料齐全分别记录。真实Git多次提交历史、成员姓名学号和贡献、原计划日期、实验A/B原始资料、NFR004真人60分钟接手及SM01/SM02真人测量尚未提供。录屏操作脚本不能代替这些记录，详见 [交付缺项](DELIVERY-MISSING.md)。

本包保留原始文字/JSON/日志及4.5最终浏览器和关键NFR截图；省去BMAD安装技能和重复的历史截图，被文档直接引用的课程资料保留于_references及原证据路径，以便传给同学。`omitted-historical-images.json` 列出省略图片，完整原图在用户提供的原ZIP。本包清单及SHA见 `HANDOFF-MANIFEST.json`；旧证据清单只描述原归档，不能用来要求本精简交接包包含所有旧图片。

AI使用：本次文件整理、辅助脚本和录屏操作说明由Codex协助完成；不将自动操作记作真人接手实验或小组成员贡献。

