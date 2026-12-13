# 会员空间平台 · CRM 商机阶段停留时长与阶段历程（S2-CRM-046）

把招商商机接入通用变更历史：登记 14 个跟踪字段、金额变化 ≥20% 打 `significant` 标、
从 `crm_change_log` 推导阶段历程，并提供 `stage-history` 与游标分页 `history` 两个查询接口。

技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16（真库测试，无 SQLite）。

## 1. 快速开始

```bash
python -m venv .venv && . .venv/bin/activate         # Windows: .venv\Scripts\activate
python -m pip install -r requirements-dev.txt

# 配置只从环境变量读取；.env.example 是清单，不是配置文件
export CRM_APP_PASSWORD='change-me'
export CRM_DATABASE_URL="postgresql+psycopg://crm2898_app:${CRM_APP_PASSWORD}@127.0.0.1:5432/crm2898"
export CRM_BOOTSTRAP_ADMIN_DSN='postgresql+psycopg://postgres@127.0.0.1:5432/postgres'

# 建角色 → 建库 → 迁移 → 授权（一次性；生产由 DBA 建角色与库）
python scripts/bootstrap_db.py --db crm2898 --role crm2898_app --password "$CRM_APP_PASSWORD"

# 只跑迁移（应用角色没有 DDL 权限，生产用 DBA 连接）
CRM_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/crm2898' alembic upgrade head

uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 2. 接口

| 方法 | 路径 | 权限码 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/crm/opportunities/{id}/stage-history` | `crm.opportunity.read` | 阶段历程（数组，按发生顺序） |
| GET | `/api/crm/opportunities/{id}/history?limit=20&cursor=` | `crm.opportunity.read` | 变更历史，游标分页，limit 1..100 |
| POST | `/api/crm/opportunities` | `crm.opportunity.write` | 创建（写一条 `create` 历史） |
| PATCH | `/api/crm/opportunities/{id}` | `crm.opportunity.write` | 更新（只记录真实变化的跟踪字段） |
| POST | `/api/crm/opportunities/{id}/merge` | `crm.opportunity.merge` | 合并（主/被合并各写一条，共用 `operation_id`） |
| GET | `/api/crm/opportunities` | `crm.opportunity.read` | 列表（最小实现，按 `created_at` 倒序，limit 1..100） |
| GET | `/api/crm/opportunities/{id}` | `crm.opportunity.read` | 详情 |
| GET | `/healthz` | — | 存活探针（含 `SELECT 1`） |

身份由 S2-IAM 提供，本单是**契约桩**：读 `X-Actor-Id`、`X-Org-Id`、`X-Actor-Permissions`、
`X-Actor-Roles`、`X-Site-Id` 请求头，不校验 token。`CRM_IAM_MODE` 不是 `stub` 时启动即报错。

`stage-history` 响应（字段与工单一致）：

```json
[
  {"stage": "discovery",   "entered_at": "2026-03-01T01:00:00+00:00", "left_at": "2026-03-03T01:00:00+00:00", "days_in_stage": 2, "changed_by": "…", "note": null},
  {"stage": "proposal",    "entered_at": "2026-03-03T01:00:00+00:00", "left_at": "2026-03-07T01:00:00+00:00", "days_in_stage": 4, "changed_by": "…", "note": "方案已提交"},
  {"stage": "negotiation", "entered_at": "2026-03-07T01:00:00+00:00", "left_at": "2026-03-10T01:00:00+00:00", "days_in_stage": 3, "changed_by": "…", "note": "客户进入商务谈判"},
  {"stage": "proposal",    "entered_at": "2026-03-10T01:00:00+00:00", "left_at": "2026-03-16T01:00:00+00:00", "days_in_stage": 6, "changed_by": "…", "note": "客户要求回退补方案"},
  {"stage": "won",         "entered_at": "2026-03-16T01:00:00+00:00", "left_at": null, "days_in_stage": 2, "changed_by": "…", "note": "签约"}
]
```

`history` 响应：

```json
{"items": [{"id": "…", "seq": 12, "action": "update", "occurred_at": "2026-03-03T01:00:00+00:00",
            "actor_id": "…", "reason": "方案已提交", "operation_id": "…",
            "changes": [{"field": "stage", "old": "discovery", "new": "proposal", "significant": false}],
            "before": {"…"}, "after": {"…"}}],
 "next_cursor": "MjAyNi0wMy0wM1QwMTowMDowMCswMDowMHwxMg", "limit": 20}
```

错误一律是统一信封（HTTP 状态码 + 稳定 `code`）：

```json
{"error": {"code": "invalid_cursor", "message": "游标不合法，请使用上一页返回的 next_cursor", "details": {"cursor": "…"}}}
```

`not_found` 404 / `permission_denied` 403 / `actor_required` 401 / `invalid_request` 422 /
`invalid_cursor` 400 / `method_not_allowed` 405 / `already_merged` 409 / `internal_error` 500。

## 3. 统计口径（本单核心，逐条有用例）

**阶段流转事件从哪来.** 只有一个来源：`crm_change_log`。`action='create'` 的 `after.stage`
是初始阶段；`action='update'` 且 `changes` 里 `stage` 值真的变了，是一次流转。改金额、
改负责人、合并、删除都不产生阶段事件。阶段历程不落库，永远从历史行重算，所以不会和
商机当前值打架。

**同一天多次流转怎么算.** 每行单独成段，不合并、不按天聚合。定序键是
`(occurred_at, seq)`，`seq` 是 `BIGINT Identity`，同一秒的多条历史也有确定顺序。因此
一天转三次 = 三段 0 天，`left_at == entered_at`。

