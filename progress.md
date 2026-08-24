## 2026-07-31 - Task: 实现并安全加固 AstrBot New API 新人礼插件及完整数据 Page

### What was done

- 完成 AstrBot 4.26.8 / QQ OneBot v11 新人礼完整流程：New API 历史用户基线、白名单群初始成员永久禁领、实时入群欢迎、显示名验证码、额度增量发放和管理员核对。
- 建立单 QQ 全局永久一次、单站点 + New API ID 永久一次的数据库约束，并增加独立永久锁账本和外部安全副本，恢复旧业务快照时自动补回领取锁。
- 将所有已发送额度请求的非确定成功结果永久锁为 `uncertain`，人工“未到账”也不释放 QQ 或 ID。
- 完成群成员稳定快照、机器人 QQ 绑定、notice 新鲜度验证、站点/群切换互斥、事务内最终复核、敏感信息脱敏和备份恢复安全检查。
- 完成只读 AstrBot Page：总览、趋势、群分布、配置健康、备份文件校验，以及发放、永久锁、资格、群基线、初始成员、New API 基线、验证、审计、备份、站点共 10 类全量明细和 CSV 导出。
- 修复 README、配置 Schema 和全部正式文档的中文编码，新增 UTF-8/乱码回归测试；删除临时 Page mock 和 AstrBot 导入产生的无关运行文件。
- 将 New API 兼容基准更新到 2026-07-31 官方 `main` 提交 `8461e5339d483f3c0699fb009567be9cec25846d`，核对本插件使用的用户、额度、状态和审计接口未发生不兼容变化。

### Testing

- `python -m pytest -q`：106 项测试全部通过。
- `python -m ruff check .`：通过。
- `node --check pages\newapi-gift\app.js`：通过。
- `python -m py_compile main.py newapi_gift\*.py`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- `git diff --check`：通过。
- 双独立 SQLite 连接、40 路并发预占测试连续执行 20 轮：全部通过，每轮仅一个预占成功。
- 使用本机 AstrBot 4.26.8 虚拟环境真实导入插件：通过；`json_response(headers=...)`、`request.username`、`filter.on_platform_loaded()` 均存在。
- 使用真实 AstrBot API 实例化插件并注册 Page：成功注册 `page/overview`、`page/table`、`page/export` 三个只读 GET 路由。
- `git ls-remote` 核对 New API 官方 `main` 当前提交，并比较关键接口文件：用户、额度、状态和路由无变化；审计文件变化不影响管理员日志匹配。
- `tests/test_text_encoding.py`：全部正式文本可按 UTF-8 严格读取，不含 Unicode 替换字符或连续未知问号占位。

### Notes

