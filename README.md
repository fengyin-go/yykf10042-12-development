# 航标巡检调度中心

接收巡检任务请求，分配可过期的航道巡检租约并核对完成回执与设备状态上报。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              20个业务模块配置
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
| 航标登记 | `beacon` | 航标 | 航标编号、航标类型、安装位置 |
| 航段划分 | `waterway` | 航段 | 航段名称、起点坐标、终点坐标 |
| 巡检路线 | `route` | 巡检路线 | 路线名称、包含航段、巡检周期 |
| 巡检排期 | `schedule` | 巡检排期 | 计划日期、巡检路线、船员班组 |
| 船员档案 | `crew` | 船员 | 船员姓名、技术等级、证书编号 |
| 巡检报告 | `inspection` | 巡检报告 | 报告日期、巡检路线、巡检结果 |
| 维修记录 | `maintenance` | 维修记录 | 维修日期、维修内容、更换部件 |
| 故障上报 | `fault` | 故障上报 | 故障时间、故障现象、影响范围 |
| 备件管理 | `sparepart` | 备件 | 备件名称、规格型号、所属班组、现有数量、可领数量、预留数量、备件待办 |
| 跨班组调拨 | `transfer` | 跨班组调拨领用凭据 | 凭据编号、保管班组、借领班组、收回裁决、当前可发料班组、去向班组 |
| 气象记录 | `weather` | 气象记录 | 记录日期、风速风向、浪高等级 |
| 船舶轨迹 | `vessel` | 船舶轨迹 | 船舶名称、轨迹时间、途经航段 |
| 航行通告 | `notice` | 航行通告 | 通告编号、发布单位、发布时间 |
| 灯光检测 | `light` | 灯光检测 | 检测日期、光强读数、闪烁频率 |
| 电源状态 | `power` | 电源状态 | 航标编号、电池电压、太阳能板功率 |
| 信号测试 | `signal` | 信号测试 | 测试时间、信号频率、信号强度 |
| 浮标定位 | `position` | 浮标定位 | 浮标编号、当前经度、当前纬度 |
| 塔台巡检 | `tower` | 塔台巡检 | 塔台编号、结构评估、防腐状态 |
| 电池日志 | `battery` | 电池日志 | 电池编号、安装日期、预期寿命 |
| 太阳能板 | `panel` | 太阳能板 | 板体编号、额定功率、清洁日期 |
| 通信检查 | `commcheck` | 通信检查 | 检查时间、通信设备、信号质量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 跨班组调拨领用规则

备件按「所属班组」登记库存归属；维修跨班组领件必须先由保管人签出**跨班组调拨领用凭据**
（`transfer` 模块），凭据注明保管方、借领方与规格。领域规则集中在
`app/services/inventory.py`，凭据动作在 `app/services/transfer.py`：

- 凭据签发即锁定保管方一件库存（可领数量减一），领用结果实时回写「备件待办」。
- 借领只可使用凭据上注明的保管方和规格；未授权维修不能让其他班组库存变成不可领。
- 收回申请只登记事实（本班停机无替换件、借领方是否已拆开待修设备），库房不指定由哪班领：
  借领方未核验 → 收回立即生效，仅保管方可领；已核验拆件 → 收回暂缓，暂缓期仅借领方可核销。
- 有效收回与实际核销互斥且各只落一次；正式核销后再次收回/再次核销都被拒绝，去向唯一。
- 所有跨模块写操作走 `store.edit_many`（SQLite `BEGIN IMMEDIATE` 整库串行事务），
  两处同时提交也只有一个动作能改变凭据状态。
- 仓管核查接口：`GET /api/transfer/spares/{id}/availability?team=甲班`
  （该件当前实际留给谁、是否仍允许为该班待办预留）；
  凭据轨迹：`GET /api/transfer/vouchers/{id}/trace`
  （收回立即生效/暂缓的理由、两班当时哪班可实际发料）。
- 端到端场景校验：`cd backend && .venv/bin/python -I tests/test_transfer.py`。
