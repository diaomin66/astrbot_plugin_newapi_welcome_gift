# 部署、核对、备份与恢复

## 上线前检查

1. New API 管理员 PAT 对应账号已启用并保持管理员权限；旧版站点同时记录该账号数字用户 ID。
2. 站点为 HTTPS，公网证书可正常校验。
3. AstrBot 已连接一个 QQ 官方机器人 WebSocket 或统一 Webhook 实例。
4. 机器人已加入所有白名单群，并在 QQ 开放平台启用群消息、群成员事件（`GROUP_AND_C2C_EVENT`、`GROUP_MEMBER_EVENT`）；插件监听：
   - `GROUP_ADD_ROBOT`
   - `GROUP_DEL_ROBOT`
   - `GROUP_MSG_RECEIVE`
   - `GROUP_MSG_REJECT`
   - `GROUP_MEMBER_ADD`
   - `GROUP_MEMBER_REMOVE`
5. `external_backup_dir` 位于独立磁盘、NAS 或同步目录，AstrBot 进程有写权限。
6. Page 只能从 AstrBot Dashboard 登录会话打开。

## 首次启动

1. 填写全部必需配置并重载插件。
2. 等待 New API 历史用户基线完成。
3. 在 Page“官方机器人群发现”确认群 OpenID，填入白名单后重载插件。
4. 执行：

   ```text
   /新人礼管理 状态
   ```

5. 确认：
   - New API 连接正常；
   - `quota_per_unit = 500000`；
   - PAT 管理员身份已读取；
   - 站点基线人数合理；
   - 群激活数等于配置群数；
   - 数据库和永久锁账本 Quick Check 为 `ok`；
   - 安全不变量全部为 0；
   - 外部永久锁副本健康。
6. 执行 `/新人礼管理 立即备份`。
7. 用一个在激活时间之后收到 `GROUP_MEMBER_ADD` 的官方机器人 `member_openid` 和一个基线后新建的普通 New API 用户做完整领取测试。
8. 再次发送、换 ID、换群尝试，确认均被永久锁拒绝。

> QQ 官方机器人 API v2 已提供 `GROUP_MEMBER_ADD` / `GROUP_MEMBER_REMOVE` 事件。
> 插件使用 `GROUP_MEMBER_ADD` 的官方时间戳建立资格；若运行环境未订阅该 intent，领取保持关闭，
> 不会退回到普通发言推断入群时间。

## 群 OpenID 未发现或未激活

Page“配置与健康”会显示群激活状态。检查：

- QQ 官方机器人客户端是否在线；
- 是否存在多个官方机器人实例造成歧义；
- 机器人是否在目标群并产生过群消息或群成员事件；
- Page“官方机器人群发现”是否出现目标 `group_openid`；
- 配置中的 OpenID 是否与 Page 记录完全一致；
- 群 OpenID、机器人 AppID 或平台实例是否变化。

修复连接、确认 intent 后重载插件。插件不会调用群成员列表接口；群激活从保存配置后的时间开始。

## Markdown 欢迎模板

`welcome_template` 会作为 QQ 官方 Markdown 群消息发送。例如：

```markdown
{at} **欢迎加入！**

请在 **{deadline_days} 天内**点击按钮，或发送 `{keyword} <New API ID>`。

- 站点：[{site_url}]({site_url})
- 账号昵称：{nickname}
```

可使用标题、加粗、代码、列表和链接等官方支持的 Markdown；插件会把普通换行转换为硬换行，普通花括号不会被当作占位符处理。模板中的 `@我` 或 `@机器人` 会自动移除，因为 `{at}` 已经会生成真实官方 @。

## 待核对记录

```text
/新人礼管理 待核对
/新人礼管理 核对 <记录ID> 已到账
/新人礼管理 核对 <记录ID> 未到账
```

核对时同时查看：

- New API 用户额度变化；
- New API `type=3` 管理日志；
- 操作者是否为 PAT 管理员；
- `auth_method=access_token`；
- `user.quota_add`、目标 ID、额度和时间是否一致；
- `request_id` 是否唯一。

“未到账”不会解除 QQ 或 ID。无法证明远程操作没有生效时，不得重新发放。

### `New-Api-User header not provided`

官方最新版只需要管理员 PAT；出现该错误说明目标站点仍使用旧版或旧鉴权分支。
在插件配置中填写 `newapi_admin_user_id`，值为该 PAT 所属管理员账号的数字 ID，
然后重载插件。不要填写领取用户的 ID，也不要填写成员 OpenID。

## 备份策略

- `daily`：每天生成；本地保留最近 30 个完整且校验成功的日备。
- `monthly`：每月首个校验成功的月备永久保留。
- `manual`：管理员立即备份。
- `pre-site-switch`：站点切换前备份。
- 每个 `.db` 配套 `.sha256`。
- 外部目录恢复可用后，后续任务补传缺失副本。

Page“备份记录”展示路径、SHA-256、SQLite 完整性、外键和业务校验结果。

## 恢复业务主库

1. 停止 AstrBot，避免写入。
2. **保留并另行备份**：
   - `newapi_gift_permanent_locks.db`
   - 对应 `-wal` / `-shm`（如存在）
   - 外部 `safety/newapi-gift-permanent-lock-ledger.db`
3. 校验目标业务备份 `.sha256`。
4. 将目标快照恢复为 `newapi_gift.db`。
5. 删除旧业务库遗留的 `newapi_gift.db-wal` 和 `newapi_gift.db-shm`。
6. 启动 AstrBot。
7. 启动阶段会从永久锁账本补回旧主库缺失的领取锁。
8. 打开 Page，确认：
   - 永久锁账本 Quick Check 为 `ok`；
   - 业务主库永久锁数量与账本一致；
   - 安全不变量为 0；
   - 已领取 QQ 和 ID 仍然不可领取。

**禁止只恢复旧业务主库并删除永久锁账本。**

## 恢复永久锁账本

仅在本地永久锁账本损坏时执行：

1. 停止 AstrBot。
2. 校验外部 `safety/newapi-gift-permanent-lock-ledger.db.sha256`。
3. 将外部账本恢复为本地 `newapi_gift_permanent_locks.db`。
4. 启动 AstrBot并检查 Page 健康状态。

若本地和外部账本都丢失，不能仅凭较旧业务快照证明没有漏锁；应保持领取关闭并人工审计
New API 管理日志。

## 切换站点

```text
/新人礼管理 切换站点并重建基线 <确认词>
```

流程会：

1. 锁定新领取；
2. 拒绝存在发放中记录时切换；
3. 创建切换前备份；
4. 校验新站点 PAT、管理员身份和额度单位；
5. 完整采集新站点历史用户基线；
6. 原子切换活动站点；
7. 保留旧站点基线、发放历史和所有永久锁。

URL 会规范化默认端口、尾点、IDNA 和尾部斜杠，避免同一站点别名绕过。

## 插件升级或卸载

- 插件代码和运行数据分离；删除插件代码不会删除 AstrBot `plugin_data`。
- 升级前执行手动备份。
- 卸载前同时保存业务库、永久锁账本、外部安全副本和 SHA-256 文件。
- 重载或卸载时插件会关闭 HTTP 客户端、SQLite 连接和备份任务。
