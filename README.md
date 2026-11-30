# 课题组 GPU 预约与排队系统

本系统供组员查找 GPU、预约、登记使用、释放和排队，供管理员登记设备、预览维护冲突及协调安排。交付版本为 V2.3。课堂可以先播放 [38 秒测试与界面演示](demo/测试与UI演示.mp4)，完整功能见 [10 分钟系统录屏](demo/10分钟系统演示.mp4)。

## 在 Windows 上启动

1. 完整解压同组的 `源码与测试.zip`，打开 `GPU课程工程`。安装 Python 3.14、Node.js 24（含 npm）、PostgreSQL 17，首次配置需联网安装项目锁定依赖与 Chromium。若路径较长，可解压到 `D:\GPU-Course` 后再进入工程。
2. 双击根目录 `02-start-demo.cmd`。启动器建立本机隔离数据库，准备 3 个演示账号、2 台服务器、6 张 GPU 和 3 条预约。窗口显示 READY 后访问 `http://127.0.0.1:5173/`。
3. 从本机首次启动生成的 `.local/demo-accounts.json` 获取演示账号与随机密码。以组员身份查 GPU、改期、释放或加入等待，以管理员身份进入设备台账和维护预览。关闭演示时在启动窗口按 Ctrl+C。
4. 双击 `01-test.cmd` 快速测试，或 `04-full-test.cmd` 跑完整后端并做浏览器回归。`00-verify-delivery.cmd` 校验文件、SQL、成片与源码哈希。入口、判断标准以及原始报告位置见 [测试 README](tests/README.md)。

## 小组分工

四个署名来自小组原仓库的 11 条提交，表内只列能追溯到文件的分工。源码交付线的 Codex 提交单列。真实姓名、学号、线下协作及额外分工由各成员确认。

| 原仓库提交署名 | 有提交记录的工作 | 原始提交 |
|---|---|---|
| Jianhua LIN | 产品简报的整理与提交 | [93a13ea](https://github.com/zz1953zzz-dotcom/gpu-booking-queue/commit/93a13eab96f447804cc1ff8cd11e7ce5e0d11027) |
| xzx-29 | PRD 定稿与冲刺状态跟踪 | [62d1a0c](https://github.com/zz1953zzz-dotcom/gpu-booking-queue/commit/62d1a0cf30acc16c84efc467752f03f2c36d5c9b)、[64e45e8](https://github.com/zz1953zzz-dotcom/gpu-booking-queue/commit/64e45e8d22872651ec4fa4118b8e0ba144dfe730) |
| hongmiao dong | 架构方案、史诗和故事拆分 | [8be6445](https://github.com/zz1953zzz-dotcom/gpu-booking-queue/commit/8be644542d5779205cd6ea5d80c05e23a22f0518)、[addeb8c](https://github.com/zz1953zzz-dotcom/gpu-booking-queue/commit/addeb8c6d03e85655a19faa3ae2c923b8fe04cc7) |
| chenyuren456 | 提交项目工程约定 | [b5fff53](https://github.com/zz1953zzz-dotcom/gpu-booking-queue/commit/b5fff53435b482c58eadba615fcee16f6df48790) |

## AI 使用声明

项目使用 Codex 和 BMAD Method 6.12.1 做需求讨论、架构选择、故事拆分、实现、审查、测试及交付整理。已按消息运行上下文核实，需求方案讨论使用 `gpt-6-astra`，架构讨论、1.1–4.5 故事及 V2.3 改版的相关样本使用 `gpt-6.1-sol`，本次测试演示和交接材料使用 `gpt-6.2-astra`。界面工作使用 frontend-design 与 UI UX Pro Max，后者固定到提交 `8dcc92c1`。业务取舍与故事验收由项目提出者确认。[一页 AI 使用说明](docs/AI使用说明.docx) · [关键会话原文及版本](docs/AI关键会话摘录.md)

课堂说明取舍可用 DEC-004 的例子。项目选择按管理员登记的单卡总显存筛选，第一版排除实时剩余显存。V2.3 另把预约排程、设备分组和按记录办理做成独立界面，并用真实 API 核对了同一预约改期后仍在维护预览中出现。完整视频时长 600 秒，另附的短片显示真实测试输出。

## 课程提交与实测范围

规划规范位于 `_bmad-output/planning-artifacts`，故事卡、冲刺流转及复盘在 `_bmad-output/implementation-artifacts`。两个课程根文件为 `decision-log.md` 和 `retrospective.md`。Vue 前端、Django/DRF 后端和 PostgreSQL SQL 分别在 `frontend`、`backend` 与 `database`。完整工程内的 `process/gpu-system-v2.bundle` 可恢复本次提交和独立的原小组规划分支，恢复命令见 [小组贡献记录](docs/小组贡献记录.md)。

56 项后端快速用例与 95 个浏览器检查点已有同次通过记录，完整 546 项后端沿用 11 月 27 日同业务代码实测。NFR-004 已有物理配置往返记录，独立同学 60 分钟接手、两项真实用户测量和目标评审机结果另补。实验 A 的同条件对照与实验 B 的教师原始下发及当日分析仍需课程证据。[按原表勾选的十项清单](docs/课程十项核对.md)