- `.gitignore`：忽略 Python/测试缓存、临时 Page 文件、AstrBot 相对运行数据和 SQLite 运行文件。
- `LICENSE`：项目 MIT 许可证。
- `README.md`：完整安装、配置、领取、安全、Page、备份和开发说明，中文 UTF-8 重写。
- `_conf_schema.json`：AstrBot 配置 Schema、中文提示和安全限制。
- `main.py`：插件入口、生命周期、OneBot 事件、群成员基线、管理员命令和 Page 路由。
- `metadata.yaml`：插件名称、版本、兼容范围和 GitHub 仓库地址。
- `pyproject.toml`：Python 包、依赖、pytest 和 Ruff 配置。
- `requirements.txt`：运行依赖清单。
- `docs/architecture.md`：模块、启动顺序、状态机、原子性、并发和审计架构。
- `docs/newapi-compatibility.md`：New API 最新主线接口、额度和审计兼容依据。
- `docs/operations.md`：部署、群基线故障、待核对、备份恢复和站点切换操作手册。
- `docs/page.md`：Page 访问控制、统计口径、10 类数据集、筛选和 CSV 安全说明。
- `docs/security.md`：威胁边界、永久锁、入群真实性、敏感信息和灾难恢复安全模型。
- `newapi_gift/__init__.py`：插件业务包入口。
- `newapi_gift/backup.py`：SQLite 在线备份、校验、轮换、月备修复和外部补传。
- `newapi_gift/client.py`：New API 管理员 PAT 客户端、稳定分页、用户查询、额度增量和审计日志。
- `newapi_gift/config.py`：站点 URL、Decimal 金额、群白名单、TLS 和备份配置校验。
- `newapi_gift/database.py`：Schema v4、迁移、基线、资格、永久预占、审计、健康统计和 Page 查询。
- `newapi_gift/errors.py`：业务、配置、New API、群基线、备份和安全账本异常类型。
- `newapi_gift/messages.py`：真实 At 命令解析、数字 ID 边界和欢迎模板渲染。
- `newapi_gift/onebot.py`：机器人身份探活、双次稳定群成员快照和群配置指纹。
- `newapi_gift/page_api.py`：Dashboard 统计、10 类明细、递归脱敏、备份清单和 CSV 导出。
- `newapi_gift/safety_ledger.py`：独立永久锁账本、外部副本、健康状态和 Page 分页筛选。
- `newapi_gift/security.py`：凭据/验证码脱敏、Dashboard 会话判断和 notice 时间校验。
- `newapi_gift/service.py`：初始化、领取、显示名验证、发放、不确定结果和人工/自动核对状态机。
- `pages/newapi-gift/index.html`：完整数据总账 Page 结构、10 类导航和筛选控件。
- `pages/newapi-gift/app.js`：Page 数据请求、图表、表格、永久锁明细、导出、主题和交互逻辑。
- `pages/newapi-gift/style.css`：桌面/移动端、亮暗主题、表格、图表、健康卡片和对话框样式。
- `tests/conftest.py`：测试配置、临时数据库和群基线夹具。
- `tests/test_backup.py`：备份、保留、损坏月备、外部补传和业务不变量测试。
- `tests/test_client.py`：New API 分页、身份、额度、审计和不确定结果测试。
- `tests/test_config.py`：URL、TLS、金额、SQLite int64 和群配置测试。
- `tests/test_database.py`：基线、资格、验证、并发预占和永久锁测试。
- `tests/test_messages.py`：真实 At、格式噪声、ID 边界和欢迎模板测试。
- `tests/test_onebot.py`：群成员稳定快照、机器人身份、人数和超时测试。
- `tests/test_page_api.py`：Page 总览、全部数据集、永久锁筛选、CSV 和脱敏测试。
- `tests/test_page_frontend.py`：Page Bridge、只读 API、10 类导航和前端安全测试。
- `tests/test_security_final.py`：URL 别名、机器人切换、旧备份、切换竞态、Page 鉴权和敏感信息最终测试。
- `tests/test_security_hardening.py`：初始成员、跨群续期、双连接并发、重启恢复和迁移对抗测试。
- `tests/test_service.py`：完整领取、资格、并发、远程异常和审计核对测试。
- `tests/test_text_encoding.py`：全仓 UTF-8 和用户可见中文乱码回归测试。
- `tests/__init__.py`：测试包标识。
- `progress.md`：按规范追加本轮实现、验证、文件清单和回滚信息。
- 回滚点：GitHub 发布后执行 `git revert <本任务提交哈希>` 可完整回退本轮；如需只回退 Page 永久锁数据集，可还原 `newapi_gift/safety_ledger.py`、`newapi_gift/database.py`、`newapi_gift/page_api.py`、`pages/newapi-gift/` 和对应 Page 测试。

## 2026-07-31 - Task: 修复 AstrBot 包加载时找不到 newapi_gift

### What was done

- 复现 AstrBot 4.26.8 以 `data.plugins.astrbot_plugin_newapi_welcome_gift.main` 命名空间包加载插件时，入口的顶层绝对导入无法找到 `newapi_gift`。
- 插件作为 AstrBot 包加载时改用 `.newapi_gift` 相对导入；直接从源码目录执行或本地开发测试时继续兼容 `newapi_gift` 绝对导入。
- 新增独立子进程回归测试，在不把插件目录加入 `sys.path` 的情况下模拟 AstrBot 命名空间包加载，防止再次出现同类问题。
- 插件版本从 `1.0.0` 升级到 `1.0.1`，便于 AstrBot 识别本次修复版本。

### Testing

