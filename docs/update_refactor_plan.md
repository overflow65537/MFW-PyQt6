# 更新模块重构计划

**状态**　已在本地 `refactor/update` 分阶段实现。基线为 `origin/main` 的 `76802513`，核对日期为 2026-12-31。[验收记录](#验收记录)区分了真实接口、离线故障模拟和安装验证。

**改动**　检查只提供版本、说明和 CDK 状态。更新独立请求发布信息，使用当次取得的地址。两个入口分别选源，共用响应解析、错误分类和版本比较。

**已确定的设计**　检查和下载彻底分离。在线操作先看 `force_github`，再看目标 RID。强制 GitHub 或没有 RID 时直接走 GitHub，跳过整个 Mirror 流程。其余情况下，检查先查 Mirror，下载按是否配置 CDK 选源。Mirror 成功确定目标版本后，本次操作即使切源也必须保持同一版本。

| 章节 | 主要内容 |
| --- | --- |
| [选源规则](#选源规则) | 检查与下载的决策表、缺少配置、回退边界 |
| [版本与全量包](#版本与全量包) | 已知版本锁定、未知版本查询、重置参数和包类型校验 |
| [CDK 状态](#cdk-状态) | 同一次 Mirror 请求获取状态、回退后的展示和多资源隔离 |
| [重构前的行为](#现状核对) | 代码位置、离线复现结果、已有测试盲区 |
| [模块边界](#模块边界) | 数据契约、Qt 适配、缓存与待安装包 |
| [执行流程](#执行流程) | 版本、选包、失败切换、安装和取消 |
| [实施顺序](#实施顺序) | 每阶段改动、验收点和回退范围 |
| [验收矩阵](#验收矩阵) | 请求顺序、文件状态与桌面集成 |
| [验收记录](#验收记录) | 服务端实测、回归命令和待实机验证的范围 |

## 选源规则

本文中的 Mirror 指 MirrorChyan。在线来源只有 Mirror 和 GitHub。Stable、Beta、Alpha 是资源的发布通道。手动、启动、后台检查、重置和拖入是操作入口。三者分别建模。

### 共同优先级

先分流本地操作。拖入更新包和安装已有待安装包直接走本地校验与交接，不读 CDK，不请求网络。对本体、单资源项目和独立资源包的每个在线操作，按下列顺序匹配，命中后停止向下判断。启动、手动、批量和重置共用这套顺序。

| 优先级 | 条件 | 检查 | 下载 | 读取或解密 CDK |
| --- | --- | --- | --- | --- |
| 1 | `force_github` 开启 | 仅 GitHub | 仅 GitHub | 否 |
| 2 | 开关关闭且目标无 RID | 仅 GitHub | 仅 GitHub | 否 |
| 3 | 开关关闭且目标有 RID | 先查 Mirror，有 CDK 就传 | 有 CDK 先用 Mirror，无 CDK 直接走 GitHub | 是 |

- 保留[设置页开关](../app/view/setting_interface/network.py#L69)及配置键 [`Update.force_github`](../app/common/config.py#L196)。开启后，即使有 RID 和有效 CDK，也不查询 Mirror 版本、下载地址或 CDK 状态。GitHub 出错时不反向尝试 Mirror。
- 目标 RID 取自身的 `mirrorchyan_rid`。缺失、空串或纯空白均视为无 RID，不借用其他资源的 RID。批量操作逐包判断。
- GitHub 项目地址优先取 `github`，为空时兼容旧字段 `url`。支持 `owner/repo`、GitHub 仓库地址、发布页和分支页地址。页面中的 tag 或分支名不指定更新版本。只走 GitHub 却缺少可用地址时，直接报告该目标「未配置有效的 GitHub 项目地址」，不发网络请求。Mirror 可用时不提前要求 GitHub 地址。

### 检查版本

只检查版本时，读取版本号和更新说明，返回「已是最新」「有可用更新」或失败原因。不要求存在下载地址，不筛选发布附件，不创建下载目录，不安装。下表给出共同优先级判定后的处理方式。

| 选源结果 | 有可用 GitHub 项目地址 | 第一次请求 | 后续处理 |
| --- | --- | --- | --- |
| 仅 GitHub | 有 | GitHub | 查询最新发布，失败时保留 GitHub 原因 |
| 仅 GitHub | 无 | 无 | 返回 GitHub 地址配置错误 |
| Mirror 优先 | 有 | Mirror | 成功即结束。检查出错才向 GitHub 查询版本 |
| Mirror 优先 | 无 | Mirror | 成功即结束。出错时报告 Mirror 原因和未配置 GitHub |

- 进入 Mirror 流程后，CDK 遵循**有就传、没有也照常检查**。配置能解密且去除空白后非空时一律传入，即使上次提示过期或额度耗尽。缺失或解密失败时不传凭据值。
- 用同一份响应获取版本、更新说明、CDK 状态和可选的 `data.cdk_expired_time`。即使有效 CDK 使响应附带 `data.url`，检查也丢弃直链和原始响应。直链不进入检查结果、页面、缓存、日志或磁盘。
- Mirror 成功返回当前版本时直接结束。返回新版本但没有直链时，检查仍然成功。超时、非成功 HTTP 状态、业务错误码、非 JSON、无效 `data`、缺少有效版本号都进入检查回退。
- 先读取业务码并识别 CDK 状态，再判定版本查询是否成功。错误响应中即使带有版本号或直链，也不据此报告有更新、已是最新或开始下载。

### 执行在线更新

手动更新、启动自动更新和批量更新都能独立执行。每次更新先应用共同优先级，再获取本次的发布信息及下载地址。更新不调用检查入口，不读取展示缓存，也不等待后台检查成功。两类操作仍共用桌面串行队列。

| 共同优先级判定 | CDK | 有可用 GitHub 项目地址 | 下载路径 |
| --- | --- | --- | --- |
| 仅 GitHub | 不读取 | 有 | 直接查询 GitHub 并取包 |
| 仅 GitHub | 不读取 | 无 | 返回 GitHub 地址配置错误 |
| 允许 Mirror | 有 | 有 | 从 Mirror 获取地址并下载。获取地址、下载或包内容校验失败时转 GitHub |
| 允许 Mirror | 有 | 无 | 只尝试 Mirror。失败时说明没有可回退的 GitHub 地址 |
| 允许 Mirror | 无 | 有 | 直接从 GitHub 获取更新，不请求 Mirror |
| 允许 Mirror | 无 | 无 | 提示补充 CDK 或 GitHub 地址。仍允许单独检查 Mirror |

CDK 以能解密且去除空白后非空为准。若解密失败，保留可诊断的配置提示，按无 CDK 处理。服务端判定 CDK 无效、过期、额度耗尽或资源不匹配时，按 Mirror 获取下载地址失败处理。

**连续执行检查和更新时的请求顺序**

| 场景 | 检查操作 | 随后的更新操作 |
| --- | --- | --- |
| 已开启强制 GitHub，目标有 RID | 只查 GitHub | 只从 GitHub 取包，两次均不读取 CDK |
| 目标无 RID | 只查 GitHub | 只从 GitHub 取包，未配置地址时直接报错 |
| 检查后开启强制 GitHub | 原检查访问过 Mirror | 更新按新开关走 GitHub，不使用旧直链 |

以下场景均假设强制 GitHub 关闭，且目标有 RID。

| 场景 | 检查操作 | 随后的更新操作 |
| --- | --- | --- |
| 有 RID 和有效 CDK | Mirror 返回版本和直链 A，丢弃 A | 再请求一次 Mirror，使用本次响应中的直链 B 下载 |
| 有 RID，无 CDK | Mirror 返回版本信息 | 直接查询 GitHub 并取包，更新期间不访问 Mirror |
| 检查后移除 CDK | 原检查带 CDK，已获得版本和直链 | 按新的配置直接使用 GitHub |
| 检查后新增 CDK | 原检查未传 CDK | 携带新 CDK 请求 Mirror 并下载 |
| 有 RID 和 CDK，检查时 Mirror 超时 | 回退 GitHub 查询版本 | 仍先请求 Mirror。若下载中断，清理残包后转 GitHub |

即使检查刚结束，更新也会重新请求发布信息。这一次请求是有意保留的。单次更新内，Mirror 已同时返回版本和地址时直接下载，不为获取同一地址再查一次。无需维护直链缓存、有效期或跨操作失效规则。

## 版本与全量包

### 目标版本

版本锁定的范围是同一次操作。独立的后台检查只提供展示信息。在线更新自己取得目标版本，切换下载源时继续使用该版本。检查和更新之间不传递直链或下载计划。

| 本次操作的进展 | GitHub 行为 |
| --- | --- |
| Mirror 检查成功，已确认版本 | 直接采用 Mirror 结果。只检查时到此结束，不再向 GitHub 比较版本 |
| Mirror 已确认 v2，随后无直链、直链失效、下载中断或包损坏 | 锁定 v2。按对应 tag 查询发布或获取源码包，热更新配置、包和安装元数据都必须对应 v2 |
| GitHub 最新版为 v3，锁定的 v2 不存在或无兼容包 | 明确报告找不到 v2 或缺少适用包，结束本次更新，不安装 v3 |
| 直接走 GitHub，或 Mirror 在确认版本前失败 | 查询 GitHub 最新发布。错误响应中附带的版本号不能用于锁定 tag |

普通检查和更新用 `packaging.version.Version` 比较可排序版本。远端与本地相同或更旧都返回 `CURRENT`，避免通道同步滞后导致降级。任一版本是无法排序的自定义标签时，只判断原文是否相同。重置允许同版本重装，仍遵守版本锁定规则。Mirror 返回 HTML、传输不完整或压缩包损坏时，在写入目标目录前清理残包并按锁定版本回退一次。磁盘错误、用户取消和安装失败不触发切源。

### 向 Mirror 请求全量包

重置遵守共同选源顺序。只有选中 Mirror 时才请求 `GET /api/resources/{res_id}/latest`，显式传入空字符串 `current_version=""`，编码后保留 `current_version=`。沿用本次目标的 CDK、平台、架构、发布通道和客户端标识。普通增量更新传入真实本地版本，按响应中的包类型安装。[MirrorChyan 自研客户端集成指南](https://github.com/MirrorChyan/docs/blob/main/2.%20自研客户端集成指南.md#增量更新)

1. 空字符串只用于该次全量请求，不能覆盖目标的本地版本或用作 GitHub tag。
2. 重置时先验证 HTTP 状态、业务码和目标版本，再要求 `data.update_type == "full"` 且 `data.url` 可用。若返回 `incremental`、`pack`、未知类型或缺少类型，不下载该包，不得将其标为全量。
3. 无法获得合格全量包时，按已知或未知目标版本规则回退 GitHub，只选全量发布附件，跳过源码热更新。没有可用 GitHub 地址则报错。交接只允许 `mirror/full` 或 `github/full`。

另有两种下载需要完整目录，均在选中 Mirror 后才传空版本，并且只接受明确的 `full`。这两种普通更新仍比较真实本地版本，已是最新时不会重装。

- 独立资源包会同步各资源层的 `pipeline` 和默认配置，并替换包内提供的 `agent` 目录。增量可能省略其中未变化的文件。
- 已打包的主程序使用自定义启动文件名时，正式版更新器 [v1.0.2](https://github.com/overflow65537/MFW-Updater/blob/v1.0.2/updater.py#L282) 会优先启动还存在的原路径。仅更新默认文件名可能留下旧程序。全量替换能恢复自定义名称。标准安装的项目与本体继续支持增量。

Mirror 包必须提供合法的 SHA-256，GitHub 附件有 SHA-256 摘要时同样核验。下载还会比对可用的文件大小、响应长度和归档实际内容。仅凭链接或后缀不会进入安装。

## CDK 状态

**一次查询给出两个独立结果。** 例如 Mirror 返回 CDK 已过期，GitHub 随后查到 v2，版本区显示「有可用更新 v2」，设置页仍显示「CDK 已过期」。即使本地已是最新版本，也要处理同一响应里的 CDK 信息。无需额外请求验证 CDK。

仅在 `force_github` 关闭且当前目标有 RID 时读取 CDK。强制 GitHub 或无 RID 时，不初始化 Mirror 客户端、不解密 CDK，也不刷新或清空 CDK 状态。不要把 CDK 追加到 GitHub 请求、回退请求或文件下载地址中。

下表对应 [MirrorChyan 错误代码表](https://github.com/MirrorChyan/docs/blob/main/6.%20错误代码表.md)、[网络错误分类](../app/utils/network_errors.py)和 [CDK 状态解析](../app/update/providers/mirror.py)。联调仅记录字段是否存在。[验收记录](#验收记录)列出了实测和模拟范围。

| Mirror 返回或本地情况 | CDK 展示 | 版本检查和更新 |
| --- | --- | --- |
| 未填写、仅空白或本地解密失败 | 区分「未配置」和「无法读取」，不判定密钥无效 | 有 RID 时仍可不带 CDK 查版本。更新直接选 GitHub |
| 带 CDK 成功，返回可用直链 | 当前资源可用。有有效到期时间则同时更新剩余时间 | 检查只保留状态。更新仅使用该次更新请求的直链 |
| 带 CDK 成功，只返回版本和到期时间 | 更新到期提醒。缺少直链本身不能证明 CDK 无效 | 检查正常结束。确需下载且没有地址时回退 GitHub |
| `7001` | 已过期 | 保留状态，转 GitHub |
| `7002` | 无效 | 保留状态，转 GitHub |
| `7003` | 额度耗尽 | 保留状态，转 GitHub |
| `7004` | 与当前资源不匹配，标明对应资源 | 保留状态，转 GitHub |
| `7005` | 已封禁 | 保留状态，转 GitHub |
| `8009` | 测试 CDK 不支持下载 | 仅本次下载失败，保留已确认的凭据状态和目标版本，按同版回退 |
| 超时、格式错误、资源或平台参数错误、未知业务码 | 本次无法确认，不将网络或资源故障显示为 CDK 无效 | 按当前操作的失败规则处理 |

**状态传递与展示**

1. 先按业务码提取明确的 CDK 状态。`data` 缺失、为 `null` 或为空对象都不能丢失 7001 至 7005。只有成功响应才读取可用版本和直链。没有 GitHub 地址或回退失败时仍保留已知的 CDK 状态。
2. Desktop 按凭据修订号和 RID 接收状态。更换或清空 CDK 时清除旧提示，忽略旧请求晚到的状态与到期时间。多资源批次中的额度或匹配问题随对应资源展示，不用最后一个包的结果覆盖其他包。
3. [设置页 CDK 卡片](../app/view/setting_interface/widget/line_edit_card.py#L89)优先显示明确状态。倒计时只负责显示，不改写凭据或缓存。到期后保持「已过期」，直到新响应或凭据变更。后台批量检查不逐包弹窗。
4. 状态仅供展示。已配置的 CDK 在下一次 Mirror 查询时仍然传入，由新响应刷新状态。检查、更新和切源都不把凭据值写入结果或日志。

## 现状核对

本节仅记录重构前的行为，链接固定在 `76802513`。当前入口见[模块边界](#模块边界)。

### 代码与预期的差异

| 检查点 | 当前行为 | 判断 |
| --- | --- | --- |
| [项目开关](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1255)和[本体开关](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1773) | 两处读取 `force_github` 都只用于日志。线程[构造时](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L898)就尝试解密 CDK | 保留开关，前移选源判断，强制 GitHub 或无 RID 时跳过解密 |
| [全量请求](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1268)和[安装模式](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1097) | 现有 `FORCE_FULL_DOWNLOAD_VERSION` 取 `v0.0.1`，重置时直接返回全量标记 | 改传空的 `current_version`，交接前核实响应确为 `full` |
| [检查入口](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1026) | `_execute()` 对检查和更新都调用同一个检查方法，靠 `fetch_download_url` 区分。更新拿到返回值后才选下载地址 | 需要拆开 |
| [资源检查顺序](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1275) | 有 RID 先查 Mirror。无 RID 时查 GitHub。镜像返回同版本就结束，只检查时不要求直链 | 开关关闭时的正常请求顺序符合 |
| [Mirror 请求](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L594) 和 [解析](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L636) | 网络异常通常能回退。未统一检查 HTTP 状态，解析异常会跳出检查。7001 至 7004 保留响应数据，后续仍可能采用版本或直链 | 异常回退不完整 |
| [CDK 回传](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/desktop/updates.py#L393)和[剩余时间](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/view/setting_interface/widget/line_edit_card.py#L151) | 当前会带上配置的 CDK。Desktop 仅读取线程上的到期时间，无法分别显示四种业务状态。卡片到期时将时间重置为 `-1` | 需要独立传递状态，保留已过期提示 |
| [检查结果](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1322)与[最终上报](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1980) | 检查方法可能在临时字典中返回 `url`，最终 `UpdateResult` 未带出直链。后续更新会另发请求 | 保留操作间隔离，去掉检查方法返回的直链 |
| [更新时的选源](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1283) | 有 RID 即请求 Mirror。无 CDK 且响应没有直链时，还会用 Mirror 提供的版本查询 GitHub 对应 tag | 无 CDK 的更新应直接访问 GitHub |
| [下载失败](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1062) | 只调用一次 `download_file()`。失败后 `_fail()` 并返回，后续校验异常由 `run()` 统一结束 | 缺少下载回退 |
| [应用自更新](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1742) | 再实现一套镜像检查、GitHub 回退和选包，使用固定 RID、仓库和 Stable | 应共用策略，仅保留目标差异 |
| [资源包选包](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1444) 和 [下载目标](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L2044) | 非多平台资源最终使用 GitHub 源码包，却要先找到发布附件。多平台包可能选中 [7z](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1605)，随后被[热更新](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L1110)拒绝 | 选包顺序与安装能力冲突 |
| [代理设置](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/view/setting_interface/network.py#L146) 和 [下载代理](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/update.py#L138) | 设置分别保存 HTTP 和 SOCKS5，读取时固定取 HTTP 地址。Mirror 下载也会传入自定义代理，与设置说明不一致 | 代理配置需统一 |
| [版本缓存](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/desktop/updates.py#L298) | 缓存按类型、目录、当前版本索引。旧的 `CURRENT` 会令手动全部更新直接跳过，换通道也可能沿用 | 检查结果干预更新 |
| [更新日志](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/desktop/updates.py#L433) 和 [设置页](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/view/setting_interface/update_header.py#L446) | 本体日志按 `MFW-PyQt6` 写入，页面按 `MFW_CFA` 读取。当前版本和新版本还分别在工作线程和服务中落盘 | 项目标识及保存入口分散 |
| [页面渲染](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/view/setting_interface/update_header.py#L534) 和 [待安装包](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/app/utils/local_update.py#L146) | 为显示按钮文字调用 `pending()`，可能恢复目录，或在尝试次数达到 2 时删除包及元数据 | 查询和文件维护需要分离 |

### 离线复现记录

在上述基线上用临时目录、模拟 HTTP 响应和本地生成的压缩包执行了 28 组检查及更新场景。替换的是 HTTP 请求和凭据输入，保留真实的响应解析、选源、下载循环与暂存逻辑。以下为关键观察。模拟响应只用于检验客户端行为，不代表线上服务必然返回这些组合。

| 输入 | 实际请求顺序与结果 |
| --- | --- |
| 有 RID，Mirror 仅返回新版本，无直链 | Mirror 查询 → `AVAILABLE` |
| 无 RID，有 GitHub 地址 | GitHub 最新发布 → `AVAILABLE` |
| Mirror 查询超时，有 GitHub 地址 | Mirror 查询 → GitHub 最新发布 → `AVAILABLE` |
| Mirror 返回 HTML 或 `data=null` | Mirror 查询 → `FAILED`，未请求 GitHub |
| Mirror HTTP 503 或业务码 7001，同时带新版本 | 仍可能返回 `AVAILABLE`。7001 带直链时更新还会使用该直链 |
| 无 CDK，模拟异常响应仍返回直链 | Mirror 查询 → Mirror 下载 → `RESTART`。这是防御性用例 |
| 有 RID，Mirror 返回 v2 但没有直链 | Mirror 查询 → GitHub 对应 v2 发布 → GitHub 下载 → `RESTART` |
| 有 CDK，Mirror 下载超时、传输中断或返回坏包 | Mirror 查询 → Mirror 下载 → `FAILED`，未请求 GitHub |

下载超时也分别在本体、单资源项目、独立资源包和启动更新路径复现。`RESTART` 仅表示已在临时目录备好安装包。没有连接真实服务或启动外部安装器。

另用真实 `UpdateService` 和模拟网络连续执行「后台检查 → 手动更新」。带 CDK 时，两次操作各查询一次 Mirror，随后下载一次，符合操作隔离的目标。无 CDK 时，后台检查查询 Mirror，手动更新又先查询 Mirror 再访问 GitHub。需要去掉的是无 CDK 更新阶段的 Mirror 请求。

补充离线模拟中，7001 至 7004 配合空对象均能进入 GitHub 回退，配合 `data=null` 均直接失败。成功响应在当前版本和新版本两种情况下都能提取到期时间。设置页倒计时到期后，连续两次刷新分别显示「已过期」和「未知」。这些结果来自模拟数据，真实接口返回见文末。

已有 7 个相关测试文件共 77 项通过。[资源热更新测试](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/tests/test_bundle_update.py#L126)和[安装交接测试](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/tests/test_installer_handoff.py#L112)直接替换检查方法，[队列测试](https://github.com/overflow65537/MFW-PyQt6/blob/768025135dffde49c44bca284b1c9cc40904d3fe/tests/test_update_lifecycle.py#L32)替换整个线程。这些替身覆盖线程和安装边界，无法验证请求顺序。后续已补上离线 HTTP 响应、真实工作线程与编辑器重载的联合测试。

## 模块边界

保留 [Desktop 的串行队列](../app/desktop/updates.py#L152)、[按操作 ID 展示的进度](../app/presentation/updates.py)、[启动流程](../app/desktop/startup.py)及[外部安装器入口](../app/desktop/installer.py)。原 `app/utils/update.py` 的业务逻辑已移至 [app/update](../app/update/engine.py)。新包不依赖 PySide6、QFluentWidgets、全局 `cfg`、桌面协调器或窗口。CLI 继续只运行本地任务。

```text
设置页 / 资源包页 / 主窗口拖入 / StartupFlow
          ↓  提交操作、读取状态
Desktop · UpdateService → UpdateWorker (QThread)
          ↓  不可变请求、取消检查、进度回调
app/update · engine
          ├─ check  → 检查策略 → Mirror 或 GitHub → 版本结果
          ├─ update → 下载策略 → 解析包 → 下载与校验 → 安装
          └─ local  → 校验本地包 → 安装交接
          ↓  一个最终结果
Desktop · 刷新资源 / 记录日志 / 重启确认 / 继续队列
```

### 代码归属

下表列出新入口和文件职责。选源规则集中在策略层，HTTP 适配器和安装器互不调用。

| 位置 | 负责 | 边界 |
| --- | --- | --- |
| [`app/update/models.py`](../app/update/models.py) | 目标、操作、发布信息、下载计划、失败原因、结果 | 可独立导入。[桌面契约](../app/desktop/contracts.py)兼容导出同一类型 |
| [`app/update/policy.py`](../app/update/policy.py) | 先由 `allow_mirror(query)` 决定是否允许进入 Mirror 流程，再分别生成检查和下载候选。判断错误能否切源 | 纯函数。下载策略不接收检查结果。不能为了构造参数而提前读取 CDK |
| [`app/update/providers/mirror.py`](../app/update/providers/mirror.py) | 共用请求构造、HTTP 与业务码校验。配置了 CDK 就随请求发送，统一提取状态和到期时间。仅更新入口返回包地址 | 两个入口返回不同类型，避免用 `fetch_download_url` 切换返回内容。不自行调用 GitHub |
| [`app/update/providers/github.py`](../app/update/providers/github.py) | 仓库地址、最新发布和指定 tag 查询、附件、源码包和热更新配置地址 | 已锁定版本只查对应 tag，未知版本才查最新发布。版本检查不依赖附件存在 |
| [`app/update/assets.py`](../app/update/assets.py) | 根据目标类型、系统、架构、安装方式选择可用的包 | 先过滤不兼容项，再评分。传入合成附件列表即可测试 |
| [`app/update/transport.py`](../app/update/transport.py) | 注入 HTTP 请求，控制超时、取消、响应关闭、代理与认证 | GitHub Token 只送至其 API。Mirror 元数据请求禁止重定向。应用内 HTTP 或 SOCKS5 代理仅用于 GitHub，系统网络设置仍可生效 |
| [`app/update/downloader.py`](../app/update/downloader.py) | 单次流式传输、进度、长度和摘要校验 | 不控制重试。暂存区负责清理失败文件 |
| [`app/update/archives.py`](../app/update/archives.py) | 检查实际格式、成员路径、完整性与增量清单 | 只处理暂存副本，校验通过后交付 `VerifiedArchive`。7z 自解压包只取归档内容，不执行程序 |
| [`app/update/hotfix.py`](../app/update/hotfix.py) | 归档解压、资源锁、备份、替换、同步 Interface 和回滚 | 复用 [hotfix_extract.py](../hotfix_extract.py) 和[资源锁](../app/core/config/locks.py#L117)。不联网、不重载编辑器 |
| [local_update.py](../app/utils/local_update.py) | 暂存、校验、发布安装包、读取待安装状态及显式恢复 | 保留现有目录协议。区分只读查询与写入维护 |
| [`app/update/engine.py`](../app/update/engine.py) | 协调一次检查或一次更新，选择下一次尝试，交付单一结果 | 全部切源逻辑在此调用同一策略。无批次、提示框或程序退出逻辑 |
| [`app/desktop/update_request.py`](../app/desktop/update_request.py) | 读取设置、目标平台和凭据，构造请求快照 | 调用策略决定是否允许读取 CDK。拖入本地包时不取网络配置 |
| [`app/desktop/update_worker.py`](../app/desktop/update_worker.py) | 在线程中运行引擎，转换进度与结果信号，传递取消请求 | 取代 `BaseUpdate → Update → MultiResourceUpdate` 继承链，三个目标共用一个线程适配器 |
| [`app/desktop/update_state.py`](../app/desktop/update_state.py) | 展示缓存、凭据修订、按 RID 存放状态、更新说明 | 不提供下载地址或下载决策。设置变更时使旧请求的展示结果失效 |
| [`app/desktop/update_messages.py`](../app/desktop/update_messages.py) | 将结构化错误翻译成一次最终提示 | 两源均失败时保留各自原因、业务码或 HTTP 状态，不输出请求地址 |
| [UpdateService](../app/desktop/updates.py) | 冻结请求、排队、取消、回收线程、记录结果、刷新资源和发布状态 | 从结果读取 CDK 状态和恢复位置。通过只读快照提供待安装状态，串行处理批次 |
| [StartupFlow](../app/desktop/startup.py)、[installer.py](../app/desktop/installer.py) | 批次衔接、安装确认、复核待安装包、启动外部安装器、恢复自动运行 | 只消费最终结果。切源期间不触发重启、下一批或启动任务 |

### 数据与状态

| 对象 | 最小内容 | 生命周期 |
| --- | --- | --- |
| `UpdateRequest` | 操作 ID、批次 ID、入口、目标类型、配置 ID、规范目录、项目名、当前版本、`force_github`、RID、仓库、平台、架构、通道、多平台标记、本地包路径 | 入队时冻结目标和选源设置。先判定是否允许 Mirror，只有允许时才读取对应凭据。后续切换页面或配置不改动已排队请求 |
| `ReleaseInfo` | 来源、版本号、更新说明 | 检查时只供展示。无 CDK、Token、直链或原始响应。不能作为更新入口的参数 |
| `CdkStatus` | 凭据修订号、RID、状态、可选业务码和到期时间 | 独立于版本信息。Mirror 返回错误、GitHub 回退成功或最终失败时都能随结果返回，不含凭据值 |
| `DownloadPlan` | 本次更新尝试的实际来源、目标版本、包类型、摘要、可选长度、安装方式、本次获取的地址 | 仅更新路径创建。引擎在本次操作内保留已锁定的目标版本，切源时重新生成计划。地址只在本次尝试内使用，不写缓存或日志 |
| `UpdateFailure` | 来源、阶段、错误种类、可显示的参数、可选 HTTP 或业务码 | 保留尝试顺序，分辨远端错误、本地 I/O、取消、占用、安装与恢复错误 |
| `UpdateProgress` | 操作 ID、尝试序号、当前来源、阶段、已收字节和总字节 | 仅接受当前操作、当前尝试的进度。排队与取消状态由 Desktop 补充 |
| `UpdateResult` | 原目标、最终状态、版本、更新说明、实际来源、尝试摘要、可选的 `CdkStatus` 和恢复路径 | 每个操作仅发布一次。Desktop 完成必要的资源重载后再通知页面和批次 |

保留现有 `UpdateSource` 表示入口，新增独立枚举表示在线来源。不要把 `CHECK`、`STARTUP` 和 `mirror`、`github` 混放在同一字段。凭据通过单次操作私有的网络配置传入，策略只读取是否可用。配置快照、异常和调试输出都要避免泄露 CDK、Token 和签名链接。

[网络错误分类](../app/utils/network_errors.py)不导入 Qt。[翻译适配器](../app/utils/network_error_helper.py)保留通知渠道接口，Desktop 根据操作结果决定提示时机。后台检查不逐条弹窗，回退成功不显示失败弹窗。

## 执行流程

### 检查与更新各自进入引擎

```text
prepare(request)
  本地拖入或已有待安装包 → 直接校验和交接
  若 force_github 开启或目标没有 RID
    有效 GitHub 地址 → 仅 GitHub
    无有效地址 → 返回配置错误
  到这里才读取并解密 CDK
  检查 → Mirror 优先
  在线更新或重置 → 有 CDK 则 Mirror 优先，否则仅 GitHub
  仅 GitHub 且地址不可用 → 返回配置错误

check(request)
  根据 prepare 的结果选择来源
  请求候选来源的版本信息，查询 Mirror 时有 CDK 就传入
  若走 Mirror，先解析 CDK 状态，丢弃检查响应里的直链
  成功时返回 CURRENT 或 AVAILABLE，并附带本次取得的 CDK 状态
  仅 Mirror 检查出错且 GitHub 可用时改查 GitHub 最新发布
  无可用源或全部失败时返回 FAILED 和原因

update(request)
  根据 prepare 的结果选择来源，初始目标版本未知
  每次尝试前检查取消
    Mirror → 携带 CDK，需要完整目录时 current_version 传空字符串
             解析 CDK 状态，成功取得有效版本时立即锁定
    GitHub → 已锁定则只查对应 tag，未锁定才查最新发布
    普通更新确认版本相同或远端更旧时返回 CURRENT
    需要完整目录时只接受全量包，Mirror 必须明确返回 full
    根据本次响应选包、下载并校验
    Mirror 可回退错误 → 清理本次残包，保留已锁定版本和 CDK 状态
                        有 GitHub 地址则继续，否则报告原因
    其他失败 → 返回 FAILED 和尝试记录
    校验成功 → 停止选源，执行一次热更新或安装交接
```

每次操作在入队时固定查询条件。两条路径可以共享请求构造与解析代码，分别发起请求，不共享 HTTP 响应或下载计划。`check()` 不启动下载，`update()` 不调用 `check()`。同一次更新从 Mirror 回退到 GitHub 时，已经确认的目标版本保持不变。

### 包选择与安装方式

| 目标 | 版本和来源配置 | GitHub 取包方式 | 安装去向 |
| --- | --- | --- | --- |
| `APPLICATION`，多资源模式下的本体 | 取应用自身版本，固定 RID `MFW-PyQt6`、仓库 `overflow65537/MFW-PyQt6`、Stable | 按[发行产物](../.github/workflows/install.yml#L663)匹配平台和架构，Windows 用 ZIP，Linux 和 macOS 优先 tar.gz | 交给外部更新器。Mirror 增量包保留对应模式 |
| `PROJECT`，单资源模式的整体项目 | 当前项目的 Interface 和资源通道 | 先判定是否可用源码热更新。可用时按 tag 取 zipball，否则选择兼容的全量附件 | GitHub 源码热更新就地应用。GitHub 全量和 Mirror 包沿用外部交接 |
| `BUNDLE`，独立资源包 | 逐包读取 Interface、RID、GitHub 和 `mirrorchyan_multiplatform` | 未声明多平台时直接用对应 tag 的 zipball。多平台时仅从可热更新附件中选包 | 两个来源均在该资源目录就地更新，不覆盖本体待安装包 |
| `RESET`，重置项目 | 沿用单资源项目配置。选中 Mirror 时传 `current_version=""` | 强制全量，跳过同版本短路和热更新判定 | 只交接通过类型与内容校验的全量包 |
| `DROP`，本地拖入 | 本地路径 | 不请求网络 | 只接受全量包，以 `local/full` 交接。检测到增量清单时保留原件和已有待安装包 |

- 普通项目更新按 [GitHub 适配器](../app/update/providers/github.py)和[本地项目配置](../hotfix_extract.py)的规则优先查 `CFA_setting.json`，兼容 `update_flag.txt`。本地与远端标记非空且一致时按 tag 下载源码热更新，不要求另有发布附件。标记不能核实时使用全量附件。重置跳过标记查询。
- 先由安装方式限制包格式。当前原地热更新接受 ZIP 和 gzip 压缩的 tar，兼容 `.tgz`。外部交接仍按[实际归档内容](../app/update/archives.py)识别 ZIP、tar.gz、7z 和已支持的自解压容器。仅扩展名匹配不足以通过校验。
- 预检覆盖文件名和目录路径。允许归档显式记录根目录 `./`，拒绝绝对路径和包含 `..` 的条目。自解压包只解析归档内容，不运行其启动程序。
- 正式版 [MFW-Updater 的增量清单读取](https://github.com/overflow65537/MFW-Updater/blob/v1.0.2/updater.py#L1601)兼容 ZIP 和 tar.gz。增量 7z、缺失或矛盾的 `change.json` / `changes.json`、缺少新增或修改文件的包都会在交接前被拒绝。
- GitHub 回退重新选择包与安装方式。不得复用 Mirror 的 `incremental` 标志、直链、文件名或元数据。Mirror 增量下载中断后若改用 GitHub 全量包，交接记录必须为 `github/full`。

### 回退和取消边界

| 情况 | 处理 |
| --- | --- |
| Mirror 检查失败 | 保留已识别的 CDK 状态。有 GitHub 地址则查询 GitHub 版本一次。失败响应中的版本不可用于指定 tag |
| Mirror 正常返回当前版本 | 普通检查或更新返回 `CURRENT`，不再切源。重置继续获取全量包 |
| Mirror 解析下载地址失败、无直链、CDK 被拒、直链失效、流中断 | 若可用则转 GitHub。仅从成功响应保留可信目标版本，未知时取最新发布 |
| Mirror 返回残包、HTML 或损坏的压缩包 | 在写入目标前清理该次残包，按锁定版本回退 GitHub 一次。读取文件时的本地 I/O 错误不切源 |
| 重置时 Mirror 返回的包类型不是 `full` 或没有声明类型 | 拒绝该包，保留成功响应已确认的版本，回退 GitHub 全量附件。没有可用附件或仓库则明确失败 |
| 无 GitHub 地址、GitHub 失败或同版不可用 | 结束并返回可操作的原因。两源均失败时保留两次原因，只展示一次最终错误 |
| 用户取消、应用退出、资源占用、磁盘空间不足、权限不足 | 停止后续尝试。取消返回 `CANCELLED`，其他情况按原始原因失败 |
| 正在替换、交接失败、回滚失败或重载失败 | 禁止切源重装。按原事务恢复或记录受影响的目录和恢复路径。已提交的更新不能因迟到取消改报取消 |

每次操作最多使用两个来源，方向仅为 Mirror → GitHub。每次来源尝试可包含必要的元数据、配置和文件请求。切源不重新入队，不产生第二个操作 ID。切源前关闭响应、移除本次残包、复查取消状态。新尝试递增序号，把下载字节数和速度归零。页面按操作 ID 和尝试序号过滤迟到的进度。进度到 100% 仅表示本次传输结束。

### 文件和桌面状态

1. **文件隔离**　沿用 `update/staging/<operation_id>/`。每次尝试使用独立临时文件，成功校验后才进入安装。热更新在独占锁内完成备份、替换、同步和必要的回滚。恢复失败保留原件并报告路径。
2. **交接协议**　沿用 [handoff()](../app/utils/local_update.py#L173) 对 `update/new_version/` 的目录替换。保持 `source`、`mode`、`version`、`package_name`、`download_time`、`attempts` 字段兼容。切源不增加外部安装尝试次数。保留启动根目录、父进程参数与直接运行标记。
3. **待安装包**　启动或显式维护时在写锁内恢复中断交接、处理超过重试次数的包、读取并消费更新器错误。由 Desktop 发布只读快照。设置页渲染不扫描、改名或删除文件。用户确认安装后仍需复核包路径和时间戳。旧版明文 GitHub Token 的迁移在桌面启动阶段执行，打开设置不会触发迁移。
4. **缓存和日志**　检查缓存仅供展示。去重只合并仍在进行、目标及查询条件相同的检查。缓存键包含目标类型、规范目录、项目标识、本地版本、`force_github`、RID、仓库、发布通道及平台架构。资源重载或条件变化时失效。切换开关后，新检查不能与旧策略的请求合并，旧回调不能覆盖新展示。手动更新、全部更新和重置均不被旧 `CURRENT` 跳过。统一按目标项目名保存和读取说明，本体兼容读取旧的 `MFW_CFA` 目录。
5. **队列与启动**　工作线程报告结果、释放文件并真正退出后才推进队列。按实际目录[重载资源](../app/desktop/coordinator.py#L751)。保留 CI/Alpha 自动更新限制、批次跳过原因和仅一次自动运行。等待重启决定时暂停队列，仅匹配的答复能继续。退出时停止新请求并等待当前工作收尾。

### 热更新的资源校验和回滚

- 更新范围包括旧 Interface 的 `resource[].path`、`controller[].attach_resource_path`，以及新 Interface 声明且包内提供的资源层。每层只清理 `pipeline/` 和该层根目录的 `default_pipeline.json`、`default_pipeline.jsonc`。不递归搜删同名文件。
- 新包省略默认配置时删除旧文件，切换后缀时只保留新版。同一层同时提供两种后缀会被拒绝。不同层可以使用不同后缀。
- 持有资源写锁时，先备份并替换文件，再用 MaaFramework 按声明顺序加载每组主资源。按运行时规则跳过不存在的可选附加目录，各控制器的附加层独立验证。主资源 hash 在附加层加载前读取，读取失败只记录警告。
- 全部加载通过后才写入新版 Interface。必需目录缺失或任一层加载失败会回滚文件，返回 `FAILED`，不切换下载源或刷新编辑器。回滚不完整时保留备份并显示恢复路径。

## 实施顺序

计划提交为 `258012d2`。以下各阶段在同一个本地分支依次提交。每个操作只有一个执行者，不会同时运行两套实现。若需定位回归，可用表中提交在隔离目录重放示例。

| 阶段 | 实施结果 | 验收点 |
| --- | --- | --- |
| 1　固定基线 `83052a76` | 从 HTTP 边界记录请求，构造真实归档和故障响应 | 9 个已知偏差先作为严格预期失败，后续逐项修复，最终没有遗留预期失败 |
| 2　统一契约 `6ab6d50b` | 抽取不可变请求和选源策略，先判断开关与 RID，再按需获取凭据 | 三种目标统一执行优先级，强制 GitHub、无 RID 和本地拖入均不读取 CDK |
| 3　拆出检查 `18b42d8f` | 两个来源各自解析元数据，检查结果与 CDK 状态独立 | 失败响应不锁版本。无直链可检查，检查附带直链也不保留 |
| 4　独立下载 `f4651f02` | 按当次请求获取下载地址，切源时沿用本次可信版本 | 无 CDK 直接走 GitHub。已知目标只查同版 tag，重置传空版本，残包校验失败可切源 |
| 5　隔离安装 `080bc0f5` | 拆分归档预检、热更新、回滚和外部交接 | 远端坏包在写入前被拒绝。安装失败不重试其他来源，恢复失败保留原件 |
| 6　桌面适配 `a264064b` | 单一工作线程适配器，按 RID 和凭据修订发布状态，显式刷新待安装快照 | 队列等线程和文件释放。旧响应不覆盖新设置，缓存不跳过显式更新 |
| 7.1　兼容性验证 `c2a21f6f`、`ec357f56` | 兼容改名入口、GitHub 发布页地址和 7z 自解压包，拒绝将增量包误作全量包交接 | 按正式版更新器能力选包。校验不通过时保留原始文件和已有的待安装包 |
| 7.2　清理与集成验收 `22fc2751` | 删除重复解压方法和旧错误提示，补齐翻译、依赖边界、真实线程测试和设置页状态展示 | 对照下方矩阵和验收记录。外部交接字段与启动参数保持兼容 |

**迁移结果**

- [桌面冒烟测试](../tests/test_desktop_smoke.py)和[桌面探针](../tests/desktop_probe.py)在 HTTP 边界模拟网络。原来的 `check_update`、`check_ui_update` 和 `MultiResourceUpdate` 调用点已移除。冒烟测试保留实际的更新工作线程和队列，退出时断言队列为空。
- [依赖边界测试](../tests/test_presentation_boundaries.py)扫描直接导入、相对导入和常量形式的动态导入。另在新进程阻止加载 Qt、桌面服务、全局设置、GUI 日志和信号总线，导入引擎并检查工作目录没有产生文件。[CLI 测试](../tests/test_cli.py)不允许导入更新包。
- [开发说明](development.md)列出维护入口。保留 `force_github` 和已保存的设置，简中、繁中和日文翻译同步更新。GitHub 请求支持 HTTP 和 SOCKS5 自定义代理。
- 若发现旧包被覆盖、切源触发两次安装、重启时重复提交任务或恢复副本丢失，先保留暂存区和备份，停止安装，按操作 ID 核对请求、目录交换和启动记录。

## 验收矩阵

### 来源与请求顺序

在 HTTP 边界模拟响应，记录请求的主机、路径、顺序、代理选择和下载次数。检查用例断言零文件下载、零安装调用。更新用例同时核对最终状态、来源和目标文件。除特别说明，假设 `force_github` 关闭、GitHub 地址可用、远端版本更新且替代源能够成功。

以下共同优先级用例覆盖本体、单资源项目和独立资源包。强制 GitHub 和无 RID 时，同时核对凭据读取、解密次数和实际请求轨迹。

| 编号 | 场景 | 预期结果 |
| --- | --- | --- |
| P01 | 开启强制 GitHub，有 RID 和有效 CDK，分别检查、手动更新、启动更新、批量更新和重置 | 适用入口均只访问 GitHub，CDK 读取、解密和 Mirror 请求次数均为零 |
| P02 | 开启强制 GitHub，目标有 RID，GitHub 地址缺失或无效 | 检查和更新均明确报告仓库地址错误，零网络请求，不回退 Mirror |
| P03 | 关闭开关，RID 缺失、为空或仅空白，已配置 CDK | 有 GitHub 地址时只走 GitHub，无地址时直接报错。两种情况都不读取或解密 CDK |
| P04 | 强制 GitHub 时 GitHub 限流、下载断流或包损坏 | 保留 GitHub 失败原因，禁止转 Mirror |
| P05 | 混合批次包含有 RID 和无 RID 的资源，批次开始时开关关闭 | 逐包选源，只有具备 RID 的目标才进入 Mirror 流程。某包失败不改变下一包的规则 |
| C01 | 有 RID，分别使用有、无、不可解密的 CDK | 均先查 Mirror。只有第一种附带 CDK，后两种不传凭据值。正常响应后 GitHub 请求数为零 |
| C02 | 无 RID，分别提供 `github`、仅旧 `url`、均为空 | 前两种仅查 GitHub。均为空时零请求并报告 GitHub 地址配置错误 |
| C03 | Mirror 同版本、新版本无直链 | 分别返回 `CURRENT`、`AVAILABLE`，均不回退 |
| C04 | Mirror 超时、HTTP 503、HTML、`data=null`、空版本 | 逐项验证只回退一次到 GitHub，采用 GitHub 的版本和说明 |
| C05 | Mirror 7001 至 7005 或其他业务错误，同时附带表面可用的数据 | 忽略错误响应中的版本和直链，改查 GitHub。没有 GitHub 时报告原始错误 |
| C06 | GitHub 检查返回无附件的新发布、限流或无效响应 | 无附件仍能报告有更新。限流或无效响应失败，不再反向请求 Mirror |
| C07 | 带有效 CDK 检查，成功响应同时含版本、更新说明、到期时间和直链 A | 版本、说明和到期提醒可用。检查返回值、缓存、日志和持久化数据中均无 A，不下载文件 |
| C08 | 携带 CDK 检查，Mirror 报告已是最新并返回到期时间 | 一次查询得到 `CURRENT` 和到期时间，无额外状态请求，不下载文件 |
| C09 | 将 7001 至 7005 分别与 `data` 缺失、`null`、空对象和携带版本的对象组合 | 分别识别对应状态并尝试回退。GitHub 返回新版本、同版本或失败均不覆盖 CDK 状态 |
| C10 | 前次报告额度耗尽，凭据未变，本次 Mirror 查询成功 | 本次仍携带 CDK，按新响应刷新状态。另测超时和未知错误，不把它们映射为无效 CDK |
| U01 | 有 RID，无 CDK，分别在未检查、检查已成功两种情况下更新 | 本次首个请求均发往 GitHub，Mirror 请求数为零，不沿用检查时的版本 |
| U02 | 有 RID 和 CDK，上次检查走过 GitHub | 本次先从 Mirror 取包，成功后不请求 GitHub |
| U03 | 有 CDK 无 RID，或只有 RID 无 CDK 且未配置 GitHub | 前者直接用 GitHub，后者在下载前说明缺少可用渠道 |
| U04 | Mirror 地址为空、CDK 被拒、直链 403、下载超时、写入部分字节后断开 | 逐项验证转 GitHub，前一份残包不参与后续校验或安装 |
| U05 | Mirror 已确认 v2，随后下载失败，GitHub 最新为 v3 | 只取 v2，禁止请求最新发布。缺少同版或兼容包时给出明确提示，不安装 v3 |
| U06 | Mirror 与 GitHub 都失败 | 最多一次切源。记录两个阶段的原因，最终只上报一次 `FAILED` |
| U07 | Mirror 返回 HTML、残包或损坏归档，另测本地写满磁盘和用户取消 | 前三种在写入目标前清理并转 GitHub 一次。磁盘错误保留具体原因，取消不再发请求 |
| U08 | 强制重置同版本、正常更新同版本、拖入本地包 | 分别执行全量重装、返回 `CURRENT`、零网络交接 |
| U09 | 分别配置 HTTP、仅 SOCKS5、无自定义代理 | GitHub 查询和下载使用对应配置。Mirror 按设置说明不使用应用自定义代理，检查和下载一致 |
| U10 | 有 RID 和有效 CDK，检查得到直链 A，紧接着更新得到直链 B | 两个操作各请求一次 Mirror 发布信息。只下载 B 一次，不下载 A，不为 B 再次查询 |
| U11 | 检查后分别移除、新增或更换 CDK | 移除后直接使用 GitHub。新增或更换后使用本次 CDK 请求 Mirror，不使用旧直链 |
| U12 | 前一次检查显示同版本、失败或返回旧版本，更新时已有新版 | 三种情况下均独立请求本次来源。以更新响应为准，旧检查无法跳过更新或锁定版本 |
| U13 | 有 CDK，Mirror 返回明确的凭据错误，随后 GitHub 取包成功 | 同时保留安装结果和 CDK 状态。GitHub 请求和下载地址中均未追加 CDK |
| U14 | Mirror 在确认版本前超时或返回带版本号的错误响应 | 只查 GitHub 最新发布，不用错误响应中的版本构造 tag |
| U15 | 重置走 Mirror，本地与远端版本相同，服务返回 `full` | 检查编码后的查询串保留 `current_version=`，本地版本保持原值。仍下载全量包并以 `mirror/full` 交接 |
| U16 | 重置时 Mirror 确认 v2，但类型为 `incremental`、`pack`、未知或缺失 | 不访问该直链。只尝试 GitHub v2 全量附件。若没有仓库或同版全量包则失败，保留旧待安装包 |
| U17 | 普通更新走 Mirror，服务器分别返回全量与增量 | 支持增量时传真实本地版本。按本次实际类型选择处理方式，不沿用重置参数 |
| U18 | 标准入口、改名后的入口和独立资源包分别在 Mirror 下载 | 标准入口传本地版本，后两者只取全量。检查仍传真实本地版本，普通更新不重装同版本 |

### 安装、生命周期与展示

| 编号 | 场景 | 必须保持的结果 |
| --- | --- | --- |
| I01 | GitHub 无发布附件，非多平台资源有源码包 | 直接获取对应 tag 的 zipball，能成功就地安装 |
| I02 | Windows 多平台资源同时提供 7z 与 ZIP，或仅有不支持的包 | 选择可安装的 ZIP。没有候选时在下载前报告格式不兼容 |
| I03 | 本体按 Windows、Linux、macOS 和 x86_64、aarch64 组合选包 | 逐一匹配[构建矩阵](../.github/workflows/install.yml#L87)。没有匹配项时不猜测其他架构 |
| I04 | Mirror 增量失败，转 GitHub 全量。已有上一份待安装包 | 成功后包与 `github/full` 元数据一致。任一步骤失败时仍能读回旧包，或明确指向保留的恢复目录 |
| I05 | 资源被运行或预览占用，替换失败，回滚失败 | 分别拒绝写入、恢复原文件、保留备份并阻止受影响配置自动运行。均不切源 |
| I06 | 本地拖入带 7z 自解压头的全量包，另测损坏、加密、截断、异常目录和增量 ZIP 或 7z | 完整包只在暂存副本中去掉启动头，原始文件不变。本地增量包不交接，已有待安装包不变 |
| I07 | 真正的 Qt 工作线程先检查 v2，再更新到 v3。Mirror 下载的包损坏 | 不使用检查时的直链。只请求 GitHub v3，更新后重载目标编辑器，另一个资源包和原任务配置不变 |
| D01 | 切换配置、同目录别名、切换发布通道、手动全部更新 | 旧结果不能覆盖新目标。相同目录去重。新通道和显式更新不复用旧的「已是最新」判定 |
| D02 | Mirror 已显示进度后切源，重建页面，重复取消，旧信号晚到 | 保留操作 ID。新尝试从零计数，旧尝试不覆盖新进度。文件和线程释放后只完成一次 |
| D03 | 启动更新期间失败回退、等待重启、重复答复、关闭程序 | 不提前推进批次。只处理匹配答复，最多提交一次自动运行。退出等待线程安全结束 |
| D04 | 初始化与反复重绘设置页，待安装包已超过尝试次数 | 仅渲染不改变文件。显式维护时按原规则处理，仅通知一次 |
| D05 | 本体与资源分别检查，已有旧目录日志，检查未发现新版本 | 按相同项目标识读写。保留旧日志，缺失时复用响应正文，不额外联网 |
| D06 | Mirror 请求期间更换 CDK，旧响应晚到 | 以配置修订号识别旧凭据，不写回旧到期时间。请求轨迹和错误日志不含凭据及带签名的完整 URL |
| D07 | 资源 A 返回 7004，资源 B 返回可用，交换回调顺序 | 仅 A 提示与当前资源不匹配，B 保持可用，不将整份 CDK 判为无效 |
| D08 | 到期后连续刷新卡片并重建设置页 | 「已过期」保持可见，直到凭据更换或新响应刷新状态。计时器不写配置 |
| D09 | 带 RID 检查尚未结束时开启 `force_github`，重新检查且重建设置页 | 开关保留新值。新旧请求不合并，新检查与随后更新只走 GitHub，旧结果不覆盖新展示 |
| D10 | 连续关闭更新服务，窗口销毁时不再有更新任务 | 退出等待线程结束，释放刷新回调与状态对象。重复关闭安全 |

## 验收记录

### 真实接口与测试 CDK

2026-12-31 在隔离环境使用 `MAA_Punish` 的 Windows x86_64 Stable 元数据接口。分别验证了空 `current_version` 的全量查询和从 `v3.14.22` 开始的普通检查。八个样本都通过真实 Mirror 接口，错误后的 GitHub 响应由测试替身提供。未跟随测试 CDK 返回的下载链接，也未把凭据或签名 URL 写入仓库。

| 样本 | 真实 HTTP / 业务码 | 服务端数据 | 新检查入口的结果 |
| --- | --- | --- | --- |
| 正常测试 CDK，4 个 | 200 / 0 | 返回 `version_name`、`url`、`cdk_expired_time` 和 `sha256`。空版本请求返回 `update_type=full` | 一次 Mirror 请求，报告 `AVAILABLE`、凭据可用及到期时间。检查结果无直链 |
| 已过期，1 个 | 403 / 7001 | 有版本，无直链、到期时间和摘要 | 保留已过期，改查 GitHub 最新发布 |
| 类型不匹配，1 个 | 403 / 7004 | 同上 | 保留该 RID 的不匹配状态，改查 GitHub 最新发布 |
| 次数达到上限，1 个 | 403 / 7003 | 同上 | 保留额度耗尽，改查 GitHub 最新发布 |
| 已封禁，1 个 | 403 / 7005 | 同上 | 保留已封禁，改查 GitHub 最新发布 |

- `7002`、`8009`、空数据、未知码、传输中断以及损坏的包由脱敏离线用例覆盖。错误响应中的版本不作为锁定目标。
- 独立请求 GitHub 最新发布和指定 tag。实测 `MFW-PyQt6 v4.10.8` 与 `MAA_Punish v3.14.23` 的发布清单，均能为 Windows、Linux、macOS 各选中 x86_64 和 aarch64 的正确附件。只读取清单，没有下载这些发行包。
- 匿名查询 Mirror 时，本体元数据版本为 `v4.9.5`，低于本地代码的 `v4.10.9`。这是当时的服务快照。普通更新不自动降级，也不会因为 Mirror 版本偏旧再查 GitHub 比较。

### 安装与重启

| 环境 | 实测范围 | 结果 |
| --- | --- | --- |
| Windows x64，正式版 [MFW-Updater v1.0.2](https://github.com/overflow65537/MFW-Updater/releases/tag/v1.0.2) | 校验发布附件的 SHA-256，使用实际更新器运行普通增量、改名后全量、坏包回退、GitHub 全量、Mirror 全量、本地 ZIP、本地 7z 自解压包 | 7 条路径均启动测试程序，核对入口名、`--direct-run`、配置保留、元数据消费和包备份 |
| Windows x64，另行编译的 Go 分支 `886f9c9` | GitHub 全量、Mirror 全量、Mirror 增量、坏包回退、本地 ZIP | 5 条交接路径通过。该分支仅用于兼容性检查 |
| Windows x64，Qt 离屏环境 | [真实线程与资源重载](../tests/test_update_end_to_end.py)，离线 HTTP、临时资源目录、真实队列和文件操作 | 两次独立查询，回退锁定更新版本，只重载目标资源 |

以上安装测试从临时发行目录启动，包内是可记录启动参数的测试程序。未替换用户安装，未使用正式付费 CDK 下载，未完成整套 Nuitka 发行构建。Windows ARM64、Linux、macOS 的实际安装、签名和重启仍需对应平台验证。

### 回归入口

- [选源策略](../tests/test_update_policy.py)、[请求级回归](../tests/test_update_routing.py)、[响应与 CDK](../tests/test_update_providers.py)覆盖两张决策表。
- [传输和回退](../tests/test_update_download.py)、[选包](../tests/test_update_assets.py)、[安装事务](../tests/test_update_install.py)、[交接恢复](../tests/test_installer_handoff.py)核对出错时的磁盘状态。
- [桌面生命周期](../tests/test_update_lifecycle.py)、[设置页](../tests/test_settings_groups.py)与[启动流程](../tests/test_startup_flow.py)核对切换配置、取消、重建和重启。

在隔离副本中使用 Python 3.12 和开发依赖。回归前单独设置临时用户配置目录。更新依赖包含 `packaging`、`requests[socks]` 和 `py7zr>=1.1.4`，见 [requirements.txt](../requirements.txt)。常用命令如下。

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python tools/lrelease.py
python tools/rcc_resources.py
python -m pytest -q tests -k "update or installer or startup_flow or settings_groups"
python -m pytest -q tests
```

### 回归结果

Windows x64，Python 3.12.15，PySide6 6.12.0，Qt 离屏模式。测试使用隔离目录，真实凭据不参与自动化回归。

| 验证项 | 结果 |
| --- | --- |
| 主线 `76802513` | 1,102 项测试、27 个子测试通过 |
| 更新实现 `22fc2751` | 1,415 项测试、27 个子测试通过。两条 `QMouseEvent.pos()` 弃用警告来自 QFluentWidgets，与基线一致 |
| 静态检查 | 51 个新增或修改的 Python 文件没有新增 Ruff 诊断，25 个新增文件的格式检查通过。其余 7 条诊断在基线已有 |
| 设置页 | 简中、繁中、日文翻译和 Qt 资源编译通过。离屏检查 790 与 930 像素宽度，覆盖长 RID、CDK 状态及强制 GitHub |

排查期间，桌面冒烟测试曾在窗口已关闭后出现 Windows 原生访问冲突。原来的测试只替换快捷键初始化，关闭时会启动系统键盘监听线程。测试现已隔离整个系统键盘后端，仍执行真实更新线程和退出断言。隔离对照的 12 次退出均通过，尚不能认定监听线程是唯一成因。另一次并行运行原生测试时进程也曾异常退出，表中全量回归均为串行运行。
