# 设备运维协作台

巡检员、设备主管和维修班组协同制定巡检计划、记录巡检结果、上报设备故障并跟踪维修进度。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 工具借用：盘点导入与回库核定

工具借用的归还分「材料」和「核定」两步，材料可以有多份，核定只有一次：

- 借用人提交的「确认归还」只是待核定材料，借用单仍是`已借出`，工具不能发给下一张维修单。
- 盘点员上传盘点表，按**工具编号**核对实物：`实物在库`才生成回库凭据并正式收回；
  `账上借用`只登记盘点口径，借用关系不动。
- 一条借用单最多一张已核定回库凭据。盘点回库和人工归还同时到达时，
  后到的一方并入先到的凭据（材料来源记为`人工归还+盘点回库`），不会重复收回。
- 盘点只有明确工具编号、且编号与台账及工具名称一致的行才回库；
  编号不存在（如把`T-08`写成`T-80`）按文件行号报错，不能替另一件工具消账。
- 预览只解析不改数据；确认导入时整表有错则拒绝导入，绝不部分回写。
- 同一盘点表重复上传按内容指纹判重，不新增有效回库；同一工具下个借用周期
  上传同样的表对应新借用单，可以正常核定。
- 维修单只有在该工具存在**已核定**回库凭据、且未安排给其他维修单时才能领用。

接口（`backend/app/routers/tools.py`）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/tools_borrow/stocktake/preview` | 上传盘点文件预览，逐行带文件行号 |
| POST | `/api/tools_borrow/stocktake/import` | 确认导入并核定回库 |
| GET | `/api/tools_borrow/return-receipts` | 回库凭据查询（`tool_no` / `borrow_id`） |
| GET | `/api/tools_borrow/eligibility` | 工具能否安排给维修单 |
| POST | `/api/tools_borrow/issue-requests` | 维修单提交工具领用请求 |
| GET | `/api/tools_borrow/orders/{id}/tool-context` | 维修单工具详情与留痕 |

`*‑text` 变体接受 JSON 里的 CSV 文本，便于脚本和测试调用；
上传接口解析 CSV（UTF-8 / GBK 自动识别，非法会提示改存编码）。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              业务模块配置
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
| 设备台账 | `equipment` | 设备 | 设备编号、设备名称、规格型号 |
| 巡检计划 | `patrol_plan` | 计划单 | 巡检区域、巡检周期、负责班组 |
| 巡检任务 | `patrol_task` | 任务单 | 关联计划、巡检设备、任务日期 |
| 巡检记录 | `check_result` | 巡检记录 | 关联任务、巡检项目、检查结果 |
| 故障上报 | `fault_report` | 故障单 | 故障设备、故障现象、发现时间 |
| 维修派单 | `repair_order` | 维修单 | 关联故障、维修班组、维修人员 |
| 配件管理 | `spare_part` | 配件 | 配件编号、配件名称、适用设备 |
| 巡检路线 | `patrol_route` | 路线 | 路线名称、覆盖区域、巡检点位 |
| 仪表抄录 | `meter_reading` | 抄表单 | 仪表编号、安装位置、上次读数 |
| 设备校准 | `calibration` | 校准单 | 设备编号、校准项目、标准值 |
| 安全检查 | `safety_check` | 检查单 | 检查区域、检查项目、检查结果 |
| 能耗分析 | `energy_usage` | 能耗记录 | 设备编号、用电度数、用气立方 |
| 加班管理 | `overtime_work` | 加班单 | 申请人、加班事由、加班日期 |
| 工具借用 | `tools_borrow` | 借用单 | 工具名称、工具编号、借用人员 |
| 外委修理 | `external_repair` | 委外单 | 委外设备、故障描述、委外厂商 |
| 巡检标准 | `check_standard` | 标准单 | 标准名称、适用设备、检查项目 |
| 值班日志 | `patrol_log` | 日志 | 值班日期、值班人员、本班事项 |
| 人员培训 | `training` | 培训记录 | 培训主题、培训对象、培训日期 |
| 设备调拨 | `equip_transfer` | 调拨单 | 设备编号、调出部门、调入部门 |
| 保养记录 | `maintain_record` | 保养单 | 设备编号、保养类型、保养内容 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块在 `backend/app/services/<模块>.py` 中维护领域逻辑。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