- 修复前真实 AstrBot 包导入稳定复现：`ModuleNotFoundError: No module named 'newapi_gift'`。
- `python -m pytest tests\test_plugin_import.py -q`：修复前失败，修复后通过。
- `python -m pytest -q`：107 项测试全部通过。
- `python -m ruff check .`：通过。
- `node --check pages\newapi-gift\app.js`：通过。
- `python -m py_compile main.py newapi_gift\*.py`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- 使用本机 AstrBot 4.26.8 虚拟环境，按 `data.plugins.<插件名>.main` 的真实命名空间路径导入：通过，版本为 `1.0.1`。
- 本地源码直接 `import main`：通过；Page 响应头、Dashboard 请求对象和 `on_platform_loaded` 钩子仍兼容。

### Notes

- `main.py`：根据 `__package__` 选择 AstrBot 包相对导入或本地源码绝对导入，并更新插件版本。
- `metadata.yaml`：版本更新为 `v1.0.1`。
- `pyproject.toml`：项目版本更新为 `1.0.1`。
- `tests/test_plugin_import.py`：新增 AstrBot 命名空间包加载回归测试。
- `progress.md`：追加本次根因、修复和验证记录。
- 回滚方式：执行 `git revert <本次修复提交哈希>`；若仅临时回退导入逻辑，可还原 `main.py`、`metadata.yaml`、`pyproject.toml` 并删除 `tests/test_plugin_import.py`。

## 2026-07-31 - Task: 兼容旧版 New API 的 New-Api-User 鉴权头

### What was done

- 核对官方 New API `main` 当前提交 `8461e5339d483f3c0699fb009567be9cec25846d` 的认证文档：最新主线已不再要求 `New-Api-User`。
- 根据实际错误 `Unauthorized, New-Api-User header not provided` 判定目标站点是旧版或保留旧鉴权中间件的分支。
- 新增可选配置 `newapi_admin_user_id`；配置后所有 New API 请求自动发送 `New-Api-User: <管理员数字ID>`。
- `/api/user/self` 返回的实际管理员 ID 必须与配置值一致，否则拒绝启动，防止 PAT 与用户 ID 错配。
- 未配置该字段且上游返回旧鉴权错误时，插件给出明确中文提示，不再只显示英文上游异常。
- Page 配置健康页展示该非敏感管理员用户 ID；PAT 仍不展示。
- 版本升级为 `v1.0.2`。

### Testing

- `python -m pytest tests\test_config.py tests\test_client.py tests\test_page_api.py tests\test_page_frontend.py tests\test_plugin_import.py -q`：44 项通过。
- `python -m pytest -q`：全量回归通过。
- 覆盖旧版请求头发送、缺失请求头提示、管理员 ID 不匹配拒绝、可选配置合法性。
- `python -m ruff check .`：通过。
- `node --check pages\newapi-gift\app.js`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- 使用真实 AstrBot 4.26.8 命名空间包路径导入插件：通过。

### Notes

- `newapi_gift/config.py`：解析可选旧版管理员用户 ID并限制 SQLite int64 范围。
- `newapi_gift/client.py`：发送 `New-Api-User`、校验 PAT 所属 ID并转换旧版错误提示。
- `main.py`：将旧版管理员用户 ID传入 New API 客户端并升级插件版本。
- `newapi_gift/page_api.py`：返回非敏感管理员用户 ID供健康页展示。
- `_conf_schema.json`：新增 `newapi_admin_user_id` 配置及中文说明。
- `pages/newapi-gift/app.js`：健康页展示兼容配置状态。
- `README.md`：补充旧版鉴权配置说明。
- `docs/architecture.md`：补充启动阶段旧版 ID校验。
- `docs/newapi-compatibility.md`：补充最新主线与旧版鉴权差异。
- `docs/operations.md`：补充 `New-Api-User header not provided` 故障处理。
- `docs/page.md`：补充管理员用户 ID展示说明。
- `docs/security.md`：补充 PAT 与旧版管理员 ID一致性约束。
- `tests/test_config.py`：新增旧版 ID配置校验测试。
- `tests/test_client.py`：新增请求头、旧版错误和 ID错配测试。
- `tests/test_page_frontend.py`：新增健康页字段覆盖断言。
- `tests/test_plugin_import.py`：更新 v1.0.2版本断言。
- `pyproject.toml`、`metadata.yaml`：版本更新为 1.0.2。
- `progress.md`：追加本轮兼容性修复记录。
- 回滚方式：执行 `git revert <本轮提交哈希>`；旧版站点如回滚，需恢复原先的手工请求头兼容方式。

