# 可离线恢复的项目历史

本轮2026-12-08的最终封装将当前代码、十项产物和过程证据提交在 `codex/coursework-final-packaging`，并让本地 `main` 指向同一提交。随包 `gpu-system-v2.bundle` 包含该提交、原规划分支、原模拟分支和 `archive/20261202-main` 历史基线。仅在本地操作，未推送GitHub。

```powershell
git clone --config core.longpaths=true --config core.autocrlf=false .\_bmad-output\implementation-artifacts\process\gpu-system-v2.bundle GPU-Git
git -C GPU-Git log --all --oneline --decorate
git -C GPU-Git show HEAD:decision-log.md
```

克隆后可见最新84条决定与两轮修订过程。生成的源码ZIP、离线Git备份本身及最终包装回执由课程ZIP附带；其余材料和校验清单纳入最新提交。备份和回执不互相递归纳入Git或清单，具体排除项见 `tools/MANIFEST.json`。查看当前状态见[当前提交状态](../../../docs/当前提交状态.md)，查看本轮修订见[封装修订过程](../../../docs/最终封装修订/README.md)。早期没有记录的故事状态和人时继续标为缺失，不补造旧提交。

实验B已由教师取消。下方为12月2日及更早历史原文，其中“暂缓”“本次交付”等只表示当时状态。

---

## 本轮可还原的三个分支

公开仓库的 `main` 提供可运行工程。原组员的 11 次规划提交可在 `codex/team-planning-history` 检查，组内变更演练可在 `codex/classroom-b-simulation` 检查。在克隆目录运行 `git log --all --oneline --decorate` 可查看三个分支。下文的 bundle 随课程提交 ZIP 提供。

从随包 gpu-system-v2.bundle 可还原 main（本次交付）、codex/team-planning-history（原规划）和 codex/classroom-b-simulation（组内模拟变更）。模拟分支含分析、取舍、实现及验收的四个顺序提交。本次正式实验 B 暂缓。恢复命令及本轮回执见[课堂角色演练](../../../tests/evidence/student-simulation/README.md)。以下为此前交付的说明。

# 课程提交历史

当前 bundle 包含 main（可运行工程和十项材料）与 codex/team-planning-history（原小组 11 条规划提交）。两条历史分别保留。恢复后运行 git branch -a 和 git log --all --oneline 查看。其余内容为 V2.3 交付时的原记录。

# 过程与历史

最新交付20261130-191758新增真实重新录制与对应文档提交。随包bundle由该提交重新生成并克隆核对；没有改写既有历史或组员贡献。当前成片来源见 [交付更新](../../../docs/latest-delivery-refresh.json)。

2026-11-27 实际建立 Git 仓库，保留V2.0、V2.1、V2.2及本轮V2.3界面重设计，先提交收到的基线，再分次提交系统 UI、隔离测试和 SQL、文档与交付验证。`git-log.txt` 是实际提交记录；`gpu-system-v2.bundle` 可恢复本轮代码历史：

```powershell
git clone --config core.longpaths=true --config core.autocrlf=false .\_bmad-output\implementation-artifacts\process\gpu-system-v2.bundle GPU-System-V2
```

提交身份为 `Codex <codex@local.invalid>`，不冒充任何小组成员。bundle包含源码、测试、SQL、过程文件、README及V2.3演示成片，提交物可一并恢复。生成的前端构建和大体积历史验收材料另外放在完整交付ZIP中，依赖环境和本机运行密码不入库。

禁用本次克隆的自动换行转换是为了与交付 SQL 和脚本的 SHA256 按字节一致，不改变用户的全局 Git 设置。

原 24 故事的文档、复审、JSON、日志、最终截图及 NFR 证据按原路径保留在 `_bmad-output/`，课程参考课件在 `_references/`。这些材料来自用户提供的原交付包，日期和测量结果不改写为本次实测。旧证据自身清单仍描述它原来对应的归档，不能据此推断本轮新文件的哈希。

历史故事完成时间及用户决策沿用原文；本轮新决策另编号、另写日期。缺少原始 Git 提交、真人实验和成员信息的部分仍明确保留。
