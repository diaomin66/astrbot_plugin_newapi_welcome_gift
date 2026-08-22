# 架构与状态机

## 模块

- `main.py`：AstrBot 插件入口、生命周期、管理员命令、Page 路由和 QQ 官方机器人事件编排。
- `newapi_gift/client.py`：New API 管理接口、管理员身份、额度单位和审计日志兼容。
- `newapi_gift/database.py`：业务 SQLite、迁移、基线、资格、兑换锁、审计和 Page 聚合。
- `newapi_gift/safety_ledger.py`：独立永久领取锁账本及外部一致性副本。
- `newapi_gift/service.py`：领取资格校验、预占、发放和核对。
- `newapi_gift/qqofficial.py`：QQ 官方机器人群成员 OpenID 分页、双次稳定快照、群成员事件解析和按钮消息兼容。
- `newapi_gift/onebot.py`：历史数据库兼容工具和通用群基线指纹，不再作为运行时平台入口。
- `newapi_gift/backup.py`：在线备份、SHA-256、SQLite/外键/安全不变量校验与轮换。
- `newapi_gift/page_api.py`：只读统计、全量明细、递归脱敏和 CSV 导出。
- `pages/newapi-gift/`：AstrBot Dashboard Page。

## 启动顺序

1. 打开业务数据库，在写事务内读取并迁移 schema。
2. 打开独立永久锁账本。
3. 双向核对业务锁和永久锁；恢复较旧主库时从永久锁账本补回缺失锁。
4. 将遗留 `submitting` 转为 `uncertain`，禁止崩溃后自动重发。
5. 校验 New API PAT、可选旧版 `New-Api-User` 管理员 ID、管理员身份、额度单位和连接。
6. 首次站点初始化时连续完整分页读取用户列表，并原子提交历史 ID 基线。
7. 探活唯一 QQ 官方机器人实例，确定稳定的 AppID/平台身份。
8. 对所有白名单群调用成员列表接口读取两次稳定 OpenID 快照：优先使用当前服务的 `GET` 查询参数，
   仅在明确方法错误时兼容旧版 `POST`；两种方法均失败则不提交基线。
9. 订阅 `GROUP_MEMBER_EVENT (1<<24)`，只使用 `GROUP_MEMBER_ADD` 事件记录真实新人入群并发送欢迎。
10. 站点基线、群基线、安全不变量全部通过后才开放领取。

## 领取状态机

```mermaid
stateDiagram-v2
    [*] --> Validated: QQ、群资格、ID 与账号状态通过
    Validated --> Reserved: 事务内重新校验并预占 QQ 与 ID
    Reserved --> LedgerDurable: 业务主库和永久锁账本都已持久化
    Reserved --> Uncertain: 永久锁外部副本失败，远程请求不发送
    LedgerDurable --> Granted: HTTP 2xx 且 success=true
    LedgerDurable --> Uncertain: success=false / 5xx / 超时 / 断线 / 解析失败
    Uncertain --> Granted: 审计唯一匹配或人工确认已到账
    Uncertain --> ManualLocked: 人工标记未到账
```

`Reserved` 之后 QQ 与站点 ID 已永久占用。`Uncertain` 和 `ManualLocked` 均不会释放。

## 原子性边界

最终预占使用 `BEGIN IMMEDIATE`，在同一事务内重新校验：

- 当前站点和群配置代际未变化；
- 领取服务未处于站点/群切换锁定；
- 群成员基线完整；
- QQ 不是任一白名单群的安装时成员；
- QQ 的首次入群资格仍有效；
- New API ID 不在历史基线；
- QQ、站点 + ID 均未存在永久领取锁。

随后同事务写入 `redemptions`、`redemption_attempts` 和追加式审计。
额度请求前再同步独立永久锁账本及外部安全副本。

## 并发与切换

- 进程内锁减少重复工作，但安全边界依赖 SQLite 写锁和唯一约束。
- 官方机器人 `member_openid` 领取锁跨群、跨站点全局唯一。
- New API 数字 ID 按站点唯一。
- 官方 `GROUP_ADD_ROBOT` 触发群基线刷新；`GROUP_MSG_RECEIVE/REJECT` 记录群主动消息权限变化。
- 站点切换、群配置切换、最终预占和远程发放共享互斥屏障。
- 存在发放中记录时拒绝切换；切换开始后，新请求在事务内 fail closed。

## 数据库约束

- `uq_redemptions_qq_global(qq_id)`
- `uq_redemptions_site_user(site_key, newapi_user_id)`
- `uq_join_events_qq_global(qq_id)`
- `uq_challenges_qq_global(qq_id)`（仅保留旧数据库兼容和历史审计，不再创建新记录）
- 永久锁账本 `UNIQUE(qq_id)`
- 永久锁账本 `UNIQUE(site_key, newapi_user_id)`

启动时不仅检查索引名称，还验证唯一性、列顺序以及业务表和永久账本的一致性。

## 审计核对

自动确认 New API 管理日志必须同时满足：

- `type == 3`
- 操作者 `user_id` 等于 PAT 管理员 ID
- `admin_info.admin_id` 等于 PAT 管理员 ID
- `admin_info.auth_method == access_token`
- `op.action == user.quota_add`
- 目标用户 ID、额度和提交时间窗口匹配
- 额度显示模式为 USD 或 TOKENS

唯一匹配才自动确认为成功；无匹配或多匹配都保持 `uncertain`。
稳定关联优先保存 `request_id`，整数日志 ID 仅用于展示。
