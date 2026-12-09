# API 契约

## 会话与 CSRF

浏览器使用相对路径 `/api/`，并随同源请求发送 Cookie。在开发环境中由 Vite 代理到 Django，保留原路径和浏览器请求的 Host。读取和写入均由后端根据 Django 数据库会话确认身份。会话 Cookie 使用 HttpOnly 和 SameSite=Lax，默认随浏览器关闭移除。

登录和退出均先请求 `GET /api/auth/csrf/`，再把响应体的 `csrf_token` 放进写请求的 `X-CSRFToken` 请求头。成功登录会轮换 CSRF Cookie，客户端不保留前一次令牌，每次写入前重新获取。403 时显示提示，由用户重新发起操作。

## 账号接口

| 方法和路径 | 请求 | 成功响应 | 业务错误 |
| --- | --- | --- | --- |
| `GET /api/auth/csrf/` | 无 | 200，设置 CSRF Cookie，返回 `{"csrf_token":"…"}` | 客户端遇到网络错误提示重试 |
| `POST /api/auth/login/` | `Content-Type: application/json`，`X-CSRFToken`，字符串 `username` 和 `password` | 200，设置会话 Cookie，返回当前账号 | 400 `INVALID_INPUT`，401 `INVALID_CREDENTIALS`，403 `CSRF_FAILED` |
| `GET /api/auth/me/` | 会话 Cookie | 200，返回当前账号 | 401 `AUTH_REQUIRED` 或 `SESSION_EXPIRED`。查询不会写入或删除浏览器的会话 Cookie |
| `POST /api/auth/logout/` | `X-CSRFToken` | 204，作废请求所用的数据库会话，响应体为空，不改写浏览器会话 Cookie | 403 `CSRF_FAILED` |

当前账号示例

```json
{
  "id": 23,
  "username": "story11-dual",
  "roles": ["member", "admin"]
}
```

`id` 是 Django 账号主键。`roles` 来自 Django 分组，`member` 表示组员，`admin` 表示 GPU 管理员。兼任者固定按示例顺序返回。登录要求账号已分配至少一个课题组角色。会话期间移除全部课题组角色后，读取当前账号会结束该会话。

错误响应示例

```json
{
  "code": "SESSION_EXPIRED",
  "message": "登录已失效，请重新登录"
}
```

| 状态码 | `code` | `message` |
| --- | --- | --- |
| 400 | `INVALID_INPUT` | 请输入账号和密码 |
| 401 | `INVALID_CREDENTIALS` | 账号或密码不正确 |
| 401 | `AUTH_REQUIRED` | 请先登录 |
| 401 | `SESSION_EXPIRED` | 登录已失效，请重新登录 |
| 403 | `CSRF_FAILED` | 请求校验失败，请重试 |
| 405 | `METHOD_NOT_ALLOWED` | 请求方法不受支持 |

浏览器仍携带 Cookie 而后端会话已失效时，读取账号会返回 `SESSION_EXPIRED`。查询和退出可以作废各自请求所用的服务端会话，响应均不删除或刷新浏览器会话 Cookie，避免迟到的响应覆盖另一个标签页的新登录。退出成功后页面立即回到登录表单。旧 Cookie 已无法认证，重新登录会替换它。未携带会话 Cookie 的匿名请求返回 `AUTH_REQUIRED`。

退出响应未能确认时，页面读取当前账号。身份已失效时回到登录页，同一个账号仍有效时提示重试退出。后续刷新确认仍是同一账号时继续显示该提示。查询本身失败时显示待确认状态和重试入口。

## 设备登记与补填

三个接口都要求当前账号具有 GPU 管理员角色 `admin`，包括兼任者。登记和补填为 JSON 请求，均带 `X-CSRFToken`。设备对象包含 `id`、`server`、`gpu_identifier`、`model` 和 `memory_gb`。

管理员成功登录或读取当前账号时，响应头 `X-Device-Session` 返回与当次 Django 会话绑定的标记。设备表单保存打开时的标记，登记和补填均须在请求头带上该标记，即使提交前重新读取了 CSRF。管理员请求缺少或带错标记时返回 409 `SESSION_CHANGED`，数据库无改动。设备列表可传这个标记，传入后也执行一致性校验。普通组员仍返回 403 `FORBIDDEN`，未登录或会话过期仍返回 401。

| 方法和路径 | 请求 | 响应 |
| --- | --- | --- |
| `GET /api/devices/` | 当前会话 | 200，`{servers, devices}`。前者是已有服务器的名称，后者是管理列表。 |
| `POST /api/devices/register/` | `server`、`gpu_identifier`，可空的 `model` 和 `memory_gb` | 201 `{device}`。同一服务器、同一标识已登记时返回 409 `{code, message, device}`，其中 `code` 为 `DEVICE_ALREADY_REGISTERED`，提示「该服务器下的 GPU 已登记」，`device` 是未改动的原记录。 |
| `PATCH /api/devices/<id>/missing/` | 可提供缺失的 `model`、`memory_gb` | 200 `{device, filled_fields, unchanged_fields, message}`，按原 ID 返回当前资料。字段数组分别列出本次补入的值和与提交内容不同但保留的已填字段。 |

服务器名称和 GPU 标识必填，去掉首尾空白后按原大小写匹配，最长 100 字符。管理员可选已有服务器或在登记时输入新名称。两张不同服务器上的 GPU 可具有相同标识。型号最长 100 字符，型号和总显存可缺失并存为 `null`。文本字段为单行，内嵌换行符（含 Unicode 换行分隔符）返回 400 `INVALID_INPUT`。显存单位为 GB，填写时为 1 至 2147483647 的整数。

补填时跳过空值。在原型号已经填写、总显存缺失的情况下，同次提交不同型号和 `memory_gb: 24`，结果只补入显存，`filled_fields` 是 `["memory_gb"]`，`unchanged_fields` 是 `["model"]`，并提示「型号没改，保留原值」。补填接口只接收型号和总显存字段，提交设备身份字段会被拒绝。

未登录和会话失效分别返回 401 `AUTH_REQUIRED` 和 `SESSION_EXPIRED`。非管理员返回 403 `FORBIDDEN`，CSRF 校验失败返回 403 `CSRF_FAILED`。输入无效返回 400 `INVALID_INPUT`，补填的设备不存在时返回 404 `DEVICE_NOT_FOUND`。设备资料按显存筛选由故事 1.3 验收。

设备写请求送出后响应中断或缺少约定字段时，页面显示「结果还没确认，请先查看设备记录」。表单保留输入，管理员可点击「查看设备记录」重新读取当前记录。设备列表的服务器名称及每条设备资料都符合契约时，才允许再次提交。

重新确认身份暂时失败时，页面保留待确认提示，并在内存中保留原会话的草稿。身份未确认期间隐藏表单和设备资料，禁止查询设备及提交。确认仍是原会话后，可继续核对记录。会话已经替换或失效时，销毁旧会话的草稿。

对于需要 CSRF 校验的方法，Django 先校验 CSRF。校验失败时返回 403，通过校验后才检查请求方法是否匹配并在不匹配时返回 405。

## 按时段和显存查卡（1.3）

`GET /api/devices/search/` 通过同源会话 Cookie 认证，允许组员、GPU 管理员及兼任账号读取。无需 CSRF 令牌或 `X-Device-Session`。设备管理入口继续使用管理员权限。

| 查询参数 | 规则 |
| --- | --- |
| `min_memory_gb` | 必填。大于 0 的十进制数，单位 GB，可含小数，例如 `16.5`。 |
| `duration_minutes` | 必填。大于 0 的整数，单位分钟。 |
| `start_mode` | 必填。`now` 表示立即开始，`scheduled` 表示指定开始。 |
| `start_at` | 指定开始时必填。使用完整日期和时间，例如 `2026-12-31T23:30+08:00`。可提供秒及最多 6 位小数秒，须带偏移或 `Z`。立即开始时省略。 |

服务端在本次查卡的第一条 PostgreSQL 查询中建立只读快照并取 `queried_at`。立即开始取该时刻，指定开始须等于或晚于该时刻。`end_at` 等于实际 `start_at` 加所填分钟数。返回时间使用带偏移的 ISO 8601，页面按北京时间显示查询时刻和完整起止。占用与设备资料读取同一快照。快照前已经提交的登记与所查时段重叠时，查询返回用卡冲突。登记若在本次读取期间提交，本次仍读原预约占用，下次刷新读取已提交的用卡占用。

成功返回 200，包含 `queried_at`、`start_at`、`end_at` 和三个数组。`matches` 包含登记总显存大于等于门槛的设备，`missing_memory` 包含总显存为 `null` 的设备。两者的设备对象沿用管理接口的 `id`、`server`、`gpu_identifier`、`model`、`memory_gb`，其中 `id` 始终是原设备主键。`matches` 中每个设备还带有下文的 `availability`。`notices` 的每条提示包含 `code` 和 `message`，多项提示可同时出现。

以下响应对应北京时间 12 月 31 日 23:30 开始、使用 120 分钟的查询。

```json
{
  "queried_at": "2026-12-31T14:00:00+00:00",
  "start_at": "2026-12-31T15:30:00+00:00",
  "end_at": "2026-12-31T17:30:00+00:00",
  "matches": [{
    "id": 7, "server": "服务器 A", "gpu_identifier": "GPU-C", "model": "A40", "memory_gb": 24,
    "availability": {
      "status": "NO_KNOWN_CONFLICT", "label": "未发现已登记冲突", "waiting_count": 0, "reasons": []
    }
  }],
  "missing_memory": [],
  "notices": []
}
```

| 提示 `code` | 条件 | `message` |
| --- | --- | --- |
| `NO_DEVICES` | 无登记设备 | 暂无已登记 GPU，请联系管理员 |
| `NO_MEMORY_MATCH` | 存在已知显存的设备且全部低于门槛 | 未找到总显存满足要求的已登记 GPU，请修改筛选条件 |
| `DURATION_LIMIT` | 时长大于 480 分钟 | 预计使用时长超出申请限制 |
| `ADVANCE_WINDOW` | 开始晚于查询时刻加 7 天 | 开始时间超出提前预约窗口 |

缺显存的设备单列「资料待补充」。超过申请时长或提前预约窗口时照常返回查询结果。1.4 承接冲突和交接风险。

无效字段返回 400 `INVALID_INPUT`，包含 `message` 和 `field_errors`。`field_errors` 以查询参数名为键、以中文原因为值。指定开始已过去时，`start_at` 的错误为「请重新选择开始时间」。查询条件超出可表示的日期范围时，在相应字段返回错误。会话缺失或失效返回 401 `AUTH_REQUIRED` 或 `SESSION_EXPIRED`。方法检查沿用现有规则。需要 CSRF 校验的请求先校验 CSRF，通过后再判断方法并返回 405 `METHOD_NOT_ALLOWED`。字段校验失败或读取失败时页面保留输入，读取失败可重试。

## 查卡风险与重叠详情（1.4）

沿用 `GET /api/devices/search/` 的登录校验、查询参数、查询时钟和全局提示。所有显存匹配设备仍在 `matches`，沿用原设备 `id`。每张匹配卡增加 `availability`。`missing_memory` 仍返回基础设备资料。

| 字段 | 含义 |
| --- | --- |
| `status`、`label` | 主要状态和提示。按 `UNAVAILABLE`（设备不可用）、`CONFLICT`（存在已登记冲突）、`NEEDS_CONFIRMATION`（信息需确认）的优先级取最高一项。没有已知原因时为 `NO_KNOWN_CONFLICT`（未发现已登记冲突）。 |
| `waiting_count` | 当前状态为「等待中」的记录数。 |
| `reasons` | 按上述优先级排列的全部原因。每条有 `code`、`status`、`message`，同类多条逐项返回。 |

