# 短线复盘本机运维

由登录桌面的 Windows 用户在交易日运行 `radar/tools/collect_short_term.py --evening`。任务于北京时间 18:15 启动，提前收集行情与已披露风险。19:25 起补缺，20:10 截止，先恢复缺失的榜单，再补已在展示范围内的同日东财板块行情和主力净流向空项。每类榜单最多补查两个既有板块代码的分时。补齐 10:30、13:30、15:00 时点须核对同日收盘及已取得的重叠时点。发现不同周期已有记录时保留原序列。20:15 启动舆情读取。舆情完成后若仍有上述缺项，20:20 起再次补查，20:27 前完成的结果才进入当晚快照。补采回执记录两轮各自的返回时刻是否在截止前、榜单数量及明细和分时覆盖变化。20:28 核对当日公告，20:30 起写入当晚快照。结果保留最近 10 个有效交易日和未来 45 天的催化事件。发布由维护者评审和既有生产工作流接手。

首轮没有取得有效股票且仍能在 19:40 前开始时，等待一分钟后最多重试一次。第二轮重新取股票及市场指标，保留首轮同日已核实的指数点和板块名单、分时，缺失的指数时点和榜单继续补取。沿用首轮已校验的 V3 上下文，使核心池和最终页面使用同一份名单。`hardRetryCoverage.reused` 记录复用的指数点、板块行和分时数。

板块补采发起一轮读取前预留 19 秒，并在每次实际请求发出前按单次 8 秒重新检查。东财在取得共享通道且结束至少 1.5 秒的限流等待后复查，巨潮在重试等待结束后也复查。已开始的连接仍可结束。公告结果须在 20:30 前返回并完成两类分页核对，方可记录 `announcementObservedAt`。及时返回的部分结果可补充已核实公告，保留之前查到的风险和覆盖提示。

申万一级行业来源降级时，板块资金字段可使用大波浪数据发布的同日整板主力净额，并在字段旁标明来源。采集器核对行业代码、名称、交易日、涨跌幅以及页面两处明确的方向与金额。板块成交额仍需明确的总额或完整成分与同日报价，缺少证据时留空。

## 配置本机

在准备长期运行的源码 checkout 根目录执行以下命令。使用同一个 Windows 用户完成配置、登录和任务注册。建议选用 Python 3.12，Windows 上安装 `tzdata` 以供 `zoneinfo` 读取交易所时区。

```powershell
python --version
python -m pip install mootdx tzdata
python -c "from mootdx.quotes import Quotes; from zoneinfo import ZoneInfo; print(ZoneInfo('Asia/Shanghai'))"
python radar/tools/collect_short_term.py --help
```

| 项目 | 准备内容 |
| --- | --- |
| 行情与公告 | `mootdx` 使用本机通达信标准行情网关。运行账户还需能读取腾讯财经、东方财富、同花顺和巨潮公网端点。东财请求在同一进程内串行，前一次请求结束后至少等待 1.5 秒。 |
| V3 核心池 | 默认读取仓库 `production` 上的 `release.json` 和 `public/index.html`，按清单中的 DATA 哈希配对。可用 `--radar-data` 指向已经发布的 V3 DATA JSON 或单文件 HTML。文件须有 `meta.today`、行业、卡点和公司，日期不晚于目标日。上下文缺失时核心池和行业映射降级。 |
| Ego 命令与登录 | 可在登记时用 `-EgoBrowserPath 'D:\path\to\ego-browser.exe'` 固定本机可执行文件，或由任务运行账户提供 `ego-browser` 的 PATH 或 `SHORT_TERM_EGO_BROWSER`。先在 Ego 默认用户资料中登录需要的站点。使用与任务相同的用户，在普通终端运行 `Get-Command ego-browser` 检查命令位置。 |
| Ego 账号范围 | 默认配置为 `radar/data/kol_whitelist.toml`。在工作区外复制一份，用用户环境变量 `SHORT_TERM_KOL_WHITELIST_FILE` 指向它。按 `[platforms.dy]`、`[platforms.xhs]` 的 `kol` 数组填入抖音、小红书官方域名下的作者主页 HTTPS 地址；`tags` 默认含 `A股复盘`。`em/xq/ths` 的 `seeds` 为各社区的只读入口。白名单为空时，短视频或笔记仍可取标签热榜，覆盖记录反映实际来源。 |
| 金十日历 | 可设置 `SHORT_TERM_JIN10_CALENDAR_FILE`，指向本机授权导出的 `list_calendar` JSON（`status=200`、`data` 数组，行内有 `title/pub_time/star`）。或提供用户环境变量 `JIN10_MCP_TOKEN` 并在同一 Python 环境安装 `mcp`、`httpx`。文件优先。缺少配置时保留其他可用日历，并记金十缺项。 |
| 可选人工台账 | 用户环境中的 `NOTION_TOKEN` 使用只读连接；`SHORT_TERM_LEDGER_DATA_SOURCE_ID` 与 `SHORT_TERM_CATALYST_DATA_SOURCE_ID` 分别指向已共享给该连接的短线台账、催化日历 **data source ID**。两表可独立配置。未设置的表跳过，读取超时或无权访问时沿用本机记录。 |
| 巨潮未来风险窗口 | 本机可装 `pypdf` 读取公开公告原件中的明确未来日期。依赖不可用时继续取有证据的当日公告，并在回执标明原件核查缺项。 |

