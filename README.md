# 案例归因台

本地文本分类模型根据标注案例判断问题归属类别，展示判断依据，并将低置信度预测交给人工复核。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 案例登记 | `case` | 案例 | 案例描述、收集渠道、收件日期 |
| 分类树 | `category` | 类别 | 类别名称、父级类别、判定说明 |
| 标注样本 | `annotation` | 标注样本 | 案例编号、标注类别、标注人员 |
| 模型版本 | `model` | 模型版本 | 版本号、训练日期、训练样本数 |
| 预测结果 | `prediction` | 预测结果 | 案例编号、预测类别、置信度 |
| 置信度规则 | `confidence` | 置信度规则 | 规则名称、最低阈值、适用类别 |
| 人工复核 | `review` | 人工复核 | 预测编号、复核人员、复核意见 |
| 预测依据 | `basis` | 预测依据版本 | 依据编号、版本号、解释内容、生效状态 |
| 复核撤回归档联 | `review_link` | 撤回归档联 | 联号、旧/新依据、领用核对、资格结论 |
| 查看记录 | `view_record` | 依据查看留痕 | 复核单号、依据编号、查看人、查看时间 |
| 纠错反馈 | `feedback` | 纠错反馈 | 预测编号、错误说明、正确类别 |
| 性能指标 | `metric` | 性能指标 | 指标名称、当前值、基线值 |
| 实体提取 | `entity` | 实体提取 | 案例编号、实体名称、实体类型 |
| 关键词映射 | `keyword` | 关键词映射 | 关键词、映射类别、权重系数 |
| 批量处理 | `batch` | 批量处理 | 任务名称、案例数量、开始时间 |
| 数据来源 | `source` | 数据来源 | 来源名称、来源类型、接入方式 |
| 导出报告 | `export` | 导出报告 | 报告名称、时间范围、包含类别 |
| 审计追踪 | `audit` | 审计追踪 | 操作时间、操作类型、操作人员 |
| 阈值配置 | `threshold` | 阈值配置 | 配置名称、阈值参数、生效范围 |
| 重训触发 | `retrain` | 重训触发 | 触发原因、触发时间、新增样本数 |
| 对比视图 | `comparison` | 对比视图 | 对比名称、版本A、版本B |
| 标签建议 | `tag` | 标签建议 | 案例编号、建议标签、关联案例 |
| 超时提醒 | `overdue` | 超时提醒 | 案例编号、超时时长、提醒次数 |

## 复核撤回归档联（预测依据更正闭环）

预测的判断依据按版本保存在 `basis` 模块：复核单（`review`）即领用记录，领取时冻结当时的
依据原文快照；管理员/质检员更正解释时发布新版本，旧版本置为「已撤回归档」但行记录永不删除，
同时生成一张 `review_link`（复核撤回归档联）和一条 `audit` 审计记录，联内汇总：

- 本次预测的旧依据、新依据全文与版本号；
- 每张关联复核单的领用依据、单据状态与真实办理资格：`可继续` / `要重核`（另有 `已重办`、
  `旧件已办结`、`已撤回` 等终态）；
- 已领取的依据清单，以及已失去新办资格的旧材料清单（新发起复核只能领取当前有效依据；
  显式申领已归档旧依据会被拒绝）。

标准场景（甲领旧解释并保存查看记录 → 管理员更正归档 → 乙从同一预测新领只拿到新解释 →
甲重新进入复核时经归档联核对为「要重核」，可核验自己领取的 V1 快照并对出错件「重新办理」
→ 新单凭 V2 确认办结 → 从审计重开旧材料核对原解释与实际办结状态）由
`scripts/verify_review_archive_flow.py` 端到端断言（仅用标准库，默认打 `http://127.0.0.1:8000`，
可用 `WORKBENCH_BASE` 覆盖）。

除通用动作接口 `POST /api/{module}/{id}/actions`（中文动作名，可在 body 携带
`复核人员`、`新解释`、`退回意见` 等参数）外，还提供语义化接口：

| 接口 | 说明 |
| --- | --- |
| `POST /api/review/claim` | 登记复核并领取当前有效依据（body：`预测编号`、`复核人员`、可选 `新解释`） |
| `POST /api/prediction/{ref}/claim` | 从预测结果发起复核、只领当前依据（`ref` 可为行 id / 登记编号 / 案例编号） |
| `POST /api/prediction/{ref}/correct` | 更正解释：发布新依据、归档旧依据、生成归档联与审计记录 |
| `GET /api/prediction/{ref}/basis` | 依据版本历史（含已归档旧依据，刷新可追查） |
| `GET /api/prediction/{ref}/reconcile` | 已领取依据 / 失格旧材料 / 各单资格实时对账 |
| `GET /api/review/{id}/qualification` | 用归档联核对某张复核单的办理资格与依据快照 |
| `POST /api/review/{id}/view` | 保存查看记录 |
| `POST /api/review/{id}/rehandle` | 出错件凭当前新解释重新办理（生成新复核单并回写原单） |
| `POST /api/review/{id}/confirm` / `/return` | 确认办结 / 退回，均与领用记录绑定的依据版本一致 |
| `GET /api/audit/reopen?audit_id=` / `POST /api/audit/{id}/reopen` | 从审计重开旧材料，返回原解释与实际办结核对 |
| `GET /api/workflow/manifest` | 本流程模块、动作与接口清单 |

`review_link`、`basis`、`view_record` 同时注册了常见别名模块键（如 `review-link`、
`archive-link`、`review_archive`、`复核撤回归档联`、`prediction-basis`、`view-record` 等），
通用列表/详情/导出/登记/动作路由对它们同样生效。前端「人工复核 / 预测结果 / 复核撤回归档联 /
审计追踪 / 预测依据」页面内嵌流程核对面板，行内动作对需要参数的操作弹出填写框，资格状态以
彩色徽标展示。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