重叠原因携带 `period`（原始生效区间）和 `overlap`（相交区间），两个对象均使用 `start_at`、`end_at`，时间为带时区的 ISO 8601。区间含开始、不含结束。查询分别检查已确认预约、使用中的确认时段和有效领取预留。预留有效性按 `queried_at` 判断。及时进入领取处理的预留保留至处理结案或处理截止。实际释放时间等于或早于 `queried_at` 时，用卡记录已结束占用。等待记录本身只参与计数。

| 原因 `code` | 条件或详情 |
| --- | --- |
| `MAINTENANCE`、`FAULT` | 生效维护与目标时段重叠，或目标时段受当前故障影响。设备原因带 `period` 和 `overlap`，可附带 `detail`。未知故障恢复时间用空结束时间表示，并提示「恢复时间待确认」。 |
| `RESERVATION_OVERLAP`、`HOLD_OVERLAP`、`USE_OVERLAP` | 分别对应已确认预约、有效待领取预留及使用中确认时段的重叠。关联人员在允许组内查看时由 `person` 返回 `{id, name}`。 |
| `ESTIMATE_ELAPSED_UNRELEASED`、`CONFIRMED_END_UNRELEASED` | 当前用卡未释放，预计结束或确认结束在查询时已到。预计已到的原因在「信息需确认」类中置首。 |
| `ESTIMATE_MISSING`、`ESTIMATE_STALE`、`ESTIMATE_AFTER_START` | 当前用卡预计结束缺失、距独立更新时间达到 `backend/config/course.toml` 中配置的阈值（默认 120 分钟），或预计结束晚于目标开始。各条件独立展示。 |
| `RELEASE_PENDING_VERIFICATION` | 2.3 接入的释放待核实风险，含原用卡人和允许组内查看的联系方式。已登记释放但仍待核实的记录提示风险，不作为当前确认占用返回重叠。 |

当前用卡原因由 `person` 返回使用者 ID 和姓名，`period` 返回确认时段，`estimated_end_at` 和 `estimate_updated_at` 分别返回预计值及独立更新时间，可为 `null`。用卡原因和设备原因的 `contact` 指向当前使用者或对应管理员，包含 `user_id`、`name`、`value`。找不到对应账号时为 `null`，有账号但未登记组内可见联系方式时 `value` 为 `null`。两种缺失联系方式的情况均显示「待确认」。联系方式只从显式登记并允许组内查看的资料读取。

设备管理员读取 `Device.administrator` 关联的在用 GPU 管理员账号。联系值读取该账号或当前使用者账号的 `GroupContact.value`，并要求该记录显式设置 `visible_to_group`。本故事的验收通过隔离 PostgreSQL 库中的已提交夹具填入这些字段，正式的资料录入和相关业务写入由各自的故事接入。

## 从查卡结果发起用卡申请（2.1）

成功查询后，前端从 `matches` 取所选设备的 `id`，从该次查询输入取最低显存、时长和开始方式。风险状态随卡展示，任何风险级别均可打开核对表。`missing_memory` 无申请入口。查卡的超限提示随原值带入供调整。开始新查询或修改筛选条件时撤下旧结果和旧申请表。读取失败时保留筛选输入，重试立即查询时重新取服务端时间。表单撤下时取消仍在读取 CSRF 令牌的提交。

`POST /api/applications/` 接收 JSON，对组员及兼任账号开放。沿用同源 Django 会话和 `X-CSRFToken`。请求头 `X-Application-Account` 填打开表单的账号 ID，用于发现表单打开后换号；申请人始终从后端认证会话取得。

| 请求字段 | 约定 |
| --- | --- |
| `device_id` | 设备原主键，正整数。 |
| `min_memory_gb` | 大于零的十进制字符串，支持 `"16.5"`。 |
| `duration_minutes` | 正整数分钟的字符串。提交范围为 1–480 分钟。 |
| `start_mode` | `scheduled` 表示提前预约，`now` 表示立即使用。 |
| `start_at` | 仅 `scheduled` 必填，使用带时区偏移的完整日期时间，例如 `2026-12-31T14:00+08:00`。保留原时区偏移。开始须介于服务端收到提交的时刻和该时刻加 7 天之间，含两端。`now` 省略此字段，由服务端在入口取一次接收时间。 |

服务端将会话账号 ID、设备 ID、十进制显存、时长、开始方式、接收时刻及计算后的完整 `[start_at, end_at)` 传给复检调用点。提前预约和立即使用分别采用下文的 2.2、2.3 响应。

不合法请求返回 400 `INVALID_INPUT`，字段错误附 `field_errors`；缺失或无效会话返回 401 `AUTH_REQUIRED` 或 `SESSION_EXPIRED`；仅管理员角色返回 403 `FORBIDDEN`；CSRF 失败返回 403 `CSRF_FAILED`；当前账号与表单账号不一致返回 409 `SESSION_CHANGED`。CSRF 按现有中间件顺序校验。设备现况、冲突、交接和原请求恢复由相应后续故事验收。

## 提交并确认提前预约（2.2）

`POST /api/applications/` 沿用 2.1 的身份、CSRF 和表单字段。`scheduled` 增加必填 `request_id`（客户端生成的 UUID）。首次发送前浏览器按当前账号保存该编号和原参数。服务端按账号与原编号唯一保存原参数、服务端接收时刻、同卡受理序号及结案结果。2.10 接通后，同编号同参返回原状态/结果，异参返回 409 `REQUEST_ID_ALREADY_USED`，不重复受理；具体查询、重试和恢复语义见下文 2.10。

同一 GPU 按单 Web 进程统一受理入口的到达顺序固定位置、逐笔持久化；在先重叠请求未结案时，后到者留在「处理中」。等待不占用最终确认事务的锁。确认事务按 GPU、账号、相关业务记录及同类 ID 的顺序加锁，再按最新事实复检。预约和确认结果一起提交。7 天窗口按 `received_at` 计算，复检时开始已过则拒绝并提示「请重新选择开始时间」。超过窗口和时长分别提示「开始时间超出提前预约窗口」和「申请时长超限」。

原 `POST` 在线等待最终结果，页面在请求未结束期间显示「处理中」。收到明确结果后清理浏览器的待确认暂存。到浏览器请求超时或连接中断时，保留输入及原请求编号并显示「结果还没确认」，不自动重发。客户端停止等待不代表服务端已拒绝、取消或确认。

| HTTP / `code` | 正文及页面约定 |
| --- | --- |
| 200 `RESERVATION_CONFIRMED` | `request_id`、`sequence`、`message`、`reservation`。预约对象含 `id`、`device_id`、`server`、`gpu_identifier`、`start_at`、`end_at`。页面展示 GPU、确认时段和预约编号。 |
| 409 `RESERVATION_REJECTED` | `request_id`、`sequence`、`message`、`reason_code`、`conflicts`，字段拒绝可附 `field_errors`。每个冲突含 `code`、`message` 和 `overlap` 的 `start_at`、`end_at`。实例包括 `RESERVATION_OVERLAP`、`HOLD_OVERLAP`、`USE_OVERLAP`、`OWN_RESERVATION_OVERLAP`、`OWN_USE_OVERLAP`、`MAINTENANCE`、`FAULT`。页面显示原因及北京时间的交集并保留输入。 |

时间字段均为带偏移的 ISO 8601。交集按 `[start_at, end_at)` 计算。400 参数错误和 401/403 身份与 CSRF 错误继续沿用 2.1 的契约。

确认阶段遇到数据库错误时，服务端尝试重新读取原受理记录。已有结案结果时返回该结果。能够确定未确认时，结案为 `RESERVATION_REJECTED`，原因 `CONFIRMATION_WRITE_FAILED`，后续请求继续复检。数据库仍不可访问时，客户端按结果未知处理。

## 申请立即使用 GPU（2.3）

在同一 `POST /api/applications/` 使用 `start_mode: "now"`，同样必填 `request_id`，省略 `start_at`。沿用会话、CSRF 和表单账号校验。服务端采样一次接收时刻作为起点，用已验证的分钟数算结束。仍用同卡统一受理入口和账号隔离的原编号。此前已受理、未结案且与本次重叠的提前预约先结案，立即申请在确认事务外等待，然后按同一锁序与最新事实复检。

除 2.2 共用的设备、安排和交集判断外，立即使用检查前一位实际释放及核实状态。只有预计结束仍按未释放处理。前一位未登记释放或释放仍待核实时，返回交接受阻。实际释放或核实完成晚于接收时刻，返回「请重新提交立即使用申请」。本人跨卡使用在等待期间释放、可从记录确认的预留在等待期间到期时，仍检查申请接收后实际重叠的部分。用卡和核实问题的联系信息按 1.4 组内可见约定给出，否则显示「待确认」。

设备可交接后，在当前连续空档按登记时刻及序号选可容纳配置领取窗口和完整时长的等待者。有申请接收时已登记、复检时仍合格的等待者则拒绝立即占用。跳过者保持原顺序。2.3 阶段等待核对仅展示设备和时长；3.1 从该核对入口接入本人明确确认登记。AC-2.3-06 的新预留及站内通知随 3.2、3.3 接入。

| HTTP / `code` | 正文及页面约定 |
| --- | --- |
| 200 `USE_CONFIRMED` | `request_id`、`sequence`、`message`、`usage`。用卡对象含 `id`、`device_id`、`server`、`gpu_identifier`、`start_at`、`end_at`、`status: "IN_USE"`。页面显示「已登记开始」、GPU 和北京时间确认结束。 |
| 409 `USE_REJECTED` | `request_id`、`sequence`、`message`、`reason_code`、`requested_period`、`conflicts`。`requested_period` 是按接收时刻计算的起止。排期冲突沿用 2.2 的 `conflicts`，交接原因可附 `contact`，`waiting_option` 表示可以打开等待核对。页面保留输入。 |

在线结案继续由原 POST 返回，等待期间显示「处理中」。超时保留原 UUID 和参数，显示「结果还没确认」，不自动重发。回执及「使用中」状态同事务提交。查回与同编号重试沿用下文 2.10。

## 修改预约与换卡（2.4）

`GET /api/reservations/` 返回 `{reservations, devices}`。`reservations` 仅含会话组员本人的预约，使用 2.2 的预约对象字段，并附整数 `version`、`status`、布尔 `can_edit` 和 `min_memory_gb`（十进制字符串或 null）。`devices` 是可供选择的登记 GPU（`id`、`server`、`gpu_identifier`、`memory_gb`）。前端以北京时间显示，按 ISO 8601 带偏移提交。

读取无需 CSRF 令牌。浏览器可通过 `X-Application-Account` 提供当前页面的账号 ID，和会话不符时返回 409 `SESSION_CHANGED`。

`PATCH /api/reservations/{id}/` 接收 `request_id`（UUID）、`version`（读取时获得的整数）、`device_id`、`start_at`、`duration_minutes`（整数字符串），缺失预约最低显存时要求 `min_memory_gb`（十进制字符串）。服务端优先使用原申请最低显存，补填值在修改成功后随预约保存。会话须具有组员角色（含兼任），提交须有 CSRF 及 `X-Application-Account`。无此本人预约返回 404 `RESERVATION_NOT_FOUND`。7 天按服务端收到本次修改的时间计算，时长为 1–480 分钟。重复的账号请求编号按 2.2 返回 409。