本机采集使用的账号授权、Cookie 和 Token 留在该账户对应的浏览器或私密配置内。任务参数、任务 XML 和 Git 快照中只放程序路径、可公开的行情和匿名汇总。更改用户环境变量后，在同一用户的新登录会话中确认任务能读取新配置。

导出金十周历时保留全部输入行的标题、原始公布时间和星级，定稿阶段再筛中美 3–5 星事件。只有日期的条目可用于核对周历范围，公布小时或分钟待核时不生成带公布时间的催化事件。本机回执的 `jin10Coverage` 记录源实际首末日期与可纳入条目数，`catalystSourceRows` 统计定稿中的来源条数。周历日期跨度只反映观察到的记录。

### 台账列

按 `radar/data/short_term_schema.json` 中的列名和类型建表。《短线复盘台账》以 `交易日期` 为标题，必填 `定调结论`、`散户情绪分`（0–100）、`短线周期阶段`，可填 `明日锚点_1` 至 `明日锚点_3` 与 `停用`。五个周期名称与契约保持一致。《催化事件日历》按 `事件ID` 覆盖，事件起始日须在快照日及后续 45 天内。手填事件使用已有 ID 时，覆盖该 ID 的公开事件。

人工校正昨日锚点时，可在**今日**台账上增设三组可选列，`对账状态_1` 至 `对账状态_3` 的类型为 select，可选 `pass / partial / fail`；`对账实盘_1` 至 `对账实盘_3` 的类型为 rich_text，每项最多 180 字。按 ANCHOR 原编号成对填写。昨日题目变更后，旧题目的自动结论失效。没有昨日题目、可追溯的原始观察项或实际观测时，该槽位保留缺项。

## 先用离线样本检查

样本输入走真实采集整形、脱敏、10 日合并、建页与扫描路径。临时输出与运行中的真实历史分开，`--dry-run` 将清洗后的 JSON 写入标准输出。使用下列命令时，当前目录为仓库根目录。

```powershell
$reviewDir = Join-Path ([IO.Path]::GetTempPath()) ('radar-short-review-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $reviewDir | Out-Null
python -B -m unittest discover -s radar/tests
python -B radar/tools/collect_short_term.py --offline-fixture --dry-run --skip-ego | Out-Null
python -B radar/tools/collect_short_term.py --offline-fixture --output "$reviewDir/history.json"
python -B radar/tools/build_short_term_preview.py --history "$reviewDir/history.json" --out "$reviewDir/pages"
python -B radar/scripts/output_scan.py "$reviewDir/pages/short/index.html"
python -B radar/scripts/output_scan.py "$reviewDir/pages/legacy/index.html"
```

`--offline-fixture` 可选填原始采集 JSON 路径，默认使用 `radar/tests/fixtures/short_term_v4/raw_session.json`。`sample_short_term_history.json` 是已归一化的 UI 契约样本，作为 `build_short_term_preview.py --history` 输入。三档 Playwright 验收可运行 `python -B radar/tools/short_term_visual_acceptance.py --out "$reviewDir/screenshots"`，使用本机 Playwright 和 Chromium 环境。

