# AstrBot New API 新人礼

面向 AstrBot 4.26.8+、QQ 官方机器人 API v2（WebSocket 或统一 Webhook）和单个
New API 站点的一次性新人额度插件。

## 核心能力

- 首次配置 New API 管理员 PAT 后，完整分页采集站点已有用户 ID，整批成功后才开放领取。
- 通过 QQ 官方机器人群事件自动发现群 OpenID；Page 的“官方机器人群发现”可查看群名称、OpenID 和最近事件，复制后填入白名单。
- 保存白名单后只从该群激活时间开始计算资格，不调用受白名单限制的群成员列表接口，也不会把已有群成员批量写入禁领基线。
- 使用官方 `GROUP_AND_C2C_EVENT` 接收群消息，并使用 `GROUP_MEMBER_EVENT` 的 `GROUP_MEMBER_ADD` 记录真实入群时间；`GROUP_MEMBER_REMOVE`、机器人进退群、
  群主动消息开关事件均写入审计。成员事件订阅失败时领取保持关闭。
- 使用官方群消息 API 的官方 Markdown 消息和 `<qqbot-at-user id="member_openid" />` 真实 @ 欢迎，并附带“领取新人礼”按钮。
  欢迎模板支持标题、加粗、代码、列表和链接等 Markdown；用户点击后仍须发送纯数字 New API ID。
- 用户发送一次 `@机器人 新人礼 <New API数字ID>`；后台校验成员 OpenID 资格、ID 基线、账号状态和永久唯一约束后直接发放。
- 单成员 OpenID 在插件全局永久只能建立一个领取锁；单站点 + New API ID 永久只能建立一个领取锁。
- 额度请求一旦发出，除 `HTTP 2xx + success:true` 外全部进入待核对并永久锁定，绝不自动重发。
- 业务主库之外维护独立永久锁账本，恢复较旧主库时自动补回领取锁。
- 提供 AstrBot Page：总览、趋势、群分布、健康状态、全部明细和 CSV 导出。

## 安全边界

1. **单成员 OpenID 永久一次**：SQLite 全局唯一约束和独立锁账本双重保护。
2. **单 ID 永久一次**：同一站点内 `(site_key, newapi_user_id)` 唯一。
3. **事件资格**：只有激活时间之后收到 `GROUP_MEMBER_ADD` 的成员才会写入新人资格；未被事件记录的历史成员不能领取。
4. **资格时间不可续期**：同一成员 OpenID 只保留首次有效入群资格，重复或跨群入群不会延长截止时间。
5. **平台 fail closed**：New API 历史 ID 基线、官方机器人平台实例和群激活状态异常时关闭领取；群成员列表接口失败不会再锁死全局。
6. **不确定结果不重试**：`success:false`、HTTP 5xx、超时、断线、解析失败均永久进入 `uncertain`。
7. **敏感信息脱敏**：PAT、Authorization、token、secret、cookie 和升级前遗留验证码不会进入 Page、群消息或业务备份。
8. **公网 TLS 强制校验**：公网 HTTPS 站点不能关闭证书校验，公网 HTTP 被拒绝。

> 当前领取流程不再要求修改 New API 显示名，也不进行账号归属的二次证明。
> 插件只能确认成员 OpenID 有资格且目标 ID 合格、未领取；提交别人的新 ID 会把额度发到对方账号，
> 同时永久占用该成员 OpenID 和该 ID 的领取资格。

安全保证的详细范围见 [docs/security.md](docs/security.md)。

## 兼容范围

- AstrBot：`>=4.26.8,<5`
- QQ：官方机器人 API v2，AstrBot `qq_official` 或 `qq_official_webhook`
- Python：`>=3.12`
- New API：以 2026-07-31 官方主线
  `8461e5339d483f3c0699fb009567be9cec25846d` 为兼容基准
- 站点必须返回 `/api/status.data.quota_per_unit == 500000`
- 自动审计核对仅支持 USD / TOKENS 显示模式

接口依据见 [docs/newapi-compatibility.md](docs/newapi-compatibility.md)。