目标 GPU 上的新预约、换卡和改期在同一入口按到达顺序受理，沿用 2.3 的立即申请串行复检。重叠的在先请求未结案时，后到仍在「处理中」；在先拒绝后重读最新事实。最终确认先按 GPU ID 锁原卡与目标卡，再锁账号和相关记录。锁内复检归属、版本、原预约仍有效且未到点或登记开始、新开始时间未过及 2.2 的目标约束；冲突计算只排除原预约本身。

成功 HTTP 200 `RESERVATION_CHANGED` 返回 `request_id`、`sequence`、`message` 和更新后的 `reservation`，同一事务更新预约和修改结果，沿用预约 ID 及原申请确认快照，版本递增 1。HTTP 409 `RESERVATION_CHANGE_REJECTED` 返回 `reason_code`、`message`、`conflicts`（沿用 2.2），可含 `field_errors`，已受理的请求附编号和序号。旧表单使用 `STALE_RESERVATION`，提示刷新并保留输入。刷新时保留用户改过的字段，未改字段取当前预约，请用户核对后再提交。原预约到点或已开始分别使用 `RESERVATION_STARTED_PERIOD`、`RESERVATION_ALREADY_STARTED`，预约状态关闭使用 `RESERVATION_NOT_EDITABLE`，页面保留填写内容并停用修改。失败时原预约和本次输入保留。请求超时显示结果尚未确认，保留输入并引导刷新当前预约，无自动重发。

刷新旧表单时，目标 GPU、开始时间和时长若由当前表单和已保存预约改成不同的值，页面逐字段显示「当前预约值」和「我的输入」，全部选择后才允许重新提交。双方值相同可直接合并。若另一页刚为旧预约补填了不同的最低显存，页面会显示两个值，请用户确认沿用已登记门槛。若修改收到 `CSRF_FAILED`，页面先隐藏预约列表与草稿再核对当前账号。确认切换时清除旧面板和草稿，按当前账号重新加载。

## 取消预约（2.5）

「我的预约」沿用 `GET /api/reservations/`，预约对象新增 `can_cancel` 及 `cancelled_at`（UTC ISO 8601 或 null）。`CANCELLED` 展示为「已取消」，保留同一预约 ID、原 GPU、原开始及结束时间。取消资格独立于改期资格。

`POST /api/reservations/{id}/cancel/` 接收 `{version}`（确认取消时读取的预约版本）。沿用组员会话、CSRF 和 `X-Application-Account`。仅允许本人，兼任按组员身份办理。找不到本人预约返回 404 `RESERVATION_NOT_FOUND`。按 GPU、账号、预约加锁，若原卡变化，以完整锁集重来。以锁后服务端时间判断，未登记开始且有效的预约到原开始后仍可取消，达到结束时刻返回 409 `RESERVATION_EXPIRED`。已登记开始返回 409 `RESERVATION_ALREADY_STARTED` 并提示「通过『结束使用』登记释放」。已改期或换卡的旧版本返回 409 `STALE_RESERVATION`，要求刷新后重新确认。其他未取消的无效状态返回 409 `RESERVATION_NOT_CANCELLABLE`。

HTTP 200 `RESERVATION_CANCELLED` 返回 `{code,message,reservation}`。以首次成功取消使用的版本或取消后的当前版本重提，返回首次取消快照与时刻。早于这次取消的改期或换卡版本仍提示刷新。首次在同一事务内标为 `CANCELLED`、记录取消时刻并推进版本，保持原预约 ID、时段与原申请确认快照。生效后查卡和申请复检不再计入该预约占用。预约可交接时同事务保存一条与预约唯一关联的匹配待办供提交后消费。有未释放、释放待核实、当前故障或生效中的维护时，取消仍成立，后续由设备恢复或真实释放触发匹配。本接口无预留或通知写入。客户端超时提示结果待确认，可刷新本人预约核对，无自动重发。

## 登记开始与宽限期（2.6）

`GET /api/reservations/` 的本人预约附 `can_start`、`start_pending`、`registration_deadline`、`recovery_at`、`started_at`、`start_decided_at`、`start_blockers`、`start_reasons` 和 `usage`。列表层返回 `server_time` 与 `start_processing_seconds`。时间字段使用带偏移的时间或 `null`。原因包含 `code`、`message`，需要联系时附联系人。页面区分「登记处理中」「使用中」「交接受阻」「受影响」「逾期」「未能开始」「已取消」，保留原预约时段。`usage` 附 `reservation_id`、设备、实际开始、确认结束、`estimated_end_at` 和 `estimate_updated_at`，未登记时为 `null`。2.7 交付预计结束更新及实际释放。

`POST /api/reservations/{id}/start/` 接收 `{request_id, version}`，可选带偏移的 `estimated_end_at`。编号为客户端 UUID，版本取本人预约面板，采用现有组员、会话绑定及 CSRF。登记窗口从原预约开始起。原开始加配置的 15 分钟、或从宽限期内受阻后的末项解除时刻重新计算 15 分钟，截止均以原结束为上限。已经结案的预约保持原结果。故障、维护、前序未释放或释放待核实按最新可见事实复检，持续到原结束记录全部适用原因。

登记有效接收须严格早于登记截止。核对本人预约和版本后，由一条 PostgreSQL 语句取得该预约的受理锁并记录服务端接收时间。受理保存接收时间、快照、请求状态和处理截止。处理截止为接收加配置的 30 秒与原结束的较早值。及时请求进入受理后即使记录尚未提交，扫描也在处理时限内保留预约占用。处理已超时且登记窗口仍开放时，新请求可重新受理。用 `python backend/manage.py scan_reservation_starts` 启动独立扫描进程，启动即补扫。验收单次补扫可附 `--once`。

成功返回 HTTP 200 `RESERVATION_STARTED` 及 `request_id`、`reservation`、`usage`、`message`。用卡绑定原预约，按最终确认时刻开始，确认结束为原预约结束。一笔事务写入预约、用卡及结果。确认写入的锁等待以剩余处理时限为上限，写完还须严格早于处理截止。到点回滚用卡、预约状态及成功回执，结案为 `START_PROCESSING_TIMEOUT`。服务端时钟回拨导致确认早于合法开始或收件时间时，拒绝该请求。

业务拒绝返回 HTTP 409 `RESERVATION_START_REJECTED` 及 `request_id`、`reason_code`、`message`，交接受阻时附 `blockers`。历史原因只保存联系人账号引用，列表和原回执按当前组内可见性读取联系方式。仍在复检的同编号请求返回 HTTP 202 `RESERVATION_START_PENDING`，含匹配的 `request_id` 和 `message`。页面收到后立即显示「登记处理中」。已从该回执或列表确认过处理中，随后列表显示处理已结束且 `can_start` 为真时，恢复「开始使用」。结果未知时从本人预约列表核对。

扫描遇到被锁定的 GPU、账号、预约或该预约的待处理受理行时，跳过本次候选。每一轮继续处理其他预约，下一轮检查仍满足条件的候选。

取消与开始互斥，均遵循 GPU → 账号 → 预约锁序。预约已经到登记截止、设备可交接且没有仍有效的及时受理时，即使扫描尚未处理，该预约也不能取消。仍有效的及时受理可以与取消竞争。取消先确认后原请求结案为失败。开始先确认只生成一笔用卡，取消提示使用「结束使用」。

## 更新预计结束与登记释放（2.7）

`GET /api/uses/` 返回 `{uses}`，包含本人通过预约登记和立即使用产生的用卡。列表使用组员会话和 `X-Application-Account`。用卡含 `id`、`device_id`、`reservation_id`、`server`、`gpu_identifier`、`status`、`start_at`、`end_at`、`estimated_end_at`、`estimate_updated_at`、`released_at`、`release_event_id`、`release_ready_at` 和 `remaining_extension_minutes`。立即使用的 `reservation_id` 为 `null`。时间用带偏移的 ISO 8601。`IN_USE` 表示使用中，`RELEASED` 表示已结束。

`PATCH /api/uses/{id}/estimate/` 接收 `{estimated_end_at}`，值为带偏移的时间或 `null`。只改预计值及其更新时间。服务端用原确认开始和当前确认结束计算剩余续用分钟数，已登记较晚的预约仍按原确认开始计算。成功返回 200 `USE_ESTIMATE_UPDATED` 和 `{message,usage}`。组内查卡显示确认结束、预计结束和预计更新时间，预计为空时提示「未填写，需联系确认」。

`POST /api/uses/{id}/release/` 接收空 JSON 对象。成功返回 200 `USE_RELEASED` 和 `{message,usage}`，`released_at` 为锁内服务端确认时刻。保留原用卡与时段，解除该笔实际占用。每笔新释放同事务保存一条唯一匹配待办。释放时可交接则记录 `release_ready_at`，仍有障碍时为 `null`。同笔释放重复提交返回原释放时间和原事件编号。历史释放若缺少原事件，重提仍返回原释放时间，事件编号为 `null`。队列分配、预留及通知由史诗 3 消费释放事件。

写接口复用组员会话、账号绑定和 CSRF。GPU、账号及用卡依次加锁，在锁内复查归属、组员资格和状态。找不到本人的用卡返回 404 `USE_NOT_FOUND`，用卡状态不允许该操作时返回 409。查卡设备的 `availability.handoff_window` 是所查范围内从查询起点开始的可交接空档，可能为 `null`。后续已确认预约、已生效维护和有效占用仍约束空档。

## 申请续用（2.8）

`POST /api/uses/{id}/extend/` 接收 `{request_id,expected_end_at,duration_minutes}`。编号为 UUID，expected_end_at 为表单读取的完整确认结束，时长为正整数分钟。入口固定 received_at，须严格早于当前确认结束。依 GPU、账号、用卡加锁后，复检新增区间及累计 480 分钟上限。预约迟到仍按原确认时长扣额度。

成功 200 USE_EXTENDED，含 message、request_id、received_at、decided_at、usage、approved_minutes、confirmed_duration_minutes。业务拒绝 409 USE_EXTENSION_REJECTED，含 reason_code、message、conflicts、remaining_extension_minutes 及原请求信息。重叠列具体来源和交集。等待提示「已有组员等待此 GPU，暂不能续用」，故障提示「设备故障」，超限提示「按时长限制最多还可申请 N 分钟」。会话、CSRF、账号绑定及本人资格沿用 2.7。

同编号同参返回持久原结果，异参 409 REQUEST_ID_ALREADY_USED。编号按账号唯一，绑定用卡、确认结束时间点及分钟数；成功和业务拒绝都保存原回执。旧 expected_end_at 返回 STALE_USE_END，提示刷新并保留分钟数。丢响应显示结果还没确认，浏览器按账号、用卡与请求编号分别保存原参数，结案只清除本笔。修改参数重提使用新编号，先前未知请求仍可核对。重试准备阶段读取 CSRF 失败时沿用原编号。已释放的用卡仍提供旧请求核对入口。确认历史回执后重新读取当前用卡事实。

列表和成功 usage 增加 `initial_confirmed_end_at`、`initial_confirmed_duration_minutes`、`approved_extension_minutes`、`confirmed_duration_minutes` 和 `remaining_extension_minutes`。初始结束兼容旧记录，在首次获批续用时持久保存。初始时长以原预约开始或立即使用确认开始为起点。`conflicts` 中的 `source` 含 `type`、`id`、`device_id`，`overlap` 只列新增区间的实际交集。拒绝的 `reason_code` 还包括 `EXTENSION_DEADLINE_PASSED`、`USE_NOT_ACTIVE`、`DURATION_LIMIT`、`WAITING_PRIORITY` 和对应冲突来源码。恰好截止不进入冲突复检，等锁超过结束但及时收到的请求仍按接收时刻判断。续用后更新预计与登记释放继续使用 2.7 入口。

