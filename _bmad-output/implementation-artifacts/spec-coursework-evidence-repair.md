---
title: '课程提交版的校验与过程证据修正'
type: 'chore'
created: '2026-12-08'
status: 'done'
route: 'oneshot'
review_loop_iteration: 1
context: []
---

<frozen-after-approval reason="用户已授权修正前四项，并要求真实调用BMAD角色及保留交办过程">

## Intent

完成课程提交版的交付一致性修正。当前 Windows PowerShell 对中文脚本的解码导致校验入口失败；历史 PRD、架构和史诗决定缺少总日志入口；当前说明混有旧状态；已有故事过程材料需要便于核查的入口。

以提交版(2)的副本为修改对象。Amelia 修复编码并验证，Mary 核对和合并历史决定，John 统一当前说明与既有过程入口，Winston 交叉审查。保存实际交办、角色输出、修改理由、验证命令、退出码和交付来源。

本轮有完整范围授权，操作均为可回退的副本文件修改。实验A人员执行及SM-01/02真实参与记录按现有证据记载。实验B按教师已取消的最新通知处理。NFR-004沿用DEC-062运行复现口径，24个业务故事、338条验收和既有原始测试结果沿用原记录。

</frozen-after-approval>

## Implementation Notes

- BMAD 配置和工作流由原安装目录 bmad-course 加载，交付修改位置为本规格所在的新副本。
- 已读取 bmad-party-mode、bmad-agent-analyst、bmad-agent-architect、bmad-agent-dev、bmad-agent-pm、bmad-build 技能及角色默认配置。
- bmad-build 使用 render_skill.py 生成快照。首次目录权限失败，获准重试后成功；采用 oneshot 路径处理本次可回退、无意图缺口的交付维护任务。
- 验收要求依次为 Windows PowerShell 和 PowerShell7 正常读取中文、决定编号连续且来源可追溯、当前状态一致、已有过程链接有效、最终包重新解压后校验通过。
- Mary 已核实原记录与定稿摘要；原001至063保留编号和正文，21条找回历史决定迁入064至084。总84条，43接受、3否决、12实质修改、26实施选择；3否决包含排除备选。
- 构建和封装由主协调执行。文件清单按最终材料生成，源码ZIP沿用原成员集合并更新修改后的成员。

## Review Triage

Winston两轮只读检查和独立审查子任务已完成。发现与处理逐项见 docs/BMAD修订过程/03-交叉审查.md；实际角色回复摘录另存。接受的修正包括历史日期与验证范围、交办摘录措辞、旧状态和路径、业务故事匹配范围、中文字符串补测及历史链接定位。最终封装单独执行，不将中间检查等同于最终压缩包校验。

## Verification

需求追溯检查通过，30 FR、5 NFR、5 ADR、24故事、338 AC、10工程约定、84决定一致；前端恢复检查通过。三份PS1仅增加BOM且在两个PowerShell版本解析及全部字符串比对通过；工作副本的双版本交付校验通过。命令、退出码及日志哈希见 docs/BMAD修订过程/04-验证结果.json。原业务代码和原测试证据保留；真人条件仍按当前状态记录。源码ZIP更新、最终打包及独立解压校验的结果保存为随包最终校验JSON。
