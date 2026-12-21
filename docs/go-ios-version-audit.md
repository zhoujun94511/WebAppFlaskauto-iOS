# go-ios 版本审计：继续使用 v1.0.207

审计日期：2026-10-11。结论：**暂不升级**。内置二进制保持 [go-ios v1.0.207](https://github.com/danielpaulus/go-ios/releases/tag/v1.0.207)，不更换为当时的最新版 v1.3.2。

本次只评估「其余代码和依赖不动，只替换 go-ios 二进制」。当前启动、WDA 和 iOS 27 HEVC 共存都是按 v1.0.207 验证过的，v1.3.2 没有补上这套链路缺的能力，反而会改掉已经写进代码的端口模型，并带上尚未关闭的 iOS 26.5 隧道问题。

## 现在钉住的是哪一份

本机实际跑起来的版本是 **v1.0.207**（`ios version` 输出 `{"version":"v1.0.207"}`）：

| 来源 | 结果 |
|---|---|
| `resources/executable/win/ios.exe` | v1.0.207，17,520,128 字节，文件时间 2026-04-08 |
| `resources/utils/go-ios-{win,mac,linux}.zip` | 解压后的 Windows 主程序体积与上面这份一致 |
| 发布日期 | v1.0.207 发布于 2026-04-08；v1.0.182 发布于 2025-07-16 |

选择顺序在 `ios/go_ios.py` 的 `GoIOS.binary()`：`IOS_GOIOS_BIN` → 默认内置包（`IOS_GOIOS_PREFER_SYSTEM=1` 时改为系统 PATH）→ 再解压 zip。通过条件只有 `ios version` 退出码为 0，**没有版本相等检查**。把更新的 `ios.exe` 放进同一路径会被直接用上。

`version()` 的示例字符串仍写着 `v1.0.182`。初始实现按那一版的习惯，给 `runwda`、syslog、`image auto` 带上 `ENABLE_GO_IOS_AGENT=user`，指望复用已经钉在 **28100** 的隧道。2026-09-23 的提交 `262d899` 改成适配 v1.0.207：这个版本在解析 `--tunnel-info-port` 之前就调用 `tunnel.RunAgent()`。环境变量一旦设置，它看到默认端口 **60105** 没有监听，就再拉起一条 userspace 隧道。28100 和 60105 同时对同一台手机做 lockdown，会话变成 EOF，随后 WDA 的 IDE 会话报 broken pipe。

因此当前启动方式是：

- `ios tunnel start --userspace --tunnel-info-port=28100`，不设置 `ENABLE_GO_IOS_AGENT`
- `runwda`、挂载镜像、syslog 只带同一个 `--tunnel-info-port`
- 回收时清掉 28100 和 60105 上的监听（设备隧道按 60106 起算）
- WDA 的 8100 / 9100 仍由 pymobiledevice3 `usbmux forward` 转发，不调用 go-ios 的 `forward` 或 `ios ui run`

## 和这份二进制绑在一起的组件

go-ios 只补 pymobiledevice3 在 Windows / iOS 17+ 上免管理员做不到的事。两边同时成立：

| 能力 | 谁做 | 钉在 v1.0.207 上的约定 |
|---|---|---|
| 用户态 RSD 隧道 + `runwda` | go-ios | 单一共享 agent，信息口 28100，不设置 `ENABLE_GO_IOS_AGENT` |
| WDA 8100 / 9100 转发 | pymobiledevice3 `usbmux forward` | 不走 go-ios 转发 |
| iOS 27+ HEVC | pymobiledevice3 **11.17.0** 自己的 `UserspaceRsdTunnel` | go-ios 隧道留在 go-ios 进程里，HEVC 再开第二条 |
| 开发者镜像 | 先 `pymobiledevice3 mounter auto-mount`，失败再 `ios image auto` | go-ios 退出码 0 仍可能挂载失败，代码改看错误文案 |
| 媒体目录 | pymobiledevice3 AFC | 这份 `fsync tree` 把嵌套文件名打在第 0 列，不能当路径 |
| 应用沙箱、安装卸载、无障碍、syslog | go-ios | `fsync` 的 `--dstPath` 是目录；`apps --list` 按空白分隔；`tunnel ls` 只认单独一行 JSON 数组 |

依赖锁定：`pymobiledevice3==11.17.0`，旁边还有 `developer-disk-image==0.3.0` 和 `developer_disk_image==0.2.0`。

已在 v1.0.207 上验证过的行为：iOS 26.5 拉起 WDA；iOS 27 上 HEVC 出帧的同时 WDA `/status` 和点击仍成功，usbmux 以及 28100、60105 保持监听。

## 上游实际写了什么

[CHANGELOG.md](https://github.com/danielpaulus/go-ios/blob/v1.3.2/CHANGELOG.md) 从 **1.0.217（2026-06-03）** 才开始记录。v1.0.182 到 v1.0.210 的 GitHub Release 正文是空的，**v1.0.207 也没有发布说明**。和本项目端口模型对得上的记录在 **1.2.0（2026-06-08）**，不是 207 这个 tag 自己。

| 记录 | 内容 | 对当前调用 |
|---|---|---|
| [#738](https://github.com/danielpaulus/go-ios/pull/738)（1.2.0） | 用户态监听端口改由该 agent 自己的 `--tunnel-info-port` 推算，不再用全局默认端口；可按设备 `tunnel stop` / `refresh` | 不传 `--udid` 时共享 agent 还在。60105/60106 不再是固定隧道口，现有回收会漏掉新端口 |
| [#748](https://github.com/danielpaulus/go-ios/pull/748)（1.2.0） | 用户态隧道改为 IPv6 组帧，iOS 18.2+ 使用 TLS-PSK | [issue #772](https://github.com/danielpaulus/go-ios/issues/772) 到 1.3.2 发布时仍开放：iOS 26.5 上 v1.0.218 和 v1.2.0 的隧道连上约 6 秒后断开，WDA IDE 会话超时。1.3.0–1.3.2 的 changelog 没有写这条已修复 |
| [#753](https://github.com/danielpaulus/go-ios/pull/753)（1.2.0） | 自动查找隧道只留给 RSD 命令 | 本项目本来就显式传 `--tunnel-info-port` |
| [#761](https://github.com/danielpaulus/go-ios/pull/761)（1.2.0） | 新命令 `ios ui run wda` 自己把设备 8100 转到本机 | 现有代码调用的是 `ios runwda`，changelog 没有写 `runwda` 开始自己转发 |
| 1.3.0 | REST API 默认要求 `GO_IOS_API_KEY` | 本项目用的是隧道信息口 28100，没有走 `/api/v1` |
| 1.0.217 / 1.3.1 | 开发者镜像离线缓存、新芯片 identity、挂载失败不再静默成功 | 连接时已经优先用 pymobiledevice3 挂载 |
| 1.3.1 | `fsync --app` 在容器被拒绝时改走文稿目录；syslog 解码中文 | 媒体目录已改走 AFC；中文 syslog 不决定连接和画面 |

`runwda` 的 `--bundleid` / `--testrunnerbundleid` / `--xctestconfig` / `--env`，以及 `tunnel start --userspace` 和默认信息口 28100，在 v1.3.2 的用法里都还在。所以不是命令名消失导致完全起不来，而是端口和 iOS 26.5 隧道行为已经和现有代码不一致。

## 为什么暂不升级

v1.3.2 相对 v1.0.207 的改进，要么已经有替代路径，要么不决定现有功能是否可用：

- 开发者镜像更可靠：连接时先走 pymobiledevice3，go-ios `image auto` 只是失败后的备选。
- App Store 沙箱 `fsync` 和中文 syslog：媒体列表已用 AFC；日志可读性不阻塞连接、控制和画面。
- 按信息口推算用户态端口：回收逻辑仍写死 60105。只换二进制，下次 `tunnel start` 可能清不掉残留监听。
- iOS 18.2+ 组帧：上游记录的是 iOS 26.5 隧道会被拆掉。v1.0.207 在这次改动之前，也是本仓库验证过 26.5 的那一版。
- iOS 27 HEVC 与 WDA 共存是在 28100/60105 这套口上测通的，没有和 pymobiledevice3 11.17.0 在 v1.3.2 的用户态传输上再测过。

因此保持 v1.0.207。不要把 v1.3.2 放进 `resources/executable/` 或打开 `IOS_GOIOS_PREFER_SYSTEM` 指向更新的 PATH 二进制。

以后只有在某台设备上 v1.0.207 确实做不到、而新版 changelog 写了对应修复时，再单独升级。升级时要改隧道端口回收，并重新验证 iOS 26.5 的 WDA，以及 iOS 27 上 HEVC 与 WDA 共存。