历史确认时长若含零碎分钟，初始和累计分钟数保留实际数值，剩余额度按实际确认区间扣减后只取完整分钟。结束越过支持的日期上界时，持久拒绝原因为 END_OUT_OF_RANGE，原时段保持原值。同一编号参数已绑定的终态冲突会清理本笔不匹配的恢复参数。其他页面续用后，旧预计或释放表单的回执沿用稳定来源校验，并展示服务端当前确认结束。

## 到期未释放与站内提醒（2.9）

到当前确认结束仍未释放时，保留使用中与原确认结束，通知当前使用者。下一笔有效预约到点并因未释放受阻时，通知预约者原因「前一位尚未登记释放」和可见联系人，同时通知管理员。暂无受阻预约时，确认结束满 15 分钟仍未释放才通知管理员核实。扫描锁内读取最新确认结束和释放，重复或重启补扫沿原事件去重。恢复宽限沿用 2.6 的最后障碍解除时刻和原结束上限。

管理员优先取 Device.administrator 对应的在用 admin。关联缺失、停用或失去角色时，按用户确认通知全部在用 admin。名单按当前有效账号判定。通知按接收人与业务触发事实持久去重，保存触发和生成时刻。

GET /api/notifications/ 返回 200 {server_time,notifications}。GET /api/notifications/{id}/ 返回 200 本人单条及当前记录、联系人与处理入口。通知含 id、kind、message、created_at、trigger_at、device、usage_id、reservation_id、record（type、id）及 entry（type、label）。会话、当前账号绑定沿用已有读取接口，其他人的通知返回 404，GET 只读。联系人读取当前已登记且允许组内查看的资料，撤回后隐藏，缺失显示「待确认」。

使用者入口打开对应本人用卡并登记释放，预约者入口打开对应预约核对交接及恢复后的开始使用，管理员入口打开关联记录的只读交接核对页。入口类型及业务记录 ID 随通知返回，实际核实和代登记写入由 4.4 接入。

通知枚举及入口绑定如下。`device` 含 `id`、`server`、`gpu_identifier`，每条通知均保存 `usage_id`，只有交接受阻类通知带非空的受阻 `reservation_id`。

| `kind` | `record.type` / `record.id` | `entry.type` | 当前接收资格 |
| --- | --- | --- | --- |
| `USE_OVERDUE` | `use` / `usage_id` | `release` | 本人组员 |
| `RESERVATION_BLOCKED` | `reservation` / `reservation_id` | `reservation` | 本人组员 |
| `ADMIN_BLOCKED` | `handoff` / `usage_id` | `handoff_review` | 接收通知的有效管理员 |
| `ADMIN_OVERDUE` | `handoff` / `usage_id` | `handoff_review` | 接收通知的有效管理员 |

单条响应沿用通知字段，并增加 `current_record: {type,id,usage,reservation,read_only}`。`usage` 使用 2.7/2.8 的当前用卡对象，`reservation` 使用 2.6 的当前预约对象或 `null`。`type`、`id` 与通知的 `record` 完全一致；管理员 `read_only` 为 `true`。`contact` 读取关联使用者当前的在用账号与组内可见联系方式，隐藏值用 `null`，页面显示「待确认」。撤回联系方式或停用账号后，旧通知也按当前资料隐藏。

两个读取接口均可携带 `X-Application-Account`，不符返回 409 `SESSION_CHANGED`；匿名或失效会话沿用 401。本人通知还需符合当前组员或管理员角色，其他人、已撤销所需角色或不存在的通知统一返回 404 `NOTIFICATION_NOT_FOUND`。GET 不写通知或业务状态。无有效管理员时持久保留已触发的待投递事实，之后补扫仍沿原触发时刻投递，生成时刻取实际生成通知的时间；当前记录显示补扫读取到的最新状态。

启动补扫时，若前位持续未释放，且记录足以证明某已结束预约在原开始时受该用卡阻挡，仍补建该预约的关联提醒，触发时刻为原预约开始，详情展示当前结案状态。此历史提醒不把已结束预约算成当前受阻预约，不改变满 15 分钟核实提醒的判断。

## 查询原请求、同编号重试与重启恢复（2.10）

适用本人 `scheduled`/`now` 申请。客户端首次发送前按当前账号保存 UUID 和完整原参数，每个未知请求独立保存。已受理的重试沿用原接收时刻、原同卡顺位和原时段，不再次分配顺位；成功和拒绝均以持久结果为准。原预约后来被改期/取消、原用卡后来续用/释放，查询仍返回原业务编号和原确认快照；页面将其标为原结果，再刷新当前业务列表。联系方式按当前明确登记且允许组内查看的资料重读，撤回或账号停用后隐藏。

| 接口 | 行为 |
| --- | --- |
| `GET /api/applications/{uuid}/` | 当前组员/兼任账号查询本人原记录，只读 200。对象含 `request_id,sequence,start_mode,status,original_payload,received_at,start_at,end_at,recovery_started_at,recovery_deadline,result`；status 为 PROCESSING/CONFIRMED/REJECTED，处理中 result=null。 |
| `POST /api/applications/{uuid}/retry/` | 必须存在本人原记录，提交缓存原参数（含原 request_id），按当前会话、CSRF、X-Application-Account 校验。终态返回原回执及原 HTTP 200/409；处理中立即返回 202 APPLICATION_PENDING，message「处理中」，带原编号、顺位和时段，不重复生成业务。 |
| `POST /api/applications/` | 首次受理仍按既有规则。本人已存在的同编号同参同样返回原状态/结果；异参 409 REQUEST_ID_ALREADY_USED，不返回原参数，不重算立即使用开始。 |

本人不存在与他人记录统一 404 APPLICATION_NOT_FOUND，无原内容和新业务。仅管理员 403；匿名/失效会话 401；当前账号不符 409 SESSION_CHANGED；写操作须 CSRF。查询不会推进处理状态。未找到服务器记录不等于已确定未送达：保留原编号/输入，页面允许用户把本人缓存原参数与原编号再次发给首次受理入口，不能自动生成新编号。明确终态只清本笔缓存，网络、身份、CSRF 准备失败或未知回执均保留；身份未确认先隐藏，换号不展示或提交旧账号请求，迟到响应不能恢复旧页内容。

首次提交已明确返回 400 字段错误且尚未受理时，清除该未受理条目，表单输入保留。查询/重试已有受理或结果未知的原请求时，即使收到 400 也保留缓存，不能据此抹掉可能已生效的原申请。原编号重试仍返回不可变终态；明确拒绝后另发新申请使用新 UUID，并重新检查最新事实。恢复拒绝时同样展示具体交集、当前允许的交接联系人及等待选项；从 3.1 起，等待核对可由本人另行明确确认入队，查询原申请本身不入队。

后端恢复且数据库可访问时自动识别已保存的孤儿申请。提前预约从该恢复时刻起固定 30 秒窗口并持久保存，查询、重试、扫描或再次重启不能续期。活跃处理者不能因另一扫描进程启动而被当作孤儿；丢失处理归属的旧处理者不得最终提交。原先序重叠申请未结案时，后到仍处理中，最终确认锁内再次查先序，不让抢锁改变优先权。

恢复满 30 秒仍未确认，原提前预约持久结案为「处理超时」；超时查询/重试始终返回该结果。迟到复检及等锁/实际写入等待跨过截止，不能新增预约。过期在先申请不阻止后续仍符合条件者。立即使用孤儿沿原时段复检，交接不满足或原时段已过按 2.3 规则拒绝，不按恢复/重试时刻补记开始。共同受理表中的孤儿修改请求保持原版本及既有失败语义，不得悬挂堵住后续申请；本次不增加修改恢复界面。取消、登记开始、释放与续用保留各自原记录幂等规则。

## 3.1 主动入队与本人名额

`POST /api/waits/`：JSON 为 `request_id`（规范 UUID）、`device_id`（正整数）、`duration_minutes`（正整数或十进制整数字符串，上限由 `application_max_duration_minutes` 配置，默认 480）。不接受账号、登记时间、序号、状态等客户端裁决字段。会话须为当前有效组员或兼任账号，显式 CSRF 及 `X-Application-Account` 必须与会话账号一致；仅管理员 403，匿名/失效 401，绑定不符 409 SESSION_CHANGED。使用与现有业务相同的会话/CSRF 防护。

打开选项不发写请求。确认时按 GPU→账号→等待/回执加锁，在锁内检查当前资格、设备、时长和本人全组名额。`WAITING` 等待中、`READY` 待领取、`PROCESSING` 领取处理中、`AFFECTED` 受影响均占名额。旧记录的空元数据也不豁免名额；结案/取消不占。目标卡当前生效、已到开始且未到结束的维护，或尚未恢复的当前故障拒绝；故障详情带已登记原因，恢复未知显示「待确认」。未来维护、未生效方案、普通占用、未释放、释放待核实及短空档本身不阻止入队。后续维护/恢复写入沿 4.3 联验。

成功 HTTP 201 `WAIT_JOINED`，`message: 已加入等待`，含原 `request_id`、`wait`（`id`、`device_id`、`server`、`gpu_identifier`、`duration_minutes`、`status: WAITING`、`registered_at`、`sequence`）。`registered_at` 是锁后成功登记时间，带时区 ISO8601；新序号严格大于目标 GPU 历史及本人跨卡历史（含已结束记录）序号，不承诺连续或等于当前队列位置。登记及原回执同事务提交。等待不产生占用或预留，查卡只按 WAITING 更新人数。

参数错误 400 `INVALID_INPUT` 含 `field_errors`，没有登记。业务拒绝 409 `WAIT_REJECTED`，含原 `request_id`、`reason_code`、`message`，可带当前设备原因；名额占用为 `WAIT_QUOTA_OCCUPIED`，提示「已有等待占用名额，请先取消原等待」；维护为 `MAINTENANCE`，提示「维护」及不能加入；故障为 `FAULT`，提示「设备故障」及登记原因；设备缺失为 `DEVICE_NOT_FOUND`。所有拒绝保留 GPU 和时长，不重新排序旧记录，不提前提供尚未实现的取消按钮。

以账号+UUID 持久保存原参数及成功/业务拒绝结果。同号同参重放原 HTTP/JSON，成功登记 ID、时间和序号不变；同号异参 409 `REQUEST_ID_ALREADY_USED`，无原内容。本人终态在当前有效组员资格校验后直接只读重放，不等待 GPU 业务锁；新请求仍按 GPU→账号锁序并二次查原回执。时间/设备/当前时长上限变化不改变原终态。UUID 查回路径及响应采用小写规范值，原参数及缓存保留最初 UUID 大小写，重试按严格原参数发送。恢复后明确新登记换 UUID。锁等待或丢响应未知时保留原号与参数，不能改为另一编号自动重发。

时钟异常（用户 2026/11/18 决定）：在 GPU/账号锁内读取目标卡及本人历史登记时间后采样服务端当前时间；若不能严格晚于相关历史登记，暂不创建等待或终态回执。返回 HTTP 503 `WAIT_CLOCK_UNCERTAIN`，说明「服务器时间暂不能确认排队顺序，暂未登记，请保留原编号稍后重试」，并携带本人 `request_id`。前端保留原编号/参数，不把它当成功或最终拒绝；恢复后使用原编号重新复检。已保存的原终态先重放，不因时钟变化改结果。不能为了过校验写入晚于真实服务端时钟的逻辑登记时间。