## 20:30 计划任务

先确认电脑在该时段能运行、用户已登录、Ego 可连接。脚本把当前 checkout、当前解释器的绝对路径和当前用户 SID 写入任务定义。脚本在 XML 中指定 `18:15:00+08:00` 的采集准备时点，使用交互登录令牌与普通用户权限。任务每天触发，采集器按 XSHG 日历跳过休市日。

```powershell
$installer = '.\radar\tools\register_short_term_task.ps1'
& $installer -WhatIf
[xml]$taskDefinition = & $installer -EmitXml
$taskDefinition.Task.Triggers.CalendarTrigger.StartBoundary
```

确认路径与账户后，由维护者运行 `& $installer` 注册 `ResearchRadar-ShortTerm-2030`。如 Python 不在用户 PATH 首位，可加 `-PythonPath 'D:\path\to\python.exe'`。如需绑定 V3 文件，可加 `-RadarData 'D:\path\to\DATA.json'`。只需要硬数据的任务可加 `-SkipEgo`。安装器以 `-Replace` 显式更新同名定义。用下面两条命令查看任务状态。

```powershell
Get-ScheduledTask -TaskName 'ResearchRadar-ShortTerm-2030'
Get-ScheduledTaskInfo -TaskName 'ResearchRadar-ShortTerm-2030'
```

正式任务摘要位于 `%LOCALAPPDATA%\ResearchRadar\short-term\YYYY-MM.log`，逐次回执在同目录的 `runs/日期/` 内。计划任务返回前会记录隐藏采集进程的 PID 和启动结果。采集完成以回执的 `outcome` 和 `exitCode` 为准。核对准备、舆情、公告、落盘和验收页的实际时间，结合三市、核心池、板块、风险、催化和五站的覆盖字段判断是否达标。`onTime` 标识落盘发生在 20:30 这一分钟。公告刷新设有截止保护，最近一次完成观察以 `announcementObservedAt` 为准。任务启动策略为 `StartWhenAvailable`，恢复后按当日日期判断，实测迟到会留在回执中。

`egoTrackDiagnostics` 用固定状态、阶段和匿名计数记录每条舆情路径。窗口诊断分别记录缺少可解析时间、早于交易日、当日早于采样窗、晚于截止或观察时间、时间区间跨过边界。每项取该路径单次页面观察的最大值，同一评论可能在重复观察中出现，不能把这些最大值相加当成评论总数。诊断字段只写本机回执。

在已核验、固定到具体提交的 checkout 内先部署本机影子任务。将 `-ShadowDirectory` 指向源码库之外的目录，`-Through` 指定最后一个试跑日期；历史文件、逐次回执和经过原扫描的验收页都写在该目录。影子任务单独名为 `ResearchRadar-ShortTerm-Shadow`。将试采白名单放入 `kol.toml`，将本机授权导出的周历放入 `jin10-week.json`，跨周需用当周的源输入。影子验收先覆盖五个交易日，最后三个须按相同方式连续达到所选覆盖门槛。

```powershell
& $installer -WhatIf -ShadowDirectory 'D:\path\to\shadow' -Through 2026-12-02
& $installer -ShadowDirectory 'D:\path\to\shadow' -Through 2026-12-02
Get-ScheduledTask -TaskName 'ResearchRadar-ShortTerm-Shadow'
```

`IgnoreNew` 在启动器运行期间跳过第二次计划触发。采集进程在临时准备和写快照前取得当前目标文件对应的 OS 文件锁，跨进程重入会报告 `collector_already_running`。锁文件可常驻，锁随持有进程结束释放。写入通过同目录临时文件、回读校验和原子替换完成。

影子任务检测到 `auction-evidence` 子目录后，会查找北京时间 09:25 的腾讯双指数取证，以及上一交易日收盘的腾讯和新浪对账。文件名为 `auction-tencent-0925-YYYY-MM-DD.json` 与 `index-prev-close-precision-YYYY-MM-DD.json`，后者使用上一交易日日期。晚间只读复验请求和指数时间、成交量额、开盘价、两源昨收。通过的指数仅补入缺失的同日 09:25 时点。若与已有核验点的显示精度冲突，保留原点并记录冲突。晚间本机回执的 `indexAuctionEvidence` 保存两份输入的 SHA-256、核得涨跌幅和补入代码。页面只显示核实后的涨跌幅。

