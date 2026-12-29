# Codex 通知助手 1.0.0

> **本项目是 vibeCode 产物。** 已完成离线回归测试，尚未使用真实 QQ 账号和线上数据源联调。

作者 [AnnaKutou](https://github.com/AnnaKutou) · [项目主页](https://github.com/AnnaKutou/astrbot_plugin_codex_notifier) · [反馈问题](https://github.com/AnnaKutou/astrbot_plugin_codex_notifier/issues)

本插件采用 [GNU Affero General Public License 第 3 版](LICENSE)（`AGPL-3.0-only`）。Copyright © 2026 AnnaKutou。

若修改插件并通过网络向用户提供交互服务，请按协议第 13 条向这些用户显著提供免费获取该修改版对应源码的途径。请同步更新 `/codex` 帮助和管理页中的源码链接，指向实际运行版本。数据来自 [Codex Reset](https://codex-reset.com/)，使用时请遵守[上游署名和请求标识要求](https://codex-reset.com/developers)。

适用于 AstrBot 4.30 系列的 aiocqhttp 平台和 QQ OneBot v11。离线验证环境为 AstrBot 4.30.5、Python 3.12 和 aiocqhttp 1.4.4。

## 安装与启用

1. 在 AstrBot 插件管理中上传 ZIP。升级前先停用插件，备份插件配置及插件数据目录中的 astrbot_plugin_codex_notifier 文件夹，包含 SQLite 数据库及其附属文件。
2. 「项目联系方式」默认使用本插件的 GitHub 仓库地址，无需手填。可改为有效的项目网址或联系邮箱。该信息随每次上游请求的 User-Agent 发往 codex-reset.com，请勿填入密钥。留空时不会请求数据。
3. 在「运维与日志」选择已列入 AstrBot 管理员的 QQ 好友会话。留空时仅记录日志。保存配置并重载，在独立插件页查看运行概览。管理页默认仅主面板账号可用，额外授权的账号有权管理全部会话。
4. 群主、群管理员或 AstrBot 管理员在目标群发送 `/codex 开启`。每个群初始关闭，开启后即使没有个人订阅也会发群公告。测试发送会真实投递到页面确认的目标，即使该群关闭。
5. 首次成功获取各类数据建立基线。默认每轮 300 秒，全站请求至少间隔 60 秒。日报默认北京时间 08:00，错过不补。重启后默认回看 6 小时，只处理可验证且符合订阅生效时间的消息。

## 从改名前的开发版迁移

首次安装可跳过。本次修改了插件标识，AstrBot 会分别加载新旧插件。请先停用旧版，避免重复响应和推送。如需保留设置和订阅，在首次启用新版前停止 AstrBot，备份以下文件及目录，再按新名称复制。

- 将 `data/config/astrbot_plugin_codex_reset_config.json` 复制为 `data/config/astrbot_plugin_codex_notifier_config.json`。若旧配置的项目联系方式为空或指向旧仓库，请改为上面的项目主页地址。
- 将 `data/plugin_data/astrbot_plugin_codex_reset/` 整个目录复制为 `data/plugin_data/astrbot_plugin_codex_notifier/`，保留数据库及其附属文件。

若新路径已有数据，请先备份并核对，勿直接覆盖。启动后只启用新版，检查订阅、群开关和管理页授权。

## 常用指令

唤醒前缀跟随 AstrBot 设置。编号 01 全局重置、02 预告、03 Banked Reset、04 提升与补偿、05 暗示、06 日报、08 故障与恢复。

- `/codex 订阅` 在群内首次默认订阅 01、03、04 的个人 @，好友私聊仅显示菜单。
- `/codex 订阅 02 05` 增加项目，`/codex 订阅状态` 查看当前选择，`/codex 重置订阅` 恢复群内默认组合。
- `/codex 退订 全部` 仅取消当前会话的个人提醒。群管理用 `/codex 关闭` 暂停整个群，保留成员选择。
- `/codex 预测`、`/codex 历史`、`/codex 最新`、`/codex 状态` 按需查询。
- 群管理可使用 `/codex 配置`、`/codex 列表`、`/codex 移除 QQ号`。

## 数据与限制

订阅、会话标识、检查点、队列、模板和日志保存在本地插件数据目录。模板导出仅包含正文，避免在正文中写入私人信息。默认使用站点译文或原文，手动启用 llm 模式后，缺少译文时会把公告原文交给所选模型。

01、02、05 使用 forecast，03、04 使用 feed，08 使用 status。仅依据结构化证据分类，可能漏掉短暂状态或缺少标记的公告。08 不表示插件自身网络故障。发送结果未知时请先检查 QQ 消息与推送记录，避免重复提醒。
