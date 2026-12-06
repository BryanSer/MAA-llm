---
name: maa-daily-automation
description: 管理 MAA-llm 的三游戏日常编排、共享运行目录、证据检查和阶段交接。用于查询状态、部署配置或监督串行日常，不授予执行权限。
---

# Daily Automation 统一入口

先读 [运行框架](../../../docs/DAILY-AUTOMATION.md)。默认使用 python scripts/daily.py plan 或 status，只读，不启动游戏。迁移时所有执行、验证和收尾入口指向现有 MAA_RUNTIME_ROOT 与同一配置，不能为排查创建另一个可写实例。STOP、未知提交或运行范围不明时不盲重试。

- 按明日方舟、少前 2、终末地串行，分别读相邻的技能；方舟/少前 2 用已审核的各自专用 MuMu，终末地走源码 CloudWeb，按当前阶段授权和真实云端画面验收。
- 少前 2 执行回执逐项提交，不读旧 PC 的布尔回调作为完成。最终用 python scripts/daily.py verify-gf2，只有退出码 0 和 verified_complete=true 才报完整。活跃、四档奖励、未决、待完成、确证不适用以及进程是否真正退出分别报告。
- 跨触发器防重：核对已有当日/当周状态和同一个 guard 后再做受授权的下一步；收尾必须核对确切游戏、实例身份和已退出，不默认关掉其他程序。
- 公开提交前执行回归测试和文件检查，只提交代码、可分享策略和技能，不发布本地配置、截图、游戏流水或账号标记。

方舟和少前 2 先读[原生 MAA 路线](../../../docs/MAA-NATIVE-DAILY.md)：优先固定版本原生识别和任务，脚本核对回执和验收证据。无法判断或写入待定时停止该项，LLM 只处理例外与汇报。

## 05:00 四款游戏定时批次

按 [定时批次](../../../docs/SCHEDULED-DAILY.md) 从
`python scripts/scheduled_daily.py preflight` 开始，先逐一关闭并验证四款游戏；随后按
`next` 的顺序运行：明日方舟 MuMu #0、少前 2 MuMu #1（自主循环）、
终末地 CloudWeb、蓝色星原 CloudShell。只关闭可核实的闲置目标，有待定提交、活跃
任务或 STOP 不操作。每款任务结束前核对体力和每日活跃奖励，退出后用
`record` 生成该游戏报告，发送成功后用 `reported` 确认，才进入下一款。
无法核实的值保留为未知；最多三次安全尝试，禁止盲目重放。