`GET /api/waits/`：本人组员等待历史及当前名额，只读 HTTP 200 `{server_time, waits, application_max_duration_minutes}`，最后一项为当前集中配置的正整数上限，供新等待表单读取及校验，默认 480。列表字段沿 `wait`，允许历史 `registered_at`、`sequence`、`duration_minutes` 或原请求编号为空；新登记字段完整，历史时长及原确认回执不受当前上限过滤。只列当前账号，不接受其他账号过滤。`GET /api/wait-requests/{uuid}/`：本人原入队回执，只读 HTTP 200 `{request_id, original_payload, result}`，成功和业务拒绝均可查。无记录与他人统一 404 `WAIT_REQUEST_NOT_FOUND`。原号重试沿 POST 同一原参数，不另外新建登记。新表单明确无效时长在保存编号/请求前提示并保留可编辑输入；已有未知请求保留原号，超出当前上限且尚未查回的请求仍可继续只读查询。

页面按当前核实账号分区保存未知入队请求；查询/重试须核对原编号、设备、时长、原时间及序号。只在当前身份/代次接纳合法终态后清本笔缓存，并刷新本人等待和查卡；网络、未知或损坏回执保留原号，身份待核对先隐藏，换号移除旧内容且忽略迟到响应。普通及恢复拒绝入口均可打开核对并明确确认。匹配及真实预留/领取通知由3.2–3.3提供；领取和取消写入留3.4–3.5，联验清单按阶段保留。

## 3.2 空档匹配与未分配候选（内部服务）

`devices.matching.select_candidate(device_id, checked_at, waiting=None)` 读取实际复检时刻起的连续空档。未释放（即使确认/预计结束已过）、释放待核实、当前故障或当前已生效维护不允许交接；当前确认预约/有效预留占据起点则没有空档。后续确认预约、有效 READY/PROCESSING 领取预留、有效占用及已生效维护截断空档；拟维护、已结束/已恢复事项不截断。空档结束为 `null` 表示没有已知后续边界。

仅 `WAITING` 参加候选选择；4.5已生效改序后按有效优先投影，否则按原 `registered_at, sequence, id` 升序。缺失/不完整登记元数据保留待确认，时长放不下保序跳过；未改变状态、原登记时间和序号。当前申请时长上限只校验新入队，既有合法完整等待保留原登记正整数时长并继续匹配，不因降低上限而变为元数据缺失；普通选择、原事件、补扫及立即申请原收到时刻边界使用同一规则，原回执重放不变。比较使用集中配置 `CLAIM_WINDOW` 加完整原申请时长，恰好放下合格，例如原登记240分钟、上限由480降至120后，领取窗口10分钟，遇250分钟空档仍合格，249分钟则保序跳过。本人跨卡领取复检属于 3.4，不增加候选所有人过滤。

返回 `{code,checked_at,gap_start_at,gap_end_at,candidate_id,skipped,allocated:false}`。`code` 为 `CANDIDATE_SELECTED`、`NO_ELIGIBLE_WAIT`、`HANDOFF_BLOCKED`、`GAP_OCCUPIED` 或 `MATCH_CLOCK_UNCERTAIN`；`skipped` 项为 `{wait_id,reason}`，原因 `DURATION_DOES_NOT_FIT` 或 `METADATA_NEEDS_CONFIRMATION`。时间为带时区 ISO8601；候选/已知边界不存在使用 `null`。这是后端内部结果，不新增面向组员的领取接口。

## 3.3 领取机会的原子发布与本人只读核对

生产入口 `process_event`、`refresh_handoff`、`scan_matching` 在完整GPU→相关账号（含候选人）→业务行锁集内重新采样时间、复检可交接状态和完整窗口，通知写入后还会再次取最终发布时间复检。`ClaimAllocation`、唯一 `ClaimHold`、唯一 `ClaimNotification` 和 `DeviceWait.READY` 同事务生效。原等待登记时间、序号、时长与原加入回执不变。当前有效组员方可新分配，失去资格者保留原队列/名额并保序跳过；纯3.2选择器仍只是候选计算，本人跨卡时段冲突留3.4领取复检。

发布结果为 `CLAIM_PUBLISHED`、`allocated:true`，含 `allocation_id,hold_id,notification_id,visible_at,expires_at`。`window_seconds` 在每笔分配持久保存，默认600，改为720只影响新分配。预留从 `visible_at` 到 `expires_at + 原申请时长`，参与查卡、提前预约与立即申请的实际重叠冲突。首次可见为原子发布后本人接口可读的服务端时间，不按首次页面打开/GET重置。

每个释放/取消/立即拒绝事件仅一个 `MatchHandoff`。立即原受理事务只保存原收到时刻边界内的候选，拒绝提交后重新取得完整锁集发布；既有有效预留冲突沿 `HOLD_OVERLAP` 返回。其他来源已发布同一候选时，原立即交接关联原分配。已发布来源永久重放原编号、首次可见时间和截止。通用扫描可更新当前分配，过期旧预留不阻塞下一轮；旧等待名额和超时结案留3.5，不能在3.3偷偷释放。

通知确定失败整笔分配回滚，原业务释放/取消/拒绝回执不受影响，原事件供重试、补扫和重启恢复。扫描逐卡使用非阻塞完整锁集，锁忙返回 `MATCH_BUSY/GPU_LOCKED`。明确的 `ClaimPublicationError` 通知失败返回 `NOTIFICATION_FAILED`，可重试数据库故障返回 `DATABASE_ERROR`；这两类已处理失败继续其他卡，`--once`随后非零退出。表结构、约束及其他编程异常原样抛出；最终发布时间资格变化返回 `PUBLICATION_RECHECK_CHANGED` 留原事件重试。省略 `--once` 默认每秒重扫。未来时间事实导致 `MATCH_CLOCK_UNCERTAIN` 暂停该卡新匹配/立即，提前预约仍正常受理。

`GET /api/waits/` 沿本人认证/会话绑定，返回 `{server_time,application_max_duration_minutes,waits}`。每项新增 `allocation:null|{id,wait_id,device_id,server,gpu_identifier,duration_minutes,status,visible_at,expires_at,window_seconds,start_at,end_at,notification_id,notification,detail_url,eligible_since}`；时间均带偏移ISO8601。列表基础等待和关联预留/通知使用同一只读一致快照，不能混合旧WAITING与新通知；服务端时间在结果构造后取。

`GET /api/claim-allocations/{id}/` 返回 `{server_time,allocation,within_window,message}`，仅本人当前组员可读，他人/不存在统一404 `CLAIM_ALLOCATION_NOT_FOUND`；会话绑定不符409 `SESSION_CHANGED`，不接受账号/筛选参数，POST不提供。`within_window`要求原分配active、预留READY且 `visible_at <= now < expires_at`，仅核对信息，尚未登记开始。GET永不更改发布时间/截止或业务状态。

「我的等待」按请求起点安排至少1秒间隔的自动读取；慢请求完成后立即补读，仍不重叠，2秒慢响应可接纳；显示GPU、分配编号、指向本次分配的详情入口及原截止/窗口。损坏或失败读取隐藏旧资格；身份未核实隐藏，旧身份迟到响应不会覆盖新账号。页面显示绝对领取截止与按服务端时间加浏览器单调时间推进的当前时间；列表/详情读取的全部单调请求耗时保守计入响应年龄，旧慢响应不能延后窗口；已打开详情也随该时钟核对窗口，过期或最新状态不可领取时撤下“窗口内”提示，最终截止仍以持久服务端时间裁决。

`eligible_since`保存最后一道实际障碍解除事实（释放/核实、已生效维护结束/故障恢复、当前预约结束或取消），不使用首次补扫now。原释放 `ready_at`保留原回执事实；受阻释放原值为null时，恢复后的最新起点只记入handoff/allocation的`eligible_since`，不改写原释放回执。取消从未阻挡当前交接的未来预约不会重置起点。NFR005计至浏览器完整展示GPU、入口和截止，含通知失败重试及渲染；≤5秒达标，6秒/未生成不达标，无合格者单列原因。3.3真实Chromium证据及原始表快照见故事卡证据目录；3.4/3.5/4.3/4.4写入保持后续。


## 3.4 本人领取与原分配结果

`POST /api/claim-allocations/{id}/claim/` 仅接受空 JSON 对象 `{}`。要求当前有效 member（兼任可用）、会话、CSRF 和 `X-Application-Account` 等于当前账号；其他账号分配返回404，禁止改写设备、账号或原时长。分配 ID 是幂等身份，重复提交、并发和丢响应重试复用同一结果，不生成第二条用卡。已有成功领取后取消服务仍返回原成功结果，并提示通过「结束使用」释放。

- 200 `CLAIM_CONFIRMED`：`allocation_id`、`outcome: CLAIMED`、`wait_id`、`wait_status: CLAIMED`、`decided_at`、`message`、`usage`。usage 提供原唯一用卡 `id`、GPU、实际 `start_at/end_at`、`estimated_end_at`（初始null）及 `status: IN_USE`。实际时段为确认时刻加完整原申请时长，原hold发布区间和原通知窗口保持不变，等待名额释放。预计结束和释放沿既有用卡接口。
- 202 `CLAIM_PENDING`：`allocation_id`、`message`、`received_at`、`processing_deadline`，前端直接显示「领取处理中」。合法接收必须 `visible_at <= received_at < expires_at`，独立 `claim_processing_seconds` 默认30秒，截止严格不含等号，重试不延长。原领取截止经过时，及时请求在处理时限内保留预留；尚未落库的合法入站也使用同一有界保护，同卡预约/立即使用/登记开始不能穿透。
- 409 `CLAIM_REJECTED`：`allocation_id`、`outcome`、`wait_id`、`wait_status`、`decided_at`、`message`，冲突另含 `conflicts`，每项含 `code/message/source/overlap`。`CLAIM_CONFLICT`、`HANDOFF_BLOCKED`、`CLAIM_PROCESSING_TIMEOUT`、`CLAIM_CLOCK_CHANGED`、`CLAIM_ELIGIBILITY_LOST` 保原登记时间/序号回WAITING；`CLAIM_EXPIRED` 结束等待释放名额；`CANCELLED` 取消；`MAINTENANCE/FAULT` 结束资格并标AFFECTED，保原序及名额。共享结案先成功确认者固定原终态；迟到复检和旧超时不得覆盖它或改动新分配。

`GET /api/claim-allocations/{id}/` 保持只读，校验当前角色、归属和可选账号绑定。返回 `server_time`、原 `allocation`、`within_window`、`processing`、`result`（待领取/处理中为null，终态为原完整回执）、`message`。allocation 新增 `received_at/processing_deadline/outcome/result`，原通知、首次可见、截止、窗口、发布hold区间继续可核对。GET不执行超时或维护结案；`scan_matching` 使用共享写服务补扫、恢复和后续匹配。损坏响应或网络未知时，页面保留原分配，提供原结果核查及同分配重试，核对前不宣告成功。

3.3已保存 `active=false` 但没有结案原因/时刻的历史分配，迁移保留原hold、通知和窗口，明确标 `LEGACY_CLOSED`。其原结果为 `CLAIM_LEGACY_CLOSED`，`decided_at`、`wait_status` 为null，消息说明历史原因和时刻待确认；GET只读，重复POST返回409原未知终态，不推断已领取、取消或超时，也不生成用卡或伪造结案时间。

取消及维护/故障在本故事仅实现共享服务联验；真实取消页面和完整维护入口仍属3.5、4.3。同空档本人冲突抑制持久保存原等待、实际交接机会和因果来源；来源仍有效且仍重叠完整时段时不重复通知，字段改期/续用仍按当前事实复检，取消或移出冲突后恢复原序资格。