QQ 官方群成员事件参考：[GROUP_MEMBER_ADD](https://bot.q.qq.com/wiki/develop/api-v2/autogen/event/group_member_add.html)、
[GROUP_MEMBER_REMOVE](https://bot.q.qq.com/wiki/develop/api-v2/autogen/event/group_member_remove.html)。

## 安装

1. 将本仓库目录放入 AstrBot 插件目录。
2. 安装依赖：

   ```bash
   pip install -r requirements.txt
   ```

3. 在 AstrBot WebUI 配置插件。
4. 重载或重启 AstrBot。
5. 使用 `/新人礼管理 状态` 检查站点基线、群激活状态、数据库和备份状态。

## 配置

| 配置项 | 说明 |
| --- | --- |
| `newapi_base_url` | New API 根地址；自动去除 `/api`，规范化 IDNA、默认端口和尾部斜杠。 |
| `newapi_admin_pat` | 管理员系统访问令牌；拒绝普通 `sk-` 中转密钥。 |
| `newapi_admin_user_id` | 可选。仅旧版或旧鉴权分支需要；出现 `New-Api-User header not provided` 时填写 PAT 所属管理员的数字用户 ID。 |
| `gift_amount` | 十进制美元等值金额；按 `500000 quota / 单位` 精确换算。 |
| `enabled_group_ids` | QQ 官方机器人 `group_openid` 白名单，不是传统 QQ 群号；可从 Page“官方机器人群发现”复制。新增群从保存后的激活时间开始记录入群事件。 |
| `claim_keyword` | 领取关键词，默认“新人礼”。 |
| `claim_window_days` | 入群后领取期限，默认 7 天。 |
| `welcome_template` | QQ 官方 Markdown 欢迎模板，支持标题、加粗、代码、列表、链接，以及 `{at}`、`{nickname}`、`{keyword}`、`{deadline_days}`、`{site_url}`、`{gift_amount}` 占位符；插件会自动保留换行，并移除多余的 `@我`/`@机器人`。 |
| `external_backup_dir` | 外部备份与永久锁安全副本目录。 |
| `backup_time` | 每日备份的服务器本地时间，默认 `03:00`。 |
| `tls_verify` | TLS 证书校验，默认开启。 |

## 用户领取

```text
@机器人 新人礼 <New API数字ID>
```

点击欢迎消息中的按钮会提示领取格式；用户仍需发送一次包含纯数字 ID 的命令。后台完成全部资格与安全检查后预占 QQ 和 New API ID，再调用
New API 增量额度接口。

仅允许：

- `role=1` 的普通用户；
- `status=1` 的启用用户；
- 返回 ID 与请求 ID 一致；
- ID 不在历史基线、不在永久锁账本、未被其他 QQ 占用；
- 成员 OpenID 必须存在于激活时间之后收到的 `GROUP_MEMBER_ADD` 记录，且仍在首次入群领取期限内。

## 管理命令

```text
/新人礼管理 状态
/新人礼管理 群列表
/新人礼管理 立即备份
/新人礼管理 待核对
/新人礼管理 核对 <记录ID> 已到账
/新人礼管理 核对 <记录ID> 未到账
/新人礼管理 切换站点并重建基线 <确认词>
```

“未到账”只会标记为 `manual_not_received_locked`，**不会释放 QQ 或 New API ID**。
因为额度请求没有客户端幂等键，无法证明绝对未到账时，安全策略必须保持永久锁定。

## Page 数据中心

Page 仅允许 AstrBot Dashboard 会话访问，Open API Key 会被拒绝，所有响应带
`Cache-Control: no-store`。页面只提供只读 GET 接口。

可查看和导出以下全量数据：

1. 发放明细
2. 独立永久锁账本
3. 新人资格
4. 官方机器人群发现
5. 旧版群基线状态与初始成员记录（仅兼容历史数据库）
6. New API 历史基线
7. 升级前历史验证记录（仅兼容旧数据库，不返回验证码）
8. 追加式审计事件
9. 备份记录与文件校验
10. 站点档案
11. 基线解锁记录

CSV 单次最多导出 50,000 行，并防护 Excel 公式注入。详见
[docs/page.md](docs/page.md)。

## 数据与备份

运行数据存放在 AstrBot 的 `plugin_data` 目录，不在插件代码目录：

- `newapi_gift.db`：业务主库；
- `newapi_gift_permanent_locks.db`：独立永久锁账本；
- `backups/`：一致性快照和 SHA-256 文件；
- 外部目录 `safety/`：永久锁账本外部副本。

每日备份使用 SQLite 在线备份 API，执行完整性、外键和业务安全不变量检查。
本地保留最近 30 个有效日备，外部目录保留日备，并永久保留每月首个校验成功的月备。

恢复流程见 [docs/operations.md](docs/operations.md)。

## 开发验证

```powershell
python -m pytest -q
python -m ruff check .
node --check pages\newapi-gift\app.js
python -m py_compile main.py newapi_gift\*.py
python -m json.tool _conf_schema.json
git diff --check
```

## 文档

- [架构与状态机](docs/architecture.md)
- [安全模型](docs/security.md)
- [部署、核对、备份与恢复](docs/operations.md)
- [Page 数据中心](docs/page.md)
- [New API 接口兼容依据](docs/newapi-compatibility.md)