**跨阶段怎么切分.** 每段是半开区间 `[entered_at, 下一段 entered_at)`；`left_at` 就是下一段
的进入时刻。后退（negotiation→proposal）与重开（won→negotiation）各自成段，不与历史上
同名阶段合并 —— 「第二次进入 proposal」是事实上的第二次。当前阶段 `left_at` 恒为 `null`，
即使已 won/lost 也不封口（关闭事实由 `closed_at` 表达），天数继续累计。

**时区与结算日边界.** 入库时间戳一律 UTC。天数按业务时区（`CRM_BUSINESS_TZ`，
`APP_TIMEZONE` 可作兼容别名；两者都设时 `CRM_BUSINESS_TZ` 优先，默认
`Asia/Shanghai`）的**日历日差**算：跨本地零点即 +1 天，同日不足 24 小时算 0 天，
未来时间钳到 0。选这个口径而不是「整 24 小时地板」，是因为停留时长进的是按结算日出数的
报表；代价是 23:59→00:01 记 1 天，这一点在 `tests/test_acceptance_3_days_in_stage.py` 与
`tests/test_timezone_settlement.py` 里用 DST（America/New_York 23 小时日）等用例钉死。

**金额显著性.** `|新值 − 旧值| × 5 ≥ 旧值` 为真即 `significant=true`，全程整数运算，
不用浮点除法（0.2 在二进制浮点下会把 119999/100000 判成 20%）。旧值为 `None`（首次录入）
或新值为 `None`（清空）不标记；旧值为 0 时字面规则恒真，即「从无到有」也标记，供复核。

## 4. 契约与安全

- `crm_change_log` 与 `record_change(session, object_type, object_id, action, before, after,
  actor, reason=None, operation_id=None)` 由企业变更历史工单提供，这里按签名写桩
  （`app/change_log.py`）。桩与真组件的唯一差异是**作用域来源**：桩按对象查 org/site，
  真组件从请求上下文取。接真组件只替换该函数，读取侧不变。
- 历史表对应用角色只授 `SELECT, INSERT`：`UPDATE/DELETE/TRUNCATE` 由数据库拒绝，历史不可
  篡改靠权限兜底而不是代码自觉（`tests/test_change_log_contract.py` 有实测）。
- 所有文本入参在 schema 层拒绝 NUL（`0x00`）：PostgreSQL 文本列不接受 NUL，若放行会在
  flush 时变成 500，现在统一 422（`tests/test_text_input_safety.py`）。
- 游标分页用 `(occurred_at, seq)` 行值比较，不用 `OFFSET`：追加写场景下 `OFFSET` 会因新增
  行挤页而重复/漏行。
- 读接口按 `org_id` 收敛，别的组织一律 404（不泄露存在性）；软删除同样 404。
- 一切配置与密钥只从环境变量读取；仓库无真实 DSN、无真实密码（示例里的 `change-me` 是占位符）。

## 5. 测试

测试跑真 PostgreSQL 16：`tests/conftest.py` 用超级用户建测试库与角色、跑 Alembic 迁移、
按最小权限授权，然后用**应用角色**打接口（所以越权用法会当场失败）。默认连
`127.0.0.1:5459`，可用 `CRM_TEST_PG_PORT` / `CRM_TEST_ADMIN_DSN` / `CRM_TEST_DB` 覆盖。
交付机上 16.2 与 16.9 都完整跑过。

```bash
export CRM_TEST_PG_PORT=5459
python -m pytest                                   # 全量
python -m pytest tests/test_acceptance_1_stage_sequence.py -q
python -m pytest tests/test_acceptance_2_significant_amount.py -q
python -m pytest tests/test_acceptance_3_days_in_stage.py -q
python -m pytest tests/test_history_pagination.py -q
python -m pytest tests/test_migration.py -q
```

迁移三步（独立库）：

```bash
export CRM_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5459/crm2898_mig'
alembic upgrade head && alembic downgrade -1 && alembic upgrade head && alembic check
```

## 6. 目录

```
app/
  change_log.py     通用变更历史桩：record_change + list_changes
  fields.py         14 个跟踪字段注册表、快照序列化、金额显著性
  stage_history.py  阶段历程推导（事件提取 + 切分 + 天数）
  history.py        游标分页与历史行序列化
  service.py        商机读/建/改/合并，业务行与历史行同事务
  router.py main.py 路由与应用装配
  timeutil.py       业务时区与结算日边界（days_between）
  iam.py            S2-IAM 契约桩与权限码
  errors.py         统一错误信封
  provision.py      建角色/建库/最小权限授权
migrations/         Alembic（2898a1）
tests/              121 条用例，跑真库
scripts/bootstrap_db.py
```

## 7. 边界（如实）

- S2-IAM 是桩，不校验 token；`crm.opportunity.write` / `.merge` 两个权限码是本单约定的
  占位，真 IAM 若有不同码需在 `app/iam.py` 对齐。
- 企业变更历史组件未合入，`crm_change_log` 的表结构（含 `seq`/`changes`）是本单的桩实现；
  真组件字段若不同，改 `app/change_log.py` 与迁移即可，阶段历程只依赖
  `before/after/changes/occurred_at`。
- 合并只做归属标记（`merged_into_id`）与留痕，不搬运字段、不改阶段；字段归并属后续工单。
- 没有并发用例：同一商机的两个 PATCH 并发时，后写覆盖先写，历史会记两条；本单只保证
  单请求内业务行与历史行同事务。乐观锁/版本号未做。
- 无 CI、无 Docker、无前端；OpenAPI 由 FastAPI 自动生成，未额外维护。
- 历史行只追加，仓库不含清理脚本；`deleted_at` 在历史表上恒为空（表结构对齐统一约定列）。