确认事务先取得完整业务锁及可能阻塞的写锁，再固定最终确认时刻，重新检查该时刻起的完整原时长，原子保存一致的用卡起止和结果。等待写锁未超时也不能沿用较早的拟确认时刻；新出现的尾部冲突须回滚临时用卡。原`received_at/processing_deadline`不因此后移。时钟回拨前已登记的用卡即使看起来晚于当前时刻，仍按完整区间参与冲突。

页面发送前按账号保存未确认原分配的核对信息；合法202同时保存已知受理时间和处理截止。超时出现新分配后重载，仍可核查旧分配；缓存不授予领取资格，真实读取并验证原终态后才清理。换号只读当前账号前缀，损坏缓存提示待核查。成功时刻须不早于原发布时刻，已知受理/截止时还须`received_at <= decided_at < processing_deadline`；已知原时间不能被后续反馈延长或改写，矛盾回执继续保留为结果未知。

allocation的`notification`保留原发布通知文本，结案消息单独由`result.message`返回；原领取回执用于追溯，后续续用、预计结束及释放以当前「我的用卡」为准。

## 3.5 本人取消等待与超时

POST `/api/waits/{wait_id}/cancel/`：`request_id` UUID、`expected_status`（WAITING/AFFECTED/READY/PROCESSING）、`expected_allocation_id`（页面最新分配ID或null）。当前member/兼任、本人归属、会话/CSRF/账号绑定；他人或不存在404，仅admin403。原取消编号按账号唯一并绑定原目标及参数，同号改参409 `WAIT_CANCEL_REQUEST_ID_REUSED`，同号重试原结果。GET `/api/wait-cancel-requests/{request_id}/`只读本人原参数及结果，未知404可原号原参数重试。

写入仅接受上述三个 JSON 字段；禁止客户端指定账号、GPU、时长或裁决时间。READY/PROCESSING 的原分配ID必须为正整数；WAITING/AFFECTED 没有分配历史时必须显式传 null，有历史时传最新历史ID。快照中的 READY 与 PROCESSING 可在同一分配内竞争。元数据缺失的历史等待仍可取消。无效输入400 `INVALID_INPUT`，目标不存在或非本人404 `WAIT_NOT_FOUND`，原查询不存在或非本人404 `WAIT_CANCEL_REQUEST_NOT_FOUND`。会话失效401、CSRF/资格403、账号绑定不一致409 `SESSION_CHANGED`。

原查询200对象为 `{server_time,request_id,wait_id,original_payload,result}`；`original_payload`保留最初三个字段，`result`是不可变的原业务回执。GET不创建回执、不结案、不匹配；查询参数不接受账号或筛选条件。未找到原号不能推断取消已成功或确定未送达。

历史等待/关联分配的申请时长为null时，等待列表及取消恢复仍可识别原编号、窗口、预留和通知；页面显示资料待确认并允许本人取消。领取详情、领取提交及领取恢复缓存继续要求已核实的正整数完整时长，不从null推断用卡时段。

READY/PROCESSING绑定原有效分配，首终态胜出；领取先确认保原用卡，提示通过『结束使用』登记释放。旧分配已到期/超时/维护结案，旧取消沿原结案，不能影响新分配。WAITING/AFFECTED没有有效分配时取消当前等待，锁后若新资格已发布或历史快照跨轮，返回刷新提示。原加入回执、通知、发布区间和历史分配终态不改。

200 `WAIT_CANCELLED`，409 `WAIT_CANCEL_NOT_APPLIED` 或 `WAIT_CANCEL_STALE`；回执含`request_id/wait_id/expected_status/expected_allocation_id/decided_at/message/wait_status`及适用原`allocation_result`。取消事实与原结果同事务提交；重复新号也不得重复释放或发起生效匹配。无分配历史取消若缺原时刻明确待确认，不伪造时间。页面独立按账号保存原取消号/快照，未知查询或原号重试，真实终态校验后清理；不清除原领取/加入缓存。换号先隐藏并核对身份。

`allocation_result`完整复用原分配的持久终态；领取先确认时为原 `CLAIM_CONFIRMED`（含原用卡），取消回执自身为409且 `wait_status: CLAIMED`。历史取消时间未知时 `decided_at:null`，消息明确未知。实际取消只有一条 `WaitCancellation`；它独立拥有唯一匹配来源，业务提交后重取完整候选账号锁集处理，忙卡、通知失败或进程退出后由扫描补做。原来源发布成功后保留原分配结果。无分配取消从未解除真实障碍，不把取消时间当作新的可交接起点。

领取截止无及时请求：领取超时，原hold和名额均0，新登记新顺序。及时请求满原持久处理截止：处理超时，原hold0、原序WAITING占名额1；后续重新分配不改旧结果。截止含等号均不能确认，及时尚未落库的入站有界保护继续有效。扫描沿`scan_matching`默认1秒及--once，单卡忙/失败隔离、重启补扫；维护先结案后旧任务沿原原因，迟到结果不能重占卡。GET不执行结案。

领取预扫描按GPU整事务取得完整账号和业务行锁集；忙卡跳过，结案异常使该卡事务全部回滚并返回 `CLAIM_SETTLEMENT_FAILED`，本轮不再对该卡发布。其余GPU继续；`--once`遇此码、`DATABASE_ERROR`或`NOTIFICATION_FAILED`均非零诊断退出。下一轮及重启仍依据持久截止重试。

## 4.1 只读计划维护影响预览


POST `/api/maintenance/preview/`，仅当前admin/兼任，复用admin_api(POST)：真实CSRF中间件、X-CSRFToken、X-Device-Session必需，普通member403，失效会话401，旧绑定409 SESSION_CHANGED。不改变组员本人列表权限，不向响应加入电话/邮箱。

JSON严格只收`device_id,start_at,end_at,reason,adjustments`。前四项必填，adjustments默认[]；目标ID为正整数（拒绝bool），起止是带时区ISO8601且end>start，原因去两端空白后1–1000 Unicode字符，可多行、不得NUL/非法Unicode。维护预览不套申请7天/480分钟，过去/跨年/长时段亦可只读分析，不能被当成可生效。

每条adjustment收`reservation_id,start_at,end_at`，可带`device_id`指拟改目标卡，不传沿原卡；拒绝多余字段、重复reservation_id、无效时段/ID。原记录必须仍为维护目标GPU上的CONFIRMED预约；真实成员、原设备/时段/版本从服务器读取，不能传入伪造before/owner。目标卡须存在。仅展示假设，不检查或承诺其未来可被批准，不代办修改/缩短/换卡。可多条，不静默只显示第一条。保存时最新复检及原版本确认留4.2。

200完整结构：`{server_time,preview_only:true,device,maintenance:{start_at,end_at,reason},reservations:[],uses:[],holds:[],waiting:[],adjustments:[],handoff_blockers:[]}`。device沿device_data。前三类每条含`id,device_id,person:{id,name},start_at,end_at,overlap:{start_at,end_at}`；预约额外version/status，用卡保留实际释放/预计信息但确认交集只用确认start/end，预留额外status/visible_at/expires_at/processing_started_at/processing_deadline_at/allocation_id（可null）。同类ID唯一，按原开始/ID稳定排序；全部符合的记录都列出，不截断。

waiting只列目标卡WAITING，按服务端当前有效顺序（已有4.5改序投影优先，未改序时按原registered_at/sequence/id），保留历史null时长/时间/序号；含id/person/status/registered_at/sequence/duration_minutes，不授予新顺序，不预测未来能否匹配。READY/PROCESSING通过有效预留列出，不重复作为等待人数。

adjustments每条`{reservation_id,person,before:{device,version,start_at,end_at},after:{device,start_at,end_at}}`，before为同一快照当前原值。即使拟改已避开维护，也保留原重叠列表，不伪装已改。handoff_blockers单列未释放及释放待核实（包括确认已结束但未释放）记录编号/人/原确认时段/原因，不把预计结束当实际释放，不虚造与维护的确认交集。

400 INVALID_INPUT与字段错误，目标卡404 DEVICE_NOT_FOUND，原拟调整预约已非本卡CONFIRMED或不存在404 RESERVATION_NOT_FOUND；读取失败503 PREVIEW_UNAVAILABLE。HTTP方法405。失败不返回可用的旧成功结果。


读取使用顶层 `REPEATABLE READ READ ONLY` 事务，在首次业务 SELECT 之前设置，并以数据库时钟建立快照；外层事务内调用拒绝为503 `PREVIEW_UNAVAILABLE`，不能静默退化为多快照。预览不保存任何维护、变更、回执或通知，也不加业务行锁、不扫描或匹配，不阻止原预约/登记开始/领取；生效时仍须重新复检并取得确认。先提交的业务记录可见，读取期间才提交的变化由下一次预览读取；`pg_locks` 入站登记是实时外部保护，沿共享保守规则，不视作 MVCC 业务表。

所有时段均为 `[start_at,end_at)`，返回带时区 ISO8601，页面统一北京时间。用卡额外保留 `released_at,estimated_end_at,estimate_updated_at,release_pending_verification,release_verified_at`；交接阻碍的 `reasons` 为 `USE_NOT_RELEASED`、`RELEASE_PENDING_VERIFICATION` 适用项，不包含虚构交集。等待排序时历史 null 放在已有时间/序号之后，值本身保留 null。

所有结果只代表server_time的预览，不表示已锁定安排。页面改输入、提交刷新、失败或身份未核实立即撤下旧结果，晚到响应不能恢复；普通失败保留草稿，确认换号后清空。客户端独立 CSRF POST 期望200并核对完整schema、输入回显、精确交集、设备/成员编号及拟调整前后，无法核对显示「预览尚未核对，请重试」。无保存/生效按钮及预览持久缓存。完整实现及验收约定见verification-4-1.md。


4.1 错误补充：拟调整的原预约不存在或已非本卡确认状态时，仍返回404 `RESERVATION_NOT_FOUND`，现有`message`注明拟调整行号及原预约编号；不增加JSON字段。预览响应的时间按带时区ISO语法和真实日历检查，异常响应保持未核对。


## 4.2 维护协调与原子生效

保存、当前版逐人确认和最终生效分开。挂起方案独立存储，不写 DeviceIssue，不改变预约、用卡、领取预留、等待顺序，不参与查询、申请或空档判断。保存不代表已取得时段。

| 方法与路径 | 身份及响应 |
| --- | --- |
| GET `/api/maintenance/plans/` | 当前管理员；`{plans:[plan]}`，全部协调进度 |
| POST `/api/maintenance/plans/` | 当前管理员、CSRF、X-Device-Session；保存第一版，200 plan |
| GET `/api/maintenance/plans/{id}/` | 当前管理员；200 plan，附全部版本和意见历史 |
| POST `/api/maintenance/plans/{id}/versions/` | 当前管理员、CSRF、X-Device-Session；保存新版，200 plan |
| POST `/api/maintenance/plans/{id}/activate/` | 当前管理员、CSRF、X-Device-Session；最终复检，200 MAINTENANCE_ACTIVE 或409挂起反馈 |
| GET `/api/maintenance/confirmations/` | 当前组员、可选 X-Application-Account；200 `{plans:[plan]}`，只含本人调整及本人意见 |
| POST `/api/maintenance/confirmations/{id}/decision/` | 当前组员、CSRF、X-Application-Account；200 本人 plan |

管理员写请求的设备会话绑定沿既有 `admin_api`；成员写请求账号必须等于实际登录账号。身份/角色不取自 payload。失效会话401，角色不符403，CSRF失败403，旧会话/账号绑定409 SESSION_CHANGED；成员无本人调整的方案404 PLAN_NOT_FOUND。GET不执行生效或意见写入。