## 2026-07-31 - Task: 取消显示名验证码并改为直接 ID 领取

### What was done

- 取消显示名临时验证码，用户通过 `@机器人 新人礼 <New API ID>` 直接领取。
- 保留 7 天领取期限、New API 用户状态检查、成员 OpenID 与 New API ID 的永久唯一锁。
- 保留旧版 `verification_ttl_minutes`、显示名和 `challenges` 数据结构，仅用于历史兼容和脱敏展示。
- 更新 Page、README 和安全文档，明确直接 ID 领取的身份边界。
- 版本升级为 `1.1.0`，统一按成员 OpenID 和站点 ID 建立领取锁。

### Testing

- `python -m pytest`：111 项通过。
- `python -m ruff check .`：通过。
- `node --check pages\\newapi-gift\\app.js`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- `python -m py_compile main.py newapi_gift\\*.py`：通过。
- 中文文件 UTF-8 和替换字符检查：通过。
- `git diff --check`：通过。

### Notes

- `newapi_gift/service.py`：移除新验证码流程，保留后台身份和额度安全检查。
- `newapi_gift/database.py`：保留历史挑战表，强化成员 OpenID 与站点 ID 唯一约束。
- `newapi_gift/config.py`、`_conf_schema.json`：调整直接 ID 领取配置说明。
- `newapi_gift/client.py`：保持管理员 PAT、审计和 User-Agent 兼容。
- `main.py`、`metadata.yaml`、`pyproject.toml`：版本更新为 1.1.0。
- `pages/newapi-gift/`、`newapi_gift/page_api.py`：隐藏验证码内容并展示完整统计。
- `README.md`、`docs/architecture.md`、`docs/security.md`、`docs/page.md`：更新使用、安全和数据说明。
- `tests/`：覆盖直接领取、唯一锁和历史兼容行为。
- `progress.md`：追加本轮变更记录。
- 回滚方式：执行 `git revert <本轮提交哈希>`，或恢复本轮修改的服务、数据库、客户端、配置和页面文件。

## 2026-08-22 - Task: QQ 官方机器人群成员事件与新人礼按钮

### What was done

- 按官方 `GROUP_MEMBER_ADD` 事件接入真实成员入群时间、成员 OpenID 和白名单校验；不再用普通发言猜测入群。
- 注册旧版 botpy 未建模的 `GROUP_MEMBER_ADD`、`GROUP_MEMBER_REMOVE`、`GROUP_JOIN_REQUEST` 解析器，并启用 `GROUP_MEMBER_EVENT` intent。
- 保留机器人进退群、群主动消息开关事件审计；群成员基线仍通过官方群成员分页接口双次稳定读取。
- 欢迎消息增加官方按钮，点击后自动提示发送纯数字 New API ID；原有 @、数据库唯一锁、额度安全状态机保持不变。
- 更新官方机器人平台元数据、Page 字段、配置提示、安全文档和部署文档，统一使用群 OpenID、成员 OpenID 与 AppID。

### Testing

- `python -m pytest -q`：116 项通过。
- `python -m ruff check .`：通过。
- `python -m py_compile main.py newapi_gift\\*.py`：通过。
- `node --check pages\\newapi-gift\\app.js`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- `git diff --check`：通过。

### Notes

- 变更文件：`main.py`、`newapi_gift/qqofficial.py`、`newapi_gift/onebot.py`、`newapi_gift/config.py`、`newapi_gift/database.py`、`newapi_gift/page_api.py`、`pages/newapi-gift/app.js`、`metadata.yaml`、`pyproject.toml`、`_conf_schema.json`、`README.md`、`docs/`、`tests/`。
- 回滚方式：执行 `git revert <本轮提交哈希>`；回滚后需重新启用旧版平台适配配置。

## 2026-08-22 - Task: 按官方群成员事件与按钮交互完成收口

### What was done

