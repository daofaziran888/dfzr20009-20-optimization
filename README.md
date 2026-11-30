# 非遗工坊传承平台

非遗传承人、大师和学员在工坊传承平台中管理谱系关系、技艺步骤与授徒考核，确保手工技艺按代际脉络完整传承。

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
| 工坊名录 | `workshop` | 工坊 | 工坊名称、所属流派、创办年份 |
| 谱系脉络 | `lineage` | 谱系节点 | 师承关系、代际层数、入门年份 |
| 技艺步骤 | `technique` | 技艺条目 | 工序名称、使用工具、标准时长 |
| 授徒记录 | `apprentice` | 授徒档案 | 学员姓名、入门时间、所学技艺 |
| 作品收录 | `artifact` | 作品 | 作品名称、创作年份、所用技法 |
| 展览排期 | `exhibition` | 展项 | 展览名称、展期起止、参展作品 |
| 评级申报 | `review` | 申报材料 | 申报级别、技艺类别、推荐单位 |
| 传承经费 | `funding` | 经费记录 | 拨款来源、金额、用途说明 |
| 培训课程 | `training` | 课程 | 课程名称、授课师傅、学时安排 |
| 考核评估 | `assessment` | 考核记录 | 考核项目、参评学员、评分结果 |
| 媒体报道 | `media` | 报道记录 | 媒体名称、报道标题、发布时间 |
| 档案归档 | `archive` | 档案 | 档案分类、存放位置、密级标识 |
| 交流访问 | `exchange` | 交流记录 | 来访单位、交流主题、接待日期 |
| 技艺对比 | `comparison` | 对比记录 | 对比对象、差异要点、参考流派 |
| 原料采购 | `material` | 采购记录 | 原料名称、产地来源、采购数量 |
| 工具养护 | `tool_maintenance` | 养护记录 | 工具名称、养护方式、养护周期 |
| 成果发布 | `publish` | 发布记录 | 成果类型、发布平台、发布日期 |
| 社区推广 | `community` | 推广活动 | 活动名称、受众群体、举办日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 入门接收

授徒记录里的每一笔入门申请保留学员姓名、所学技艺和申请人选择的接收谱系
（首选 `lineage_id` + 备选 `backup_lineage_id`），并带有一个申请轮次
`申请轮次`。接收相关规则集中在 `app/services/admission.py`，只读计算、不改数据：

- **谱系搜索**：`GET /api/admission/lineage-search`，可按 `workshop`（工坊名称）、
  `workshop_id` 或 `registration_no`（完整登记编号，整值匹配）检索；结果带上
  `工坊名称`、`师傅`、`可承接`、`同名谱系` 和 `凭据摘要`。资源列表同样支持
  `?工坊名称=` 与 `?登记编号=`（整值）。
- **候选复核**：`GET /api/admission/applications/{id}/candidates`，列出申请人选择
  的谱系与其它工坊的同名师傅谱系，并用 `可承接`（此刻能否接收）与 `可认领`
  （是否属于申请人所选）区分：同名师傅分属两工坊时，只有实际被选中的谱系能办理。
- **试学复核**：`GET /api/admission/applications/{id}/trial-review`，回答试学签单
  是否已兑现，以及备选谱系何时允许入册。限本轮的试学接收单在撤回或兑现前，
  其它谱系不能入册。

授徒记录上的额外动作（均通过 `POST /api/apprentice/{id}/actions`）：

| 动作 | 作用 |
| --- | --- |
| `提交确认` / `提交草稿` | 选定谱系后进入待确认，不开入门回执；保留姓名与技艺 |
| `签发试学接收` | 签发限本轮的试学接收单 |
| `请求撤回试学` / `撤回试学接收` | 学员请求、受理方交回并撤回本轮试学单 |
| `兑现试学接收` | 试学期满转为正式入门（谱系侧也可执行） |
| `登记入门` | 按申请人实际选择的谱系完成入门登记 |
| `受理备选` | 由学员原备选谱系完成正式接收 |

同一轮、同一名学员最终只允许一笔入门登记；直接 `PATCH /api/apprentice/{id}` 可
在候选失效时回到原申请重选谱系，姓名和技艺随原草稿保留。已确认谱系的师承
凭据（师承关系、代际层数、登记编号等）在确认时固化，搜索和新分脉都不会改写。
