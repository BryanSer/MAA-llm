# 云蓝原的奇波探索

寻找异色、闪光和星彩个体时，参见[特殊奇波飞行扫图设计与离线回放](AZUR-FLIGHT-SCAN.md)。下文的 `sweep` 访问地图解谜机关。

在 Windows 运行 `scripts/azur_kibo.py`。MaaFramework 的 Win32 控制器读取原尺寸云窗口、平移游戏地图。AZP 的 CloudShell 负责启动和游戏内输入。地图定位使用 AzurAssistant 的三套 SIFT 特征与传送节点，登录弹层使用 ok-ap 的领取回执模板。[AzurAssistant](https://github.com/1848639272/AzurAssistant/tree/24b5cc959ae145394c570b129cc7c80718c805af/AzurAssistant/assets/navigation) · [ok-ap](https://github.com/longer-sausage/ok-ap/tree/bc316aa3710de67d1e42ead0236663b03903a45b/ok_templates)

首选路线来自愚蠢的狐nick公开的公测收集录像。将章节首图的白色奇波标记配准到对应游戏地图，得到候选坐标。部分章节在一张画面中拼接了不同缩放的地图，需要分别配准。补充点位来自社区互动地图，两个来源在多处机关的位置和数量上有差异。角色到点后还要寻找实际高度、朝向和屏幕上的解谜提示。[公测收集录像](https://www.bilibili.com/video/BV1PsymzqEe1/) · [互动地图](https://ap-map.csxylic.com/) · [仓库中的路线坐标](../policies/azur-kibo-routes.json)

## 部署

1. 使用 Windows Python 3.12 和可访问用户窗口的桌面会话。蓝原解释器需要能导入 `maa`、`PIL`、`cv2`、`numpy`、`scipy`、`win32gui` 和 `rapidocr_onnxruntime`。本集成使用 MaaFw v5.16.1 的 Python 绑定及其配套原生库。可以在蓝原进程内引用已有安装。
2. 将 `AZP_ROOT` 指向带有 `azp/cloud_session.py`、`azp/kibo_wheel.py` 和地区计数识别的 AZP fork。设置 `AZP_CLOUD_EXE` 和 `AZP_CLOUD_USER_DATA` 指向已有 CloudShell 和该账号原用的 WebView2 用户数据目录。启动使用官方云蓝原地址。设置 `MAA_RUNTIME_ROOT` 指向既有运行目录，让本次及后续调用都使用同一份 STOP 和账本。
3. 执行下列命令部署公开资源。默认检查已安装文件，`--download` 补齐缺失文件。上游特征和模板固定版本并校验 SHA-256。社区标点缓存放在 Git 忽略的 `tools/azur-map`。

```powershell
python scripts/prepare_azur_assets.py --download
python scripts/prepare_azur_assets.py
python scripts/azur_kibo.py catalog
```

## 操作

### 支线使用的本地识别能力

支线执行器通过游戏任务日志核对当前目标。剧情界面复用 AzurAssistant 清单里的模板、搜索范围和匹配阈值，以及 ok-ap 的跳过图标。交互提示和地图寻路使用 azp-cli 的视觉识别和地形成本图。执行器每次只向已经核对的云窗口发送当前动作，目标变化和整条任务完成分别留回执。[AzurAssistant 剧情识别](https://github.com/1848639272/AzurAssistant/blob/13eab8787901034416d2f90be434021624b832a6/AzurAssistant/Features/Realtime/RealtimeRecognizer.cs) · [ok-ap 剧情触发器](https://github.com/longer-sausage/ok-ap/blob/10da24a4fef70eb3fb0861b6f414064fdec557db/src/tasks/trigger/skip_dialog_task.py) · [azp-cli 交互识别](https://github.com/JWhiteCat/azp-cli/blob/723a100e7c16f450aa9ff0b601c3fe260b56613d/azp/screen_semantics.py)

任务要求等到指定时段时，可从游戏菜单顶部的时钟向未来拖动滑块。应在游戏确认调时后重新读取任务日志。有专属成就的支线，可以用实际出现的成就名称、该成就的解锁条件和任务列表变化交叉核验。[官方游戏时钟指南](https://azurpromilia.nexon.com/info/guide/3586546)

| 命令 | 结果 |
| --- | --- |
| `python scripts/azur_kibo.py start --execute` | 复用或启动 CloudShell，通过开始游戏、开始旅程和已识别的弹层，到大世界或已打开的地图。登录礼赠可能随关闭操作自动发放 |
| `python scripts/azur_kibo.py status` | 从当前窗口读取 HUD 和可识别的地区面板 |
| `python scripts/azur_kibo.py audit --execute` | 在当前地图轮读探索面板，直到返回首个地区 |
| `python scripts/azur_kibo.py locate --map 100000 --execute` | 在当前冒险地图定位玩家并列出附近候选点 |
| `python scripts/azur_kibo.py travel --map MAP --id ID --execute` | 选择距候选点最近的已收录节点，核对图标、名称、传送按钮和实际落点 |
| `python scripts/azur_kibo.py visit --map MAP --id ID --execute` | 接近单个候选点，检查游戏内奇波解谜提示 |
| `python scripts/azur_kibo.py solve --map MAP --id ID --execute` | 从游戏提示或探索感知徽标读取属性，核对轮盘后施法。已核实机关属性时可显式传入 `--element grass` 等属性 |
| `python scripts/azur_kibo.py recheck --map MAP --id ID --execute` | 在原区域复读中断点位的计数并保留截图。实证计数未动后，可以用新确认的属性再试一次 |
| `python scripts/azur_kibo.py investigate --map MAP --id ID --execute` | 复核已施法且计数未变的点位。只有原区域计数一致、现场解谜提示已消失并连续读到唯一的“调查”时，才提交一次调查并重新验收 |
| `python scripts/azur_kibo.py sweep --execute` | 启动云客户端并依次访问三张地图。可用 `--map MAP` 指定单图。点位结果写入巡查账本 |
| `python scripts/azur_kibo.py sweep --retry-missed --execute` | 重新巡查此前未找到提示、受地形阻挡或缺少属性证据的点位。未决施法仍读原账本 |
| `python scripts/daily.py status --game azur` | 离线读取已验证点位、待核实的施法和已保存的区域计数 |

地图 ID 为新芽山谷 `100000`、弗利斯城邦 `101000`、夏露露村 `200000`。例如 `--map 101000 --id q82` 表示城邦路线 Q82。`p23-2` 表示本项目记录的第 23 章第 2 个候选位置；纯数字 ID 对应互动地图中的条目。可以用 `locate` 读取附近条目。角色必须已开放相应地图和传送点。窗口须持续提供可辨识的实时画面。带游戏输入的命令省略 `--execute` 时只预览。

## 核验和恢复

每次施法前写入 `state/azur-kibo`，实机截图保存在 `evidence/azur-kibo`。新芽山谷和弗利斯城邦要求同一区域、分母一致且奇波计数恰好增加一项。夏露露村没有这项面板时，程序在同一位置核验施法前的解谜提示、新出现的奖励回执和连续两张提示已消失的实机帧。村庄汇总显示本地有证据的攻略点数和 `in_game_counter: null`。村内步行路线取自同一录像中连续可定位的小地图片段。

地形阻挡、到达坐标仍无提示、属性不明以及计数未变分别保留结果。查看 `survey.json` 可以知道已巡查的候选点。未发生施法的点位可用 `visit` 或 `solve` 重新核对。手动接管、共享 `STOP` 或蓝原单独的 `state/azur-kibo/STOP` 均可停止后续输入。官方云页面显示 1020 时，可通过正常启动控件重连，复用原账号资料与账本。

启动时会恢复已最小化的专用云窗口。执行期间会复核窗口身份和实际客户区大小。属性识别会环顾四个方向，飞行时若仍看不到徽标，再向下观察一圈。识别失败的局部画面按点位和本次时间保存在 `evidence/azur-kibo/clues/`，便于复查。

首轮巡查到点后若两次小地图均看不到奇波图标、转身也未出现解谜提示，会记为 `no_symbol_at_site` 并继续下一点。`--retry-missed` 和单点 `solve` 可进一步检查高度。这个状态保留为未核实。

部分点位另有[实录施法记录](../policies/azur-kibo-guide-casts.json)。`second` 是对应分集中的秒数，`position` 来自施法前后小地图的地形配准，`element` 来自录像选卡时的高亮和属性徽标。自动操作始终按当前账号的轮盘复核。初始位置无提示时，程序可改到实录站位再找一次；存在歧义的选卡记录只提供站位。

夏露露村的地图会在边缘停止滚动。大地图角色箭头不清楚时，程序用大世界 HUD 的小地图在同一图集重新定位。村内会比较攻略录像和 AzurAssistant 村庄路线的路程，只复用后者的坐标。绕行较远时优先尝试 AZP 在当前可见地图规划的路段，遇阻时再沿已记录的街巷拐点接近机关。[AzurAssistant 村庄示例路线](https://github.com/1848639272/AzurAssistant/blob/24b5cc959ae145394c570b129cc7c80718c805af/AzurAssistant/assets/routes/%E5%A4%8F%E9%9C%B2%E9%9C%B2%E6%9D%91%E6%B5%8B%E8%AF%95.json)

大地图上的长距离接近也会使用 AZP 的地形寻路。飞行时先转向，再用短促的前进输入接近。连续定位显示角色贴在同一处山壁时，程序把受阻方向保存在本机图集上，重新计算绕行路线。若仍受阻，巡查可改用另一传送点。传送以节点名称、按钮和真实落地位置核验。

若在施法与验收之间中断，同一点位的后续调用返回既有尝试。先核对现场和截图，保留原始回执。新的面板数据可以显示当前地区的完成数；如果期间角色还处理过其他机关，仅凭地区总数无法追溯是哪一处完成。

点位表与游戏的地区分母来源不同。全图验收使用各地区实际面板；遇到需要调查、不同高度、未解锁区域或缺少对应奇波的机关，可能需要继续监督。账号配置、真实图像和执行记录只保存在本机。
