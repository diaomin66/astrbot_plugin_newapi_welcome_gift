# 部署、核对、备份与恢复

## 上线前检查

1. New API 管理员 PAT 对应账号已启用并保持管理员权限；旧版站点同时记录该账号数字用户 ID。
2. 站点为 HTTPS，公网证书可正常校验。
3. AstrBot 已连接一个 QQ 官方机器人 WebSocket 或统一 Webhook 实例。
4. 先让机器人在目标群产生群事件，执行 `/新人礼管理 群列表` 或打开 Page 群目录，复制正确的 `group_openid`；传统数字 QQ 群号不能直接填入配置。
5. 机器人已加入所有白名单群，并在 QQ 开放平台启用群消息、群成员事件（`GROUP_MEMBER_EVENT`）；插件会调用：
   - `GET /v2/groups/{group_openid}/info`（群名、成员数和可返回的群号字段）
   - `GET /v2/groups/{group_openid}/members?start_index=0&limit=500`（当前白名单服务）
   - 旧版内邀服务兼容 `POST /v2/groups/{group_openid}/members`
   - `GROUP_ADD_ROBOT`
   - `GROUP_DEL_ROBOT`
   - `GROUP_MSG_RECEIVE`
   - `GROUP_MSG_REJECT`
   - `GROUP_MEMBER_ADD`
   - `GROUP_MEMBER_REMOVE`
6. `external_backup_dir` 位于独立磁盘、NAS 或同步目录，AstrBot 进程有写权限。
7. Page 只能从 AstrBot Dashboard 登录会话打开。

## 首次启动

1. 填写全部必需配置并重载插件。
2. 等待 New API 历史用户基线完成。
3. 等待所有白名单群的稳定成员快照完成。若成员列表接口返回“应用无接口访问权限”，领取会保持锁定；这是官方私域/白名单权限限制，不能用群人数或入群申请替代。
4. 执行：

   ```text
   /新人礼管理 状态
   ```

5. 确认：
   - New API 连接正常；
   - `quota_per_unit = 500000`；
   - PAT 管理员身份已读取；
   - 站点基线人数合理；
   - 群基线完成数等于配置群数；
   - 数据库和永久锁账本 Quick Check 为 `ok`；
   - 安全不变量全部为 0；
   - 外部永久锁副本健康。
6. 执行 `/新人礼管理 立即备份`。
7. 用一个尚未出现在群成员基线中的官方机器人 `member_openid` 和一个基线后新建的普通 New API 用户做完整领取测试。
8. 再次发送、换 ID、换群尝试，确认均被永久锁拒绝。

> QQ 官方机器人 API v2 已提供 `GROUP_MEMBER_ADD` / `GROUP_MEMBER_REMOVE` 事件。
> 插件使用 `GROUP_MEMBER_ADD` 的官方时间戳建立资格；若运行环境未订阅该 intent，领取保持关闭，
> 不会退回到普通发言推断入群时间。

## 群基线失败

Page“配置与健康”会显示群基线错误。检查：

- QQ 官方机器人客户端是否在线；
- 是否存在多个官方机器人实例造成歧义；
- 机器人是否在目标群；
- 成员列表两次强制刷新是否一致；
- `member_count` 是否与成员集合数量一致；
- 群 OpenID、机器人 AppID 或平台实例是否变化。

修复连接后重载插件。基线完整提交前领取始终关闭。

如果日志出现“群成员 API 调用失败：请求方法非法”，说明目标 QQ 应用没有开放当前成员列表接口，
或目标服务仍使用旧版方法。插件会先尝试当前 `GET` 查询参数，再仅在明确方法错误时尝试旧版 `POST`；
两种方法都失败时不会用群人数或入群申请列表冒充完整成员名单，领取继续保持全局锁定。请为应用申请群成员列表白名单权限，
然后重启 AstrBot 重新建立双次稳定基线。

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
