# New API 兼容依据

## 核对基准

- 仓库：`QuantumNous/new-api`
- 分支：`main`
- 提交：`8461e5339d483f3c0699fb009567be9cec25846d`
- 核对日期：2026-07-31

与先前核对的 `0f9f668c6076214680f87e89a88a426cb08228ad` 相比，本插件使用的
`model/user.go`、`controller/user.go`、`controller/misc.go` 和路由未变化；
`model/log.go` 只调整了普通用户日志字段保留，不影响管理员 `type=3` 审计匹配。

## 使用接口

| 接口 | 用途 | 关键要求 |
| --- | --- | --- |
| `GET /api/status` | 读取 `quota_per_unit` 和额度显示模式 | 首版只接受 `quota_per_unit=500000`。 |
| `GET /api/user/self` | 读取 PAT 所属管理员 | 必须是启用的管理员账号。 |
| `GET /api/user/?p=N&page_size=100&sort_by=id&sort_order=asc` | 完整用户基线 | `total` 必须存在；完整页数和唯一 ID 数必须一致。 |
| `GET /api/user/:id` | 领取用户详情校验 | 返回 ID 必须一致，只允许 `role=1,status=1`，并检查账号创建时间晚于站点基线。 |
| `POST /api/user/manage` | 增量增加 quota | 固定使用 `action=add_quota,mode=add`，不覆盖原额度。 |
| `GET /api/log/?type=3` | 不确定结果核对 | 严格匹配操作者、认证方式、目标、额度、时间和 request ID。 |

管理员 PAT 使用：

```http
Authorization: Bearer <管理员PAT>
```

普通中转 `sk-` 密钥不接受。

官方 2026-07-31 最新主线已经不再要求 `New-Api-User`。部分旧版或保留旧鉴权中间件的
分支仍要求同时发送：

```http
Authorization: Bearer <管理员PAT>
New-Api-User: <PAT所属管理员数字ID>
```

插件配置 `newapi_admin_user_id` 为可选项：最新版站点留空；返回
`Unauthorized, New-Api-User header not provided` 的站点必须填写。插件读取
`/api/user/self` 后还会校验响应 ID 与配置 ID 一致，防止 PAT 和用户 ID 错配。

## 额度请求

```json
{
  "id": 123,
  "action": "add_quota",
  "mode": "add",
  "value": 2500000
}
```

配置金额使用 `Decimal` 精确换算：

```text
quota = gift_amount × 500000
```

换算结果必须是正整数且不超过 SQLite int64。

## 为什么 success:false 仍永久锁定

官方额度增加路径可能在数据库结果返回前更新缓存；因此 `success:false` 不能证明所有层面均未生效。
插件只把 `HTTP 2xx + success:true` 视为成功，其余结果统一进入 `uncertain` 并永久锁定。

## 审计匹配

自动确认必须同时满足：

- 日志 `type=3`
- 顶层 `user_id` 为 PAT 管理员
- `other.admin_info.admin_id` 为 PAT 管理员
- `other.admin_info.auth_method=access_token`
- `other.op.action=user.quota_add`
- `params.target_user_id` 为目标用户
- 额度与本次请求一致
- 时间在提交窗口内
- 显示模式为 USD 或 TOKENS

ClickHouse 模式下整数日志 ID 可能不稳定，因此持久关联使用 `request_id`。

## 兼容失败策略

出现以下情况时停止发放，不降级为覆盖额度：

- 缺少 `add_quota`
- `quota_per_unit` 缺失、非法或不等于 500000
- 用户分页缺少可靠 `total`
- 管理员身份无法验证
- 用户详情结构不符
- 审计显示模式为 CNY / CUSTOM

上游升级后应先重新核对这些接口和字段，再发布兼容版本。
