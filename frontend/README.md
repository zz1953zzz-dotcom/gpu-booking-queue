# 前端

Vue 3 + Vite。`src/App.vue` 管理登录、侧栏及角色导航，`src/SystemDashboard.vue` 读取真实概览，ManagementTable.vue 提供真实记录的关键词/状态筛选和分页，业务组件按选中记录显示办理详情。独立业务组件负责预约、用卡、排队和管理功能。15 个模块按角色显示；hash 路由支持刷新与返回。切换页保留组件和未提交草稿。

开发时 `/api` 代理至 `GPU_BACKEND_PORT` 指定的后端端口，默认 8000；没有把数据库连接或管理员密码放进浏览器。使用根目录启动器即可同时启动后端和扫描进程。

```powershell
npm ci
npm run build
npm run dev -- --host 127.0.0.1
```

当前 UI 回归入口为 `../tests/system_e2e.py`，历史专项的复跑边界见 `../tests/README.md`。正式构建在 `dist/`，提交包包含本版构建，依赖目录不随包转发。

V2.3增加ReservationSchedule.vue本人排程、ModuleFinder.vue角色功能搜索、styles/分层样式和public/fonts本地中文字体。ManagementTable提供排序与状态快捷筛选；查询保留同一申请组件切换列表/卡片。设计基准见../design-system/gpu-campus-console-v23/MASTER.md。
