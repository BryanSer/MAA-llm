# 少前 2：两套日常

| 配置 | 适用账号 | 核心流程 |
| --- | --- | --- |
| `non-autonomous` | 未解锁自主循环 | 现有 MuMu 日常，逐项完成 |
| `autonomous` | 已解锁且实机有自主循环入口 | 用游戏内「自主循环」执行已核准的项目，不重复走旧流程 |

在个人配置目录放置 `gf2-daily-profile.json`，值为
`{"profile":"autonomous"}`。未配置时使用原有流程；计划支持显式覆盖。
使用项目固定的 MaaGF2Exilium 国服源码、MaaFramework OCR 与专用 MuMu ADB。

官方说明：[45 级解锁及覆盖范围](https://www.taptap.cn/moment/737022077864772690)、
[饮品/菜品提醒](https://www.taptap.cn/moment/828341216771836915?group_id=232066)。
上游有「循环助手」与活动层的「逸趣导算」管线；前者的通用「确认」和最多三次
点击「开始循环」不直接复用，后者也不把未找到领取按钮当作已领。

先处理调度库存、原队复派、免费茶餐，再看自主循环；确认循环选项、选关与资源
规则，不改原有付费限制、不自动补体。邮件、免费商店、调度周档、逸趣事件、
活动物资等不由循环结束状态替代。末尾对当前订单分别检查活跃档和可领的任务，
按原 MuMu 回执门槛收尾。

## 入口与验收

```text
python scripts/workflow.py plan --game gf2 --gf2-profile autonomous
python scripts/workflow.py step --game gf2 --step autonomous-cycle --mode execute --reviewed-settings
python scripts/workflow.py step --game gf2 --step dorm-recreation-rewards --mode execute
```

用源码内置 Python 运行 `scripts/gf2_cycle.py inspect --phase cycle|dorm`，可读取当前
MuMu 或传入运行目录中的截图（`--frame`）。前置打开入口也可用 `navigate --phase
enter-commission|enter-cycle|enter-activity-floor|open-recreation|enter-recreation-events --execute`，
每个命令单一步骤，执行后确认新画面。宿舍无论选哪个日常模式都要检查。

首次开跑前核对完整循环队列、关卡及补体规则，确保仅用允许的资源；单张当前页
不代表其余选项安全。不在后台改个人游戏设置。若已看到「循环结束」或当日任务已
结算，只读取已有结果。只有此前核对过当前设置，才加 `--reviewed-settings`。
脚本最多发一次开始点击；此前截图、其后新鲜结算和当日保留账本分开记录。无法确认
提交结果时只核对原会话，无通用确认、不重复启动、不回退旧体力脚本。
盯住「循环进行中」和战斗主画面的实际变化；过程中不点击、不因短暂动画判失败。
连续两帧明确识别「循环结束」及「确认」才进入逐项验收，未完成、资源不足或
未显示的项目单列。约 2 分钟没有进展信号或 20 分钟仍无结算时，保留末帧与前序
画面，并报告结算未确认；不把观察截止当作战斗失败。

「逸趣事件」只点本页可见且唯一的一键领取，检测奖励弹窗；看不到按钮时记录当前
进度、核对已领档和距离下一档的场景，不把缺按钮当作完成。达到每日逸趣上限且下档
未解锁时，等次日。循环结果和宿舍奖励均不能替代最后的日常订单验收。
