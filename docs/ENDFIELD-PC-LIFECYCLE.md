# 终末地 PC 启动与退出（MaaEnd 3.3）

LLM 只调用固定命令，不自行找坐标或结束进程。首次把 `config.example/endfield-lifecycle.json` 复制到 `config.local/` 后填入已审阅的本机安装路径和既有运行目录。界面截图放本机配置目录，不提交。

```powershell
python scripts/endfield_mxu_lifecycle.py status
python scripts/endfield_mxu_lifecycle.py start
python scripts/endfield_mxu_lifecycle.py start --execute
python scripts/endfield_mxu_lifecycle.py exit
python scripts/endfield_mxu_lifecycle.py exit --execute
```

- `status` 只读，区分启动器、MaaEnd、权限提示、任务进程和实际游戏窗口。须配置游戏路径才返回窗口验证通过，仍不代表已登录。
- `start --execute` 优先复用已验证的游戏窗口，否则只操作当前会话中与本机签名核验后固定的 games_exe / games_sha256 一致的 Games.exe。Windows 辅助功能接口必须确认终末地页面及唯一可用的「开始游戏」按钮，才尝试一次。没有可用窗口、桌面锁定、界面未确认或结果不明就停止，不自动冷启动，不走旧 Launcher.exe，不直接启动游戏 EXE。实际确认游戏窗口后才报告成功，不等于已登录。
- `exit --execute` 用于用户明确要求结束当前游戏。串行确认同一游戏 PID、真实执行文件、启动时间、无执行中的任务；从已审阅的日常页、总菜单或标题页进入游戏自己的退出流程。只点击识别到的下一步，加载页/未知界面不会点击；验证同一个游戏进程真正退出才报成功。不会关 MaaEnd、启动器，不使用强制关进程。
- 自动完整日常仍用 `endfield_mxu_basic.py --phase close --execute` 的全量验收前提，可传 `--reference-dir` 改用同一正常退出流程。不要用单次手动退出入口替代完整日常门禁。
- 退出模板由监督者从当前简体国服、1280×720 的实际游戏中逐一审阅留存，文件名为 `daily.png`（100 活跃的行动手册日常页）、`menu.png`（左下红色电源的主菜单）、`return-confirm.png`（是否退出至登录界面）、`title.png`（非加载、非弹窗的已登录标题）、`quit-confirm.png`（是否确认退出游戏）。该流程不支持未知页面、分辨率或锁屏下的 PC 截图。
- 如脚本返回 `unconfirmed`，先用 `status` 和最后画面核实，不重复发送退出确认。脚本不修改 UAC 或系统安全设置。

## 合规减少授权弹窗

优先复用已经正常通过 UAC 的官方启动器或 MaaEnd 当前会话，脚本不重启它们。Windows 的 [任务计划程序 RunLevel](https://learn.microsoft.com/en-us/windows/win32/taskschd/principal-runlevel) 可由管理员一次性授权特定程序以最高权限运行。若采用，只授予当前账号可触发的固定官方、已验证且普通用户不可修改的 EXE，在用户登录时启动；不配置通用 PowerShell、Python、任意参数或可修改脚本，不开启高权限通用服务，不关闭 UAC。启动器、客户端和反作弊是不同进程，能否省去所有弹窗需要逐项实测。本脚本不注册此类任务。

若考虑由管理员预先授权的专用任务，先用官方安装程序确认启动器及所有可能继承管理员权限的游戏和辅助程序都不从普通用户可写的位置加载可执行代码。先验证终末地页能否识别现有游戏目录，再决定是否迁移；未经实测不要承诺锁屏运行。普通用户可写的 EXE、DLL、脚本或 exFAT 安装路径均不适用。脚本不创建管理员计划任务。