保存 JSON 是4.1字段 `device_id,start_at,end_at,reason,adjustments` 加必填 UUID `request_id`；改版另必填正整数 `expected_version`。每条 adjustment 是 `reservation_id,start_at,end_at`，可选 `device_id,min_memory_gb`。原预约必须是维护目标GPU上真实CONFIRMED记录；所有者、原版本、原时段由服务端读取，拒绝伪造 before/owner。目标设备必须存在。已有最低显存原值沿用，不允许改高或改低；原资料缺失则先补填进版本，再经成员确认，不能生效时补写。

每次明确保存新版保留原版及意见，不把旧同意复制到新版。原设备/时段/原因/拟调整/补填显存属于版本内容。相同账号同 request_id 同参数重试返回该方案最新当前版，不重复创建版本；改参数或换方案复用保存编号409 REQUEST_ID_ALREADY_USED。过期 expected_version 为409 STALE_VERSION；输入原样保留，须查看新版后明确重提。

plan 基本形状：`{id,status,server_time,current,issue_id}`。status 为 PENDING（挂起待确认）、DISPUTED（挂起争议）、READY（挂起待复检）或 ACTIVE（已生效）。current 为 `{version,device,start_at,end_at,reason,created_at,adjustments,decisions}`。adjustment 含 `reservation_id,owner_id,original_version,before,after,requires_confirmation`，before/after 为实际设备快照、时段、最低显存，before另有原版本和状态。decisions 为 `{member_id,decision,decision_revision}`，decision 仅 PENDING/AGREE/DISAGREE。管理员额外收到 activation_result、当前版 feedback；详情另有 history 和 decision_history。成员仅收到本人行，不返回他人意见、版本历史、激活反馈/他人草稿或联系方式。

意见 JSON 为 `{expected_version,decision_revision,decision}`，没有 request_id。仅实际改期/换卡的所有者按账号去重，一人多条一次覆盖当前版本人全部调整；缺失显存补入改排方案同样必须确认。PENDING表示未回复/撤回，DISAGREE表示争议。生效前本人可同版同意、不同意或撤回；每次递增意见序号并保留不可变历史。旧版本409 STALE_VERSION，旧意见序号409 STALE_DECISION，不自动覆盖。意见与激活在账号及方案锁上串行：先改意见则激活用最新意见；先激活则意见409 PLAN_ALREADY_ACTIVE。纯等待保序暂停不另需确认，不支持调整队列顺序；use/hold仍须真实释放/解除。

激活 JSON 为 `{request_id,expected_version}`。收到时将整个多卡批次一次登记在与普通 scheduled/now/change 申请共用的持久受理顺位中，关联维护GPU、原GPU与目标GPU的相关时段。普通申请和维护互相等待在先重叠处理中入口结案，再按最新事实复检；不以抢到GPU锁先后决定优先级，不部分入站。0022迁移回填既有申请并保留各GPU原 sequence，时钟回拨不重排历史。普通申请既有恢复租约/30秒恢复窗口/原编号查询保持不变；维护受理有从首次收到起固定30秒截止，重启后到期回执可补扫，迟到执行不再生效。相同激活编号同参返回原结果，重试不刷新7天起点；改变参数用新编号。一次已知失败后的新生效尝试须新编号。

最终事务按GPU（ID升序）→相关账号（ID升序）→方案、意见与业务行加锁，锁内重验管理员资格、当前版本、逐人同意、回避、原预约版本和状态以及全部最新安排。种子原GPU/所有者改变时释放本轮锁，重取完整锁集。管理员本人涉及调整且还有其他管理员时返回 ADMIN_RECUSAL_REQUIRED 转交；单管理员仍需成员确认。

管理改排目标开始须在本次激活首次收到起7天内，时长须为1–480整数分钟；锁内拒绝原预约已到点/登记开始、目标开始已过、目标卡资料缺失或显存不足。维护自身不受7天/480限制，但拟开始已到不得迟到补生效，必须改未来可执行时段、生成新版并重新确认。

整批排除全部实际拟改的原预约，仍检查拟改之间、同人跨GPU、其他真实预约、当前确认用卡时段、有效 READY/PROCESSING 及及时尚未落库领取预留、ACTIVE维护/故障。半开时段 `[start_at,end_at)` 首尾相接不冲突；新冲突409 MAINTENANCE_CONFLICT含 `conflicts:[{code,reservation_id,source:{type,id,device_id},overlap:{start_at,end_at}}]`，交集为实际相交部分。仍挂起且全部原安排保留。

全部通过才同事务调用共享预约变更，保持原预约ID、递增当前版本、保留原申请确认快照，并创建唯一 ACTIVE DeviceIssue 及唯一生效回执。任一写入失败/全部写入后时间已越拟开始或处理截止均整体回滚。成功返回 `{code:MAINTENANCE_ACTIVE,message,issue_id,version,changed_reservations,activated_at,request_id,sequence,received_at}`；重复激活不重复改排或创建维护。常见409另有 CONFIRMATIONS_REQUIRED、STALE_RESERVATION、RESERVATION_NOT_EDITABLE、INVALID_CHANGE_WINDOW、INVALID_CHANGE_DURATION、INSUFFICIENT_MEMORY、MAINTENANCE_START_PASSED、ACTIVATION_TIMEOUT。数据库写入未确定503 COORDINATION_UNAVAILABLE，客户端不得宣告成功。

`python backend/manage.py scan_maintenance` 单次持久化未解决当前版到点反馈并结案过期生效请求；默认 application recovery 后台循环同时补扫，重启重新读取持久时段。`scan_applications --once`仅普通申请恢复，维护也可显式单次扫描。当前版拟开始到点只记一次 DUE，包含“重新确认可执行时段”，不创建维护启动记录；旧版扫描不覆盖新版。完整维护到点/故障/恢复入口仍属4.3，额外通知仍属后续。

页面区分预览、保存挂起、本人确认和最终生效。编辑中的草稿须保存新版或还原当前版后才能激活。网络或损坏响应导致写入结果未知时保留表单，显示“写入结果尚未确认”，按原编号原参数核对/重试，不新建另一版或重复生效；意见结果未知则刷新本人最新意见再明确提交。身份未核实时撤下旧结果，切号清空，晚到响应不能恢复旧身份结果。

4.2 审查补充：本人确认列表的资格与内容来自同一只读快照；成员状态仅反映本人意见，管理员状态汇总本版全部所需意见，最终生效仍检查全部确认。`BATCH_OVERLAP` 的 `source.type=proposed`，来源为本批维护时 `source.id=null`；被检查时段为维护时 `reservation_id=null`，设备编号和实际交集仍完整。

普通申请彼此仍按目标 GPU 及实际申请时段比较受理顺序；登记原 GPU 时段用于与维护的双向顺位判断，不能让不同目标的普通换卡仅因原卡相同而互相等待。维护整批对所有相关卡的顺位规则保持不变。

客户端按账号与 UUID 分别保存未确认写入的路径及原参数，不保存 CSRF 或会话令牌；刷新先恢复原号，换号仅展示当前账号条目。无法安全保存原号则阻止发送。保存新版回执须较提交的 expected_version 前进，同版意见回执须较提交的 decision_revision 前进；反馈、确认集合或错误回执无法核对时保留未知状态。未编辑的时间沿用原始带时区 ISO 值及微秒，不因只改原因而重写时段。

新激活受理及最终写入均受既有处理时限约束，受理等锁失败可返回503未知结果，不能继续占住统一入口。已登记原编号重放直接读取原记录，保留原收到时间及结案结果；首次受理已超过处理截止的请求返回409 ACTIVATION_TIMEOUT。扫描结案将回执和方案反馈一起保存，已生成到点反馈的版本不重复进入到点处理。

## 设备故障、维护到点与恢复（4.3）

管理员通过当前登录会话写入故障。POST 需要 JSON、有效 CSRF 令牌和与当前会话相符的 `X-Device-Session`。服务端生成故障及恢复时刻，并在同一事务内复检管理员角色。

| 方法与路径 | 请求与结果 |
| --- | --- |
| GET `/api/maintenance/faults/` | 管理员读取 `devices` 和按登记时刻倒序的 `faults`。每项含原故障编号 `id`、`device_id`、`reason`、`active`、`start_at`、`end_at`、`reported_by_id`、`recovered_at`、`repaired_by_id` 和 `repair_result`。旧记录可能缺少操作者、修复时刻或描述。 |
| POST `/api/maintenance/faults/` | 提交 `request_id`（UUID）、`device_id`、`reason`。200 `FAULT_REPORTED`，同卡已有当前故障返回 409 `FAULT_ALREADY_ACTIVE`。 |
| POST `/api/maintenance/faults/{issue_id}/repair/` | 提交 `request_id`、`repair_result`。200 `FAULT_REPAIRED`，原故障已结束返回 409 `FAULT_ALREADY_CLOSED`。404 `FAULT_NOT_FOUND` 表示原编号不存在或不属于故障。 |
| GET `/api/maintenance/fault-requests/{request_id}/` | 管理员按本人原号查回 `original_payload`、`issue_id`（报告为 null，修复为原目标）、`http_status` 和原 `result`。其他账号的编号返回 404。 |

故障写入回执含 `request_id`、`code`、`message`、`decided_at`、`device_id` 和当时的 `fault` 快照。`can_handoff` 表示该时刻的占用、释放核实及故障/维护障碍均已解除。分配仍须满足最新空档和完整需求时长。按本人原号和原目标重试返回首次回执，变化的目标或参数返回 409 `REQUEST_ID_ALREADY_USED`。时间无法核对时返回 503 `FAULT_CLOCK_UNCERTAIN`。登记一次故障只向每名受影响组员发送一条故障通知，即使该组员有多笔相关安排。

组员读取 `GET /api/notifications/` 和 `GET /api/notifications/{id}/`。故障通知的 `kind` 为 `FAULT`，`record` 为 `{"type":"fault","id":故障编号}`，`entry.type` 为 `fault`。详情在 `current_record.fault` 返回同一故障的最新记录。只有原收件人以有效组员身份可打开。用卡列表及预计结束更新回执通过 `display_status`、`fault` 展示仍在使用且受故障影响的原用卡，有效受影响预约通过 `fault` 标明原因。等待列表的 `affected_issue` 优先显示当前生效的影响，全部结束后显示最近一次历史影响。原登记序号、登记时间与需求时长继续有效。

已生效维护的实际起点中断原分配。故障或维护结案沿用原分配详情，`status=CLOSED`，`result.outcome` 为 `FAULT` 或 `MAINTENANCE`，另含 `issue_id`、实际 `interrupted_at` 及处理时刻 `decided_at`。扫描重启会补做错过的时段。原领取和超时请求只返回该分配的结案。恢复时先检查实际交接，随后从原队列重选，新的 `expires_at` 从新 `visible_at` 加本次窗口得出。接口使用带时区的时间戳，页面按北京时间显示。

## 4.4 释放核实与代登记（已确认约定）

管理员标记待核实、保存核实、代登记为三个独立CSRF写操作，沿admin_api及X-Device-Session。核实关联原GPU/用卡/受阻预约/已有释放，依据必填、任务结束和GPU腾出结论明确；核实通过且无原释放才可单独代登。本人释放沿原接口不变。写操作携带账号绑定UUID及当前版本；同号同参回原结果，改参拒绝，旧版刷新保输入。正式路径和字段见本节下表，身份不由payload指定。