## 当晚运行与覆盖判读

```powershell
python -B radar/tools/collect_short_term.py
python -B radar/tools/collect_short_term.py --skip-ego --dry-run
```

第一条会写真实快照。第二条检查当晚硬数据，输出清洗后的候选结果。定时任务使用 `--evening`，临时复核可在 20:30 后按上述命令运行。同日重跑可以补缺。若已展示的市场时点被删改，或已有板块及其行情字段被替换，保留原快照并在回执列出变动项。需要审核供应商的数据更正时，先用独立 `--output` 生成候选。历史补跑显式指定 `--date YYYY-MM-DD` 和单独的 `--output` 路径，并在需要时传该日之前发布的 `--radar-data`。当前行情端点可能无法证明历史收盘，目标日早于已有历史头也会被拒绝。只有真实日期证据才用于回放。

- **排名与市场宽度。** 全市场榜要求三所覆盖完整，成交额达到 10 亿元、可证明上市已满 30 个自然日，并剔除 ST、退市和新股标识。腾讯批次缺报价时，新浪只回补缺少的证券并核对同日收盘。目录缺失时使用可完整核验的备用目录。相同证券的冲突记录移出候选。缺上市日期证据或覆盖不全时，保留有当日行情的 A 股核心池。东财板块接口暂不可用时，在能核对交易日和覆盖的情况下保留备用板块收盘数据，并在榜单标明来源。不同分类体系和缺少来源的成交额、资金流、分时继续留缺。
- **成交家数与板池。** 涨、平、跌按沪深北目录中当日有成交的证券统计。目录外核心池报价、停牌和零成交均不计入分母。本机回执记录 `tradedMarketRows` 和 `limitPoolCoverage`。炸板率使用当日封板池与炸板池，两池证券不重叠且总数大于零时计算。遇到两池重叠，保留可核对的封板数并将比率留空。
- **周期与矩阵。** 晋级率逐只比对昨日连板股的今日高度。周期依晋级率、最高板数与炸板率映射五阶段。矩阵用 V3 已有 20 分制行业评分，16 分为高分线，2% 为显著涨跌幅；无符合项的象限留空。
- **时间轴与公告。** 09:25、10:30、13:30 的模板只显示实际取得的同日时点。分时失败时保留 15:00 收盘、17:30 龙虎榜与 20:15 舆情栏目，并标明缺项。龙虎榜按单日原因归集席位。大额解禁筛选未来 5 个自然日内参考解禁市值至少 1 亿元的记录，同时检查巨潮减持与异常波动公告。
- 行业和概念榜的领涨首项在 `boardTimeline` 本机回执中保留原板块代码、交易日、时点、口径和采样间隔。首采优先使用东财 5 分钟 K 线的完整 10:30、13:30、15:00 三点。应与同一板块的当日不复权收盘、上一交易日不复权收盘和榜单涨跌幅对账，也须核对与 1 分钟数据的重合值。已确认的 09:25 竞价单独保留。复核日期页时对照完整的名称和涨跌幅，1 分钟与单点观测单独记录。
- **催化与对账。** 3–5 星事件限未来 45 天。产业事件距开始日不超过 3 天且映射板块近五个交易日累计上涨至少 5% 时标注“临近防兑现”。首个交易日、缺上个交易日或不可量化锚点保留缺项。
- 催化倒计时按快照交易日和事件开始日重算，超出 45 个自然日的事件逐条过滤。明确来自已配置 Notion 催化表的事件带来源标记。同届同日的 EP 上海国际电力展中英别名复用先纳入条目的 ID。
- 本机回执分别保存三家日历可核实的输入日期和条数、窗口内原始日期行数、筛选后候选数及最终展示条数。东财另记录实际查询范围和分页状态。栏目页使用最终去重与人工覆盖后的数据，来源可用范围以该批输入的实际日期为准。
- **Ego。** 股吧、雪球、同花顺从社区入口取当日收盘后讨论，抖音、小红书按固定作者和热榜两条路径取评论。三个社区的评论窗口是当日 15:00–20:15，抖音和小红书是当日 18:00–20:15，时间均取北京时间。入口导航超时可在该采样路径剩余时间内重试一次，某条路径超时后继续读取其余可访问入口。登录或验证码由 Ego 交给用户处理，已采样本会保留。处理完成后关闭本次「短线复盘只读采集 YYYY-MM-DD」空间，再重跑；采集器会尊重仍打开的同名空间。需要先取得硬数据时用 `--skip-ego`，缺少样本时散户分值显示“—”。先按平台计算“偏多比例 + 一半中性比例”，再按有样本的平台等权得到 0–100 分。圈层温差取两组平台平均偏多比例之差。声量变化仅在上一交易日采样方法、来源范围相同且两次均未截断时显示。
- 雪球上证指数入口优先核对当日讨论。还可在该股票页通过可见搜索框查「复盘」，确认进入搜索状态后优先访问最多三个新的可见讨论详情，其余名额沿用原列表。当搜索不可用或候选全为重复，沿用原列表。指数列表和搜索摘录仅用于发现帖子，评论以详情页中自身时间准入。本机诊断的 `searchCandidates` 记录搜索新增候选数。该来源更新了采样方法标识。
- 抖音、小红书须另有当日作品发布时间。仅显示修改时间、发布时间跨日矛盾或晚于观察时刻时跳过。声量环比要求采样方法相同。
- 同花顺默认从上证指数移动社区 `https://t.10jqka.com.cn/m/guba/1A0001/` 进入，并通过可见帖子标题打开官方详情。首页的无时间评论预览只用于挑选候选。样本须来自详情内各自可见、可核对的评论时间。已有本机白名单覆盖文件也应使用该入口。该来源的采样方法标识已更新。
- 小红书固定作者页可跟随当前作者主页下的可见笔记链接。作品发布时间和评论时间仍分别核验，热榜仍核对独立的作者范围。采样入口变更后按新方法标识记录声量。
- 抖音作品详情只使用当前在屏幕中播放的作品核验标题、发布时间和作者。有且只有一个可见评论按钮时才打开评论区，仍以独立评论时间准入。采样方法标识已更新。