- 修正官方 AppID/OpenID 指纹在领取链路中的一致性，避免基线成功后因客户端身份取值差异误锁领取。
- 欢迎消息改为 Markdown + 官方 InlineKeyboard，按钮使用官方动作类型 2 自动填入领取关键词，用户仍输入数字 New API ID。
- Page 与文档统一成员 OpenID、群 OpenID、机器人 AppID 表述；清理本轮涉及的中文乱码记录。

### Testing

- 复跑 `python -m pytest -q`、Ruff、Python 编译、Node 语法、JSON 校验和 `git diff --check`：全部通过。

### Notes

- 本轮最终回滚点为当前提交；执行 `git revert <本轮提交哈希>` 可完整撤销官方机器人事件与按钮适配。

## 2026-08-22 - Task: 修复 QQ 群成员接口请求方法非法

### What was done

- 核对 QQ 官方当前群管理文档：公开接口已包含群信息、机器人群内状态、入群申请列表/审批和禁言；完整群成员列表仍属于白名单/内邀能力。
- 成员列表请求改为优先尝试 `GET /v2/groups/{group_openid}/members`，使用 `start_index`、`limit` 查询参数；仅在明确方法错误时兼容旧版 `POST` 请求体。
- 增加 404/405/“请求方法非法”等方法错误识别和回退测试；两种方法均失败时继续 fail-closed，不使用群人数或入群申请列表伪造成员基线。
- 更新部署、架构和 README 故障说明，明确需要申请群成员列表白名单权限。

### Testing

- `python -m pytest -q`：全量通过。
- `python -m ruff check .`：通过。
- Python 编译和 `git diff --check`：通过。

### Notes

- 回滚方式：执行 `git revert <本轮提交哈希>`；回滚后恢复上一版成员列表请求策略。

## 2026-08-22 - Task: QQ 官方机器人群自动发现与 OpenID 校验

### What was done

- 新增官方 `GET /v2/groups/{group_openid}/info` 调用，自动解析群名、成员数和接口可返回的数字 QQ 群号，并拒绝把传统数字 QQ 群号当作 `group_openid`。
- 新增 `/新人礼管理 群列表` 和 Page 群目录；群事件会持久化已观察到的群 OpenID，管理员可复制正确 OpenID 配置白名单。
- 群基线刷新前先校验群信息，错误提示明确指向群列表，不再让错误群标识进入成员快照请求。
- 保持成员全量接口的严格安全策略：该接口无权限时继续锁定领取，不以群人数、入群申请或消息事件伪造成员基线。
- 更新配置 Schema、README、群标识操作文档和插件版本至 `1.2.1`。

### Testing

- `python -m pytest -q`：全量通过。
- `python -m ruff check .`：通过。
- `python -m py_compile main.py` 与 `newapi_gift` 全部 Python 文件编译：通过。
- `node --check pages\\newapi-gift\\app.js`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- `git diff --check`：通过。

### Notes

- 变更文件：`main.py`、`newapi_gift/qqofficial.py`、`newapi_gift/database.py`、`pages/newapi-gift/index.html`、`pages/newapi-gift/app.js`、`_conf_schema.json`、`README.md`、`docs/qq-official-groups.md`、`metadata.yaml`、`pyproject.toml`、`tests/test_qqofficial.py`、`tests/test_plugin_import.py`。
- 回滚方式：执行 `git revert <本轮提交哈希>`；回滚后仍需使用正确的 `group_openid`，并恢复上一版群目录显示逻辑。

## 2026-08-22 - Task: 从群消息自动捕获官方群 OpenID

### What was done

- 群消息处理器现在会先记录事件中的群标识，再判断白名单，因此管理员在目标群发送一次 `/新人礼管理 群列表` 即可让插件捕获该群 OpenID。
- 即使群基本信息接口暂时没有权限，已捕获的 OpenID 仍会出现在群目录中；不会把传统 QQ 群号转换或猜测成 OpenID。

### Testing

- `python -m pytest -q`：全量通过。
- `python -m ruff check .`：通过。
- `git diff --check`：通过。

### Notes

- 变更文件：`main.py`、`progress.md`。
- 回滚方式：执行 `git revert <本轮提交哈希>`，恢复为仅依赖已持久化官方群事件的目录发现。