锁内取服务端时间，已有释放不改时刻、核实完成独立记录；无释放的代登记录原使用者/代办人/依据/成功时刻。实际释放、审计、幂等回执及相关组员通知一起提交，重复不新增匹配事件或通知。待核实继续阻碍三类开始，保原预约和公开实时联系人；其他障碍未解除不匹配。最后障碍解除按最新状态恢复，宽限15分钟封顶原结束。未知保原号，换号撤下旧数据。完整21AC与联验见4.4故事卡及integration-4-4.md。

### 4.4 正式路径与字段

三个独立写操作均为 POST，携 Django 会话、CSRF、X-Device-Session 和 X-Application-Account。身份由服务器决定。基路径 `/api/maintenance/release-verifications/`：GET 返回 `{uses:[case]}`；`{usage_id}/mark/` 请求 `{request_id,expected_version,expected_released_at,reason}` 返回200 RELEASE_MARKED；`{usage_id}/verify/` 请求 `{request_id,expected_version,expected_released_at,evidence,task_finished,gpu_free}` 返回200 RELEASE_VERIFIED；`{usage_id}/proxy/` 请求 `{request_id,expected_version,expected_released_at}` 返回200 PROXY_RELEASED，已有本人释放返回200 RELEASE_ALREADY_RECORDED，不新增代登。

expected_version 是非负整数；expected_released_at 是原释放时间完整ISO或null，三个操作均必填。case 包含 `usage,owner_id,version,pending,contact,verification,history,proxy_release`。contact实时读取、缺失null；verification是最新核实或null，history为所有核实。核实字段 `id,usage_id,device_id,version,marked_at,marked_by_id,reason,reservation_ids,original_released_at,release_event_id,completed_at,verified_by_id,evidence,task_finished,gpu_free,qualified`；qualified要求两结论均true。代登字段 `id,usage_id,verification_id,original_user_id,actor_id,evidence,released_at`。

写回执 `{request_id,code,message,decided_at,device_id,case,can_handoff}`。GET `/api/maintenance/release-verification-requests/{request_id}/` 按当前账号原号返回 `{request_id,usage_id,operation,original_payload,http_status,result}`，他人编号404 VERIFICATION_REQUEST_NOT_FOUND。同号同目标同参回原结果，改参409 REQUEST_ID_ALREADY_USED。业务409持久原号回执：STALE_VERIFICATION（版本或原释放已变，刷新保输入）、VERIFICATION_REQUIRED（未标记）、VERIFICATION_NOT_QUALIFIED（未通过）、VERIFICATION_ALREADY_PENDING（重复标记）、USE_NOT_ACTIVE（用卡未开始）。基础错误400 INVALID_INPUT，401 AUTH_REQUIRED/SESSION_EXPIRED，403 FORBIDDEN/CSRF_FAILED，404 USE_NOT_FOUND，409 SESSION_CHANGED。503 VERIFICATION_CLOCK_UNCERTAIN/COORDINATION_UNAVAILABLE保原号、结果未知。

原ADMIN_BLOCKED/ADMIN_OVERDUE及RESERVATION_BLOCKED提醒接入实际核实入口，已释放仍待核实也触发。代登通知kind=PROXY_RELEASE，`proxy_release_id`指审计，`record={type:proxy_release,id:代登ID}`，`entry={type:proxy_release,label:查看代登记记录}`，详情current_record.proxy_release为同一审计、read_only=true。只向原使用者和关联受阻预约者投递，原释放、核实历史、代登审计、原号回执及通知同事务。

4.4 原号回执冻结业务字段，`case.contact` 每次对外序列化按实时有效账号及组内公开资料重新投影；联系方式撤回或账号停用后，原号重试和GET查回均不能披露旧值。数据库回执不保存联系人快照。标记后才到点且实际受该用卡/待核实障碍阻挡的预约，在核实及代登锁内按最新状态补入关联；保留原关联，代登通知同时覆盖这些已受阻预约者。


4.4 接续兼容补充：已有 `release_pending_verification=true` 且无核实历史时，只允许管理员显式调用原 `mark` 接口接续；`verify`/`proxy` 不隐式创建历史。核实对象新增 `origin`（`EXPLICIT_MARK`/`LEGACY_ADOPTED`）与 `obstruction_from_at`。普通标记边界等于真实 `marked_at`；旧状态接续以原 `released_at`、否则 `start_at` 为保守计算边界，`marked_at`/`marked_by_id` 仅表示本次接续事实，原历史人和时刻未知。0025既有历史保留原标记并迁移为普通标记。旧原号回执仅动态补上述不可变来源元数据，不改写既有业务快照。成功回执须保持 pending/usage 一致，mark 不改原释放，proxy 关联最新合格核实且无 pending；矛盾回执保持原UUID以便核对。
# 4.5 独立协调方案契约

与维护独立，不创建虚构维护或占用。基路径 `/api/coordination/`，写接口POST携Django会话、CSRF、X-Device-Session、X-Application-Account，身份取服务端；所有写操作必填UUID `request_id`。GET `options/` 返回管理员实际可选 `devices,reservations,queues,administrators`；queues含当前有效顺序、可改WAITING/AFFECTED及快照标记，已分配资格只读。GET/POST `plans/` 为管理员列表/新建；GET `plans/{id}/` 含历史；POST `plans/{id}/versions/` 改版；POST `plans/{id}/transfer/` 转交；POST `plans/{id}/execute/` 执行。成员GET `confirmations/` 只返回本人相关方案与本人安排；POST `confirmations/{id}/decision/` 只更新本人意见。GET `requests/{request_id}/` 只查本人原号操作回执，他人404。

保存体 `{request_id,kind,reason,adjustments,device_id,wait_ids,queue_token}`。kind为RESERVATION或WAIT_ORDER：前者adjustments每项 `{reservation_id,expected_version,device_id,start_at,end_at,minimum_memory_gb}`；后者device_id及按拟生效优先级排列的完整wait_ids、options返回的queue_token，不能漏人、夹入已分配资格或改其他卡。无关类型字段不得改变语义。时间保完整带时区ISO，不截断秒/微秒；显存可小数。改版另必填expected_version（当前方案版本号）。转交 `{request_id,expected_version,expected_coordinator_revision,coordinator_id}`；本人意见 `{request_id,expected_version,expected_decision_revision,decision}`，decision=AGREE/DISAGREE/PENDING（撤回）。执行 `{request_id,expected_version,expected_coordinator_revision}`。数字版本/序号精确并发控制，不能以页面最新刷新静默覆盖旧编辑。

方案返回 `{id,kind,status,coordinator_id,coordinator_revision,current_version,history}`；版本有 `id,number,reason,before,after,affected_user_ids,decisions,queue_token,created_at`，意见含user_id/decision/revision/history。成员视图脱敏为本人项及必要原因，不泄露其他账号安排。status=PENDING待确认、DISPUTED争议、READY待最新复检、STALE挂起需改版、APPLIED已生效。全部同意也不代表已执行。旧版意见留历史，改版不得继承。新入队、退出或进入领取等队列变化永久失效旧快照，即便成员后来恢复原样；保留当前有效队列，修订包含新人，受影响成员全员重确认。

成功回执 `{request_id,code,message,decided_at,plan}`，保存/改版201、其他成功200；GET原号返回 `{request_id,operation,original_payload,http_status,result}`。同账号同号同参返回原状态/业务结果，异参409 REQUEST_ID_ALREADY_USED；未知503保原号，页面原号查回或重试，不能重复改排。结果冻结业务事实，敏感个人资料实时权限投影。基础400 INVALID_INPUT，401 AUTH_REQUIRED/SESSION_EXPIRED，403 FORBIDDEN/CSRF_FAILED，409 SESSION_CHANGED。业务409 STALE_VERSION/STALE_DECISION/STALE_COORDINATOR/STALE_QUEUE/STALE_RESERVATION/CONFIRMATIONS_REQUIRED/COORDINATOR_REQUIRED/ADMIN_RECUSAL_REQUIRED/SELF_PRIORITY_FORBIDDEN/ARRANGEMENT_CONFLICT，返回具体原因及可刷新的当前版本；失败原预约/占用/有效队列不变，表单保留，旧确认不能再次提交。执行等待在先申请时202 PROCESSING，在线轮询原号获得结案，超时保号并提示尚未确认。

预约执行按收到本次请求计算7天及1–480分钟、沿原最低显存（缺失补填并纳入版本）、原ID和原确认快照；锁内复检版本/到点/已开始及最新冲突，整批与维护/新预约共用相关卡受理顺序。所有修改一次提交。多管理员涉及本人须转交其他合格管理员；唯一管理员仍需当前版全员同意且不得提高本人相对任何原先在前者的优先级。未生效提案不占时段，原登记开始和新预约继续按有效安排。已改序后所有匹配入口共用有效顺序，登记事实/时长/名额不变，新人追加、返回等待保序，不改变已发布预留或领取资格。

字段细化：options.reservations项使用 `reservation_id,user_id,expected_version,device_id,start_at,end_at,minimum_memory_gb,status`；queues项使用 `device_id,queue_token,waits`，waits项包含 `wait_id,user_id,device_id,status,registered_at,sequence,duration_minutes,effective_order`，页面只排列WAITING/AFFECTED。版本内等待before/after另有 `position`，为完整可改队列的一起算名次，本人脱敏后仍保留原/新名次。纯组员沿既有登录机制不要求未发给其页面的管理员设备会话令牌；管理员/兼任写必须带X-Device-Session，任何角色若提供此头都校验。所有角色写均校验会话、CSRF和X-Application-Account。

原号不存在为404 REQUEST_NOT_FOUND。额外终态409 PLAN_ALREADY_APPLIED、EXECUTION_TIMEOUT、RESERVATION_NOT_EDITABLE、INVALID_CHANGE_WINDOW、INVALID_CHANGE_DURATION、INSUFFICIENT_MEMORY；业务错误原号持久化。同号保存/改版仍返回原201；GET原号HTTP200，封装原http_status；处理中result含原request_id/PROCESSING/message，查询继续最新复检。超时结案不新增改排，旧版本或不满足条件时返回具体原因，当前状态可通过列表/详情重新读取。

原号恢复目标校验补充：GET `requests/{request_id}/` wrapper另含 `plan_id`（原请求绑定的协调方案ID；保存失败尚无方案时为null）。页面须把wrapper的operation、plan_id和original_payload与本账号缓存的原路径/参数核对；内部result.request_id、http_status/业务code、目标方案/版本/意见也使用首次POST相同校验。损坏或不匹配回执不清原号，不允许借其解锁另发；已确定终态的同号重试则清待核对态并保留失败表单。

客户端保留正十进制字符串精度，不以二进制Number比较显存或因下溢拒绝原值；设备及协调人ID必须为严格正整数，true不是1。options和保存均排除已到原开始或已登记开始的原预约，执行时仍锁内复检。转交目标须不同于当前协调人。同号未知操作重开页面后还原创建/改版原参数与原版本；执行处理中恢复原号GET轮询，瞬时断网/503按有上限间隔退避，已验证终态停止，不能借重开另发一笔。后台恢复一笔遇锁不阻塞其他卡，原号和原安排保留，后续轮次按最新状态复检。

4.1维护预览的waiting数组兼容4.5：数组顺序即服务端当前快照的有效优先顺序，先应用已生效改序，再以原登记事实作为未改序时的后备；registered_at/sequence仍为不可改的原始登记事实。前端不得再仅凭登记时间重排或拒绝已确认的有效改序；既有逐项格式、成员可见资料、唯一ID、时段与交集校验保持。预览仍只读，不改变预约/用卡/预留/有效队列。