| 退出码 | 现场判断与处理 |
| --- | --- |
| `0` | 已得到可用当日结果，或目标日休市。查看日期、源覆盖、台账和舆情样本数。 |
| `1` | 采集前提或写入检查失败。检查运行时点、路径、行情来源和锁状态。若报 `existing_history_corrupt_or_newer`，先保留现有文件及其副本，找到最后一份能通过扫描的历史，再在独立路径重跑和比对。 |
| `2` | 当日硬数据缺失或结果沿用。查看保留的交易日、`meta.isStale` 和上次真实生成时间，待源恢复后重跑。首次运行无任何可用收盘记录会以 `1` 结束。 |
| `3` | 本次同日候选删改了已确认的观测。现有快照保留，逐次回执列出受影响的证据项。 |

## 快照如何进入生产

1. 维护者检查真实快照中的 `generatedAt`、最近交易日、来源、部分覆盖、匿名化样本和日历。禁止把 `reviewOnly` 样本用作生产历史。在新的评审分支中只纳入通过检查的真实 `radar/data/short_term_history.json`，向 `fix/radar-truthfulness-2026-10-18` 提交 PR。定时任务不操作 Git 或远端。
2. 评审并由维护者合并后，源码分支 `radar/**` 的变更符合 `radar-production.yml` 的 push 路径。该工作流另有原有的定时触发和人工调度。当次源码 SHA、分支、首次 attempt、运行准入及既有 V3 门禁共同决定发布结果。
3. 在 **Radar refresh and publish** 检查 `preflight → collect → prepare → publish → result`。`prepare` 对同一 run 的绑定与数据门禁执行检查，并在候选发布目录运行 `node verify-release.cjs --check-only`；`publish` 才会更新静态产物分支 `production`。维护者最后比对 `release-result.json`、Vercel 状态和正式站的 `/version.json`。若需要人工恢复，沿用 V3 运维手册的新 dispatch 流程。

现有触发条件和失败恢复依据仓库的[生产工作流](../.github/workflows/radar-production.yml)和[V3 生产运维说明](PRODUCTION.md)。