## 2026-08-22 - Task: 回退到 PR5 前的 OneBot v11 版本

### What was done

- 以 PR5 官方机器人适配合并前的提交 `5ff672d` 为目标基线。
- 回退 QQ 官方机器人 OpenID、官方群事件、官方按钮和群信息目录适配，恢复 AstrBot OneBot v11（aiocqhttp / NapCat）实现。
- 保留 PR5 之前已经完成的 New API、SQLite 永久锁、备份、Page 数据中心和安全领取逻辑。

### Testing

- 将运行完整测试、Ruff、Python 编译、Node 语法和 JSON 校验；任何失败都会在提交前处理。

### Notes

- 回滚目标：`5ff672d`（PR5 前）。
- 回滚方式：执行本次回滚提交的 `git revert <提交哈希>`；恢复官方机器人适配需重新引入 PR5 及其后续提交。

## 2026-08-22 - Task: 增加 Page 基线解锁与指定 QQ 授权功能

### What was done

- Page 新增受 Dashboard 登录会话保护的“解除基线锁并指定 QQ”管理面板，支持群基线成员、New API 历史 ID以及同时解除两者。
- 数据库升级到 Schema v5，新增 `baseline_exemptions` 永久解锁记录；解锁操作在单个 SQLite 写事务内删除当前基线行、更新基线计数、创建默认 7 天领取资格并追加管理员审计。
- 后续站点/群基线刷新会读取解锁豁免，不会把已解除对象重新锁回；已有 `redemptions` 和独立永久锁账本不允许删除或重开。
- Page 新增基线解锁记录数据集、筛选、分页、CSV 导出和总览统计；PAT、验证码和内部敏感字段继续递归脱敏。
- 插件版本更新为 `1.2.0`，补齐 README、架构文档、Page 文档与测试。

### Testing

- `python -m pytest -q`：全量通过。
- `python -m ruff check .`：通过。
- `node --check pages\\newapi-gift\\app.js`：通过。
- `python -m py_compile main.py` 与 `newapi_gift` 全部 Python 文件编译：通过。
- `python -m json.tool _conf_schema.json`：通过。
- `git diff --check`：通过。

### Notes

- 变更文件：`newapi_gift/database.py`、`newapi_gift/page_api.py`、`main.py`、`pages/newapi-gift/index.html`、`pages/newapi-gift/app.js`、`pages/newapi-gift/style.css`、`README.md`、`docs/architecture.md`、`docs/page.md`、`metadata.yaml`、`pyproject.toml`、`newapi_gift/client.py`、相关测试文件。
- 回滚方式：执行 `git revert <本轮提交哈希>`；数据库会保留 Schema v5 数据，回滚代码前请先备份 `newapi_gift.db` 与永久锁账本。

## 2026-08-24 - Task: QQ 官方机器人改为群事件激活资格

### What was done

- 恢复 QQ 官方机器人 API v2 平台入口，保留 WebSocket / 统一 Webhook、群成员事件解析、真实 @ 欢迎和官方按钮交互。
- 移除运行时群成员全量同步与群成员列表接口依赖；白名单群通过 `GROUP_MEMBER_ADD`、群消息和机器人管理事件自动发现并记录 `group_openid`。
- 新增 `group_activations` 和 `official_groups` 数据，保存群激活时间、群名、最近事件和最近成员 OpenID；Page 与 `/新人礼管理 群列表` 可查看和复制群 OpenID。
- 只有激活时间之后收到的 `GROUP_MEMBER_ADD` 才建立 7 天新人资格；重复事件、退群重进、跨群重进不会延长资格。
- 永久锁继续同时约束成员 OpenID 与 New API ID；独立永久锁账本和数据库现在兼容非数字官方 OpenID / 群 OpenID，旧版数字 QQ 数据仍保持规范化。
- Page 新增“官方机器人群发现”数据集、筛选、分页和 CSV；旧群基线表仅保留兼容展示，不再作为官方运行时前置条件。
- 同步更新配置 Schema、README、架构、运维、安全和 Page 文档，统一 UTF-8 中文说明。

### Testing

- `python -m pytest -q`：全量通过。
- `python -m ruff check .`：通过。
- `python -m py_compile main.py newapi_gift\*.py`：通过。
- `node --check pages\newapi-gift\app.js`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- `git diff --check`：通过。
- 新增官方群激活、非数字成员 OpenID、群发现和永久锁回归测试。

### Notes

- 变更文件：`main.py`、`newapi_gift/database.py`、`newapi_gift/service.py`、`newapi_gift/safety_ledger.py`、`newapi_gift/page_api.py`、`newapi_gift/qqofficial.py`、`pages/newapi-gift/`、`README.md`、`_conf_schema.json`、`metadata.yaml`、`docs/`、`tests/test_official_activation.py`。
- 回滚方式：提交后执行 `git revert <本轮提交哈希>`；回滚前先备份 `newapi_gift.db`、`newapi_gift_permanent_locks.db` 及外部安全副本。

## 2026-08-24 - Task: 修复官方机器人欢迎消息主动发送无权限

### What was done

- 修复 `GROUP_MEMBER_ADD` 欢迎发送未携带官方事件 `event_id` 的问题；现在优先作为事件被动响应发送，不再被 QQ 误判为无触发来源的主动消息。
- 官方 Markdown 欢迎 @ 改为 `<qqbot-at-user id="..." />`，使用成员 OpenID 的官方消息格式。
- 保留按钮、额度领取、数据库资格和永久锁逻辑不变；欢迎发送失败仍不会删除新人资格或永久锁数据。

### Testing

- `python -m pytest -q`：全量通过。
- `python -m ruff check .`：通过。
- `node --check pages\newapi-gift\app.js`：通过。
- `git diff --check`：通过。

### Notes

- 变更文件：`main.py`、`progress.md`。
- 回滚方式：执行 `git revert <本轮提交哈希>`；回滚前保留当前插件代码和数据库备份。

## 2026-08-24 - Task: 支持 Markdown 欢迎模板

### What was done

- 明确欢迎消息使用 QQ 官方 Markdown 消息类型，配置模板支持标题、加粗、代码、列表和链接。
- 将官方成员 @ 统一使用 `<qqbot-at-user id="..." />`；缺少 `{at}` 时仍自动前置真实 @。
- 将模板占位符从 `format_map` 改为精确 token 替换，Markdown 代码块、JSON 和普通花括号不会被误解析。
- 更新配置 Schema、默认模板、README、运维文档和消息渲染回归测试。

### Testing

- `python -m pytest -q`：全量通过。
- `python -m ruff check .`：通过。
- `node --check pages\newapi-gift\app.js`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- `git diff --check`：通过。

### Notes

- 变更文件：`newapi_gift/messages.py`、`newapi_gift/config.py`、`_conf_schema.json`、`README.md`、`docs/operations.md`、`tests/test_messages.py`、`progress.md`。
- 回滚方式：执行 `git revert <本轮提交哈希>`；回滚前保留当前配置和数据库备份。

## 2026-08-24 - Task: 优化 QQ 官方 Markdown 欢迎消息换行与布局

### What was done

- 普通欢迎模板换行统一转换为 QQ 官方 Markdown 可识别的硬换行，空行和 fenced code block 保持原样。
- 兼容旧版自定义模板，自动移除 `{at}` 后重复出现的 `@我` 或 `@机器人`，避免 QQ 客户端生成异常的 `mqqapi://markdown/mention` 文本。
- 将默认欢迎内容整理为欢迎、礼金、领取方式和站点四个紧凑区块，并同步更新配置 Schema、README 和运维说明。
- 增加重复机器人 @ 清理回归测试，保持 UTF-8 中文配置与文档。

### Testing

- `python -m pytest -q`：全量通过。
- `python -m ruff check .`：通过。
- `node --check pages\\newapi-gift\\app.js`：通过。
- `python -m json.tool _conf_schema.json`：通过。
- `git diff --check`：通过。

### Notes

- 变更文件：`newapi_gift/messages.py`、`main.py`、`newapi_gift/config.py`、`_conf_schema.json`、`README.md`、`docs/operations.md`、`tests/test_messages.py`、`progress.md`。
- 回滚方式：执行 `git revert <本轮提交哈希>`；回滚前保留当前插件配置和数据库备份。
