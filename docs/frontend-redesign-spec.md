# TripAgent 前端重设计规格书 ——「旅行手账 · Atlas Journal」

> 面向实现者（其他模型）。本文档**忽略现有视觉设计**，只保留后端契约与工程约束。实现者应能仅凭本文档 + `frontend/src/types/api.ts` + 现有 `api/`、`composables/` 完成全部 UI 重写。

---

## 0. 设计立场（一句话）

**一本会自己写字的旅行手账。** 不是"AI 聊天框 + 侧边地图"的通用 SaaS 工作台，而是：地图是纸质地图册的整页底图，行程是手写体批注与票据，AI 的思考过程是页边的铅笔笔记。温暖、克制、有纸张质感，让"规划旅行"本身成为一种期待，而不是填表。

### 0.1 设计原则
1. **地图是主角，不是配件。** 全屏铺底，所有面板都是浮在地图上的"纸片"。
2. **过程可见，但安静。** Agent 的并行节点、耗时、缓存，以"页边注"形式呈现，不抢主流程。
3. **确认即盖章。** HITL 确认卡的交互隐喻是"盖章 / 勾选行李清单"，而不是表单提交。
4. **数据诚实。** 价格来源、置信度、天气置信度必须用视觉语言显式区分（实线 / 虚线 / 淡化），不能全部画成同样确定。
5. **零装饰性渐变、零紫色、零发光、零 emoji 作图标。** 质感来自纸纹、墨线、印章、字体与留白。

### 0.2 明确不要
- 紫蓝渐变、毛玻璃堆叠、霓虹光晕、脉冲呼吸点、"✨"徽标
- 全大写+字距拉开的小标签泛滥
- 左聊天右地图的 50/50 双栏
- 满屏等权重的卡片网格

---

## 1. 技术栈与硬约束（不可违反）

| 项 | 要求 |
|---|---|
| 框架 | Vue 3.5 + TypeScript + Vite 6（保持现有） |
| 样式 | Tailwind CSS v4（`@tailwindcss/vite`），设计令牌写进 `@theme`（见 §2） |
| 图标 | `lucide-vue-next`，统一 `stroke-width: 1.5` |
| 字体 | 本地 / `@fontsource` 自托管，**禁止依赖 Google Fonts CDN**（见 §2.2） |
| SSE | 继续使用 `fetch + ReadableStream`，**禁止 `EventSource`** |
| 渲染安全 | **禁止 `v-html` / `innerHTML`**；Markdown 走现有 `SafeMarkdown.vue`（纯 VNode） |
| 地图 | 高德 JS API 2.0（`utils/amapLoader.ts`），无 Key 自动降级为真实坐标 SVG 拓扑图 |
| 复用 | **不得改动** `api/`、`composables/useTripWorkspace.ts`、`types/api.ts`、`utils/` 的公开签名；仅在其上重写 `components/` 与 `App.vue`、`styles/main.css` |
| 测试 | 现有 vitest 不得被破坏；重写组件需同步更新 `components/__tests__`，`npm run build`（含 `vue-tsc`）必须通过 |
| 无障碍 | 文字对比度 ≥ 4.5:1；所有可交互元素有可见 `:focus-visible`；支持 `prefers-reduced-motion`；键盘可完成全流程 |
| 语言 | UI 文案简体中文 |

---

## 2. 视觉系统

### 2.1 色彩令牌（`@theme`）

灵感：旧纸、墨水、朱砂印泥、黛青海图。

```css
@theme {
  /* 纸 */
  --color-paper-50:  #FBF8F1;   /* 主背景面板 */
  --color-paper-100: #F4EFE3;   /* 次级面板 / 输入底 */
  --color-paper-200: #E9E1CF;   /* 分隔、描边 */
  --color-paper-300: #D6CBB0;   /* 强描边、虚线 */
  /* 墨 */
  --color-ink-900: #1F1B16;     /* 正文 */
  --color-ink-700: #3F382F;
  --color-ink-500: #6B6254;     /* 次要文字 */
  --color-ink-400: #8C8272;     /* 占位、辅助（仅用于 ≥14px） */
  /* 朱砂（主强调：印章、主按钮、当前选中） */
  --color-vermilion-600: #B8321F;
  --color-vermilion-500: #CC4630;
  --color-vermilion-100: #F6DDD6;
  /* 黛青（次强调：路线、链接、信息） */
  --color-indigo-700: #25455C;
  --color-indigo-500: #3E6A86;
  --color-indigo-100: #DCE7EE;
  /* 语义 */
  --color-moss-600:  #5A7A3A;   /* 成功 / 已锚定 */
  --color-ochre-500: #C58A1E;   /* 警告 / 低置信 */
  --color-rain-500:  #4F7FA8;   /* 雨天 */
  /* 地图分型点位 */
  --color-pin-scenic: #B8321F;  /* 景点 朱砂 */
  --color-pin-food:   #C58A1E;  /* 餐饮 赭黄 */
  --color-pin-hotel:  #25455C;  /* 酒店 黛青 */
  --color-pin-other:  #6B6254;
}
```
- 全站背景 `paper-50`，叠加一层极轻的纸纹噪点（`background-image: url(noise.svg)`，不透明度 ≤ 4%，内联 SVG feTurbulence 生成，无外链）。
- 暗色模式：**本期不做**，但令牌使用语义命名，便于后续扩展。

### 2.2 字体
| 用途 | 字体 | 回退 |
|---|---|---|
| 展示标题（城市名、日标题、HITL 大标题） | **Noto Serif SC**（600/700）+ 西文 **Fraunces** | `"Songti SC", "SimSun", serif` |
| 正文 / 界面 | **Noto Sans SC**（400/500）+ **Inter** | `system-ui` |
| 数字 / 时间 / 价格 | **JetBrains Mono** 或 `font-variant-numeric: tabular-nums` | `ui-monospace` |
| 手写批注（Agent 旁注、日期印章） | **LXGW WenKai（霞鹜文楷）** | `"KaiTi", serif` |

字号阶梯（rem）：`12 / 14 / 16 / 18 / 22 / 28 / 40 / 64`。城市名大标题用 64，行高 1.05，字距 `-0.01em`。正文行高 1.65。

### 2.3 形状、阴影、质感
- 圆角：面板 `4px`（纸张几乎不圆），按钮 `2px`，印章/徽标 `9999px`。**拒绝统一的 12–16px 大圆角。**
- 描边：1px `paper-300`；强调面板用 **双线边框**（外 1px + 内 3px 间隔 1px），模拟票据。
- 阴影：仅一种 "纸片悬浮" —— `0 1px 0 rgba(31,27,22,.06), 0 8px 24px -12px rgba(31,27,22,.25)`。禁止彩色阴影和发光。
- 分隔：用**虚线打孔线**（`border-dashed` + 两端半圆缺口）表示票据撕口。
- 印章：朱砂色、旋转 -4°~+3° 随机、`mix-blend-mode: multiply`、边缘轻微粗糙（SVG filter feDisplacementMap，强度 ≤ 1.2）。

### 2.4 动效
- 时长：微交互 120–180ms；面板进出 260–320ms；缓动 `cubic-bezier(.2,.7,.2,1)`。
- 仅三种有意义的动效：
  1. **笔迹书写**：路线 polyline 以 `stroke-dashoffset` 在 600–900ms 内"画出"。
  2. **盖章**：HITL 确认时印章从 1.4× 缩至 1×，带 60ms 轻微下压回弹。
  3. **翻页**：日切换时时间轴做 200ms 横向淡入位移（8px）。
- 流式文字：逐字淡入，不加光标闪烁特效，用一条 1px 朱砂下划线移动表示"正在写"。
- `prefers-reduced-motion: reduce` 时，全部降级为瞬时淡入淡出，路线直接显示。

---

## 3. 整体布局

桌面（≥1100px）为**全屏地图 + 三类浮动纸片**：

```
┌───────────────────────────────────────────────────────────────────┐
│ ①顶部细条（书脊）                                                   │
├──────────────┬────────────────────────────────────────────────────┤
│              │                                                    │
│ ②左侧「手账页」│              ⓪ 全屏地图（底层）                      │
│ 宽 420px      │                                                    │
│ 可收起        │                                       ┌──────────┐ │
│ 内含：        │                                       │④ 地图图例│ │
│  对话叙事流   │                                       │  & 控件  │ │
│  HITL 确认卡  │                                       └──────────┘ │
│  行程详情     │                                                    │
│              │   ┌──────────────────────────────────────────────┐ │
│              │   │③ 底部「日程带」（可上拉）                       │ │
│              │   └──────────────────────────────────────────────┘ │
├──────────────┴────────────────────────────────────────────────────┤
│ ⑤ 输入栏（贴在手账页底部，非全局）                                    │
└───────────────────────────────────────────────────────────────────┘
```

- **⓪ 地图层**：`position: fixed; inset: 0`，所有纸片浮于其上。地图底图样式使用高德自定义样式 `amap://styles/whitesmoke`（或最接近暖灰的样式），叠加 `mix-blend-mode: multiply` 的米色蒙层（`paper-100`@35%）使其融入纸色。
- **① 顶部书脊**（高 44px，纸色、底部 1px 描边）：左 Logo（字标 "旅程簿" 用 Noto Serif SC + 一枚小印章）；中部当前行程标题（可内联重命名，仅展示）；右侧 `历史` `偏好` `追踪` 三个文字+图标按钮；最右为服务模式指示（见 §4.1）。
- **② 手账页**（左侧纸片，宽 `clamp(380px, 32vw, 460px)`，距顶 44px、距左下 0，滚动区独立）：承载对话、HITL、行程详情的**同一条纵向叙事流**（不再分栏/分 Tab 抢位）。顶部有"收起 ‹"把手，收起后只留 48px 书脊条，地图占满。
- **③ 日程带**（底部浮层，高度默认 168px，可上拉到 60vh，拖拽 + 键盘 ↑↓）：横向展示当前选中日的站点时间轴（见 §6）。无行程时隐藏。
- **④ 图例与控件**（右下）：点位图例、缩放、"适应全程"按钮、地图/拓扑切换（仅降级时显示说明）。

平板（700–1099px）：手账页变为底部 Sheet（三档吸附 20% / 55% / 92%），日程带并入 Sheet 顶部。
手机（<700px）：全屏地图 + 底部 Sheet；顶部书脊只留 Logo 与菜单（其余入抽屉）。

---

## 4. 各区域详细规格

### 4.1 顶部书脊 `TopBar.vue`（重写）
- 模式指示：四个**小印章式徽标**（LLM / 地图 / 天气 / 搜索），数据来自 `health.modes`。
  - 值含 `mock` → 虚线边框 + 赭黄字「模拟」；真实源 → 实线 + 苔绿字「实时」；未知 → 灰。
  - Hover/聚焦出现 tooltip，列出缓存命中率 `health.cache_stats`。
- 后端不可达：顶部下方出现一条 28px 赭黄提示条「后端未连接，正在重试」，不阻塞页面。
- 三个入口按钮打开右侧抽屉（见 §7），同一时刻只开一个。

### 4.2 空状态 / 首页（无 `activeThreadId`）
手账页呈现**封面**：
- 超大衬线标题：**「这次，想去哪里？」**（40px，Noto Serif SC 700）。
- 下方一枚手写体副句：「告诉我时间、同行的人与心情，剩下的交给我。」（霞鹜文楷，ink-500）。
- 输入框为**横线信纸样式**：无边框，仅底部 1px 墨线，多行自适应，placeholder 示例轮播（每 4s 淡入换一句，如"五一想带爸妈去杭州，慢一点""三天两夜成都吃吃吃"）。
- 输入框下方 3 个"便签"建议（点击填入，倾斜 ±1.5°，paper-100 底，胶带条装饰）。
- 若有历史行程：封面底部显示「继续翻阅」横向列表最近 3 条（城市名衬线 + 日期 + 状态点），点击即进入。
- 地图层此时显示**全国/世界概览**，缓慢（60s/圈，reduced-motion 时静止）居中偏移，无点位。

### 4.3 对话叙事流 `ChatPanel.vue`（重写）
不是气泡，是**手账条目**：
- **用户消息**：右对齐，无底色，墨色衬线斜体引用，左侧一条 2px 朱砂竖线；时间用小号等宽字。
- **Agent 消息**：左对齐、正文无底色，直接排印在纸面上，用 `SafeMarkdown` 渲染；段落首行不缩进，二级标题用衬线。
- **流式中**：`streamingText` 逐字淡入，末尾 1px 朱砂下划线游走。
- **页边注（NodeUpdates）**：将 `node_update` 事件渲染在 Agent 消息**右缘 margin**（手账页内左缩进 12px 的窄列，用霞鹜文楷 12px、ink-400），每条一行如"· 正在检索景点 · 1.2s"。完成变为删除线轻显。并行 worker（`worker_pois / worker_hotels / worker_restaurants`）合并为一个**三线并行小图**（见 §4.4）。
- 滚动：新内容到达时若用户位于底部 80px 内则自动滚动，否则出现"回到最新 ↓"胶囊按钮。
- 错误（`streamError` / `error` 事件）：赭黄左边线的批注块，含「重试」文本按钮；`recoverable=false` 时用朱砂色。

### 4.4 并行进度 `WorkerProgressCard.vue`（重写）
- 三条水平**铅笔线**（景点 / 酒店 / 餐厅），每条一端有圆点：`running` 时线从左向右缓慢延伸（indeterminate，无百分比）；`done` 时圆点变实心苔绿 + 耗时（等宽字）；`failed` 变朱砂 ×。
- 底部一行手写体：「三路并行，最长 X.Xs，节省约 Y%」（`worker_sum_ms` vs `worker_wall_ms`，完成后才显示）。

### 4.5 HITL #1 确认卡 `Hitl1Card.vue`（重写）—— "出发前的三件事"
作为**一张票据**嵌入叙事流（双线边框 + 顶部撕口 + 右侧虚线分联）。
- 标题（衬线 22px）：「出发前，先确认三件事」。`prompt_message` 作为手写体副标题。
- **① 目的地**：`destinations` 渲染为竖向列表；每项一行：城市名（衬线 18）+ 理由（一行省略，hover 展开）+ 预算估计（等宽）+ 亮点标签（描边小标签，最多 3 个）。单选，选中时左侧出现朱砂圆点并有轻微下划线。
- **② 日期**：所选目的地的 `date_windows` 以**横向日历色带**展示：每个窗口一条带，每一天一个小方块，按 `suitability_score` 填色（高=苔绿浅，低=雨蓝/赭黄），雨天方块带斜线纹理；`confidence === 'climate_only'` 时整条带为虚线描边 + 标注「仅气候参考」，`medium` 实线淡化。点击一条带即选中；下方展示 `reason`。
  - 另提供自定义日期输入（原生 `<input type="date">`，样式化）。
- **③ 出发城市**：单行输入，预填 `suggested_origin_city`；旁有复选「记住为我的常用出发地」（对应偏好保存）。
- 底部：左「我想换个想法…」文本按钮（`action: 'revise'`，展开一个小文本框写原因）；右**主按钮「盖章确认」**（朱砂底纸色字、2px 圆角、按下时触发印章动画）。提交后卡片折叠为一行摘要："已确认 · 杭州 · 5/1–5/3 · 自上海出发" 并保留一枚印章。
- 校验：`validation_errors` 以赭黄批注块显示在对应分区下方，不使用弹窗。

### 4.6 HITL #2 确认卡 `Hitl2Card.vue`（重写）—— "行李清单"
形如一张**清单页**，分三节，节标题为衬线 + 虚线引导线。
- **必游景点** `pois`：多选。每项一行：自绘复选框（方框，选中为朱砂手绘勾 SVG）+ 名称 + 分类小字 + 评分（星号用 ★ 文字字符，等宽）+ 建议时长 + 预估花费。
  - 价格列依据 `price_confidence` 呈现：`high` 实色；`medium` ink-500；`low` 虚线下划线 + tooltip「价格为估算」。
  - `selected_poi_ids` 为默认选中依据；列表项 > 8 时分组按 `category` 折叠。
  - 点击名称右侧的"在地图上看"小图标 → 地图飞到并高亮该点（联动 `selectedPoiId`）。
- **自定义想去的地点**：一个"添加一行"的信纸输入，回车加入 Chip；`custom_pois` 回显；`validation_errors` 中针对自定义地点的错误，以行内批注显示在该 chip 下。
- **酒店锚点** `hotels`：单选，卡片以**横向滑动小票**呈现（最小宽 220px）：名称、评分、每晚价格（等宽）、距离中心（若 `raw_metadata` 有）、来源徽标（`amap_mcp` 实线 / `mock` 虚线）；`default_hotel_id` 默认选中并带「推荐」手写体标注。支持 `custom_hotel` 文本输入。
- **饮食忌口** `dietary_options`：Chip 多选（描边→选中为 ink-900 底纸色字）。
- 底部同 HITL1：主按钮「盖章，开始排程」。提交后折叠为摘要（已选 N 个景点 · 酒店名 · 忌口）。
- 地图联动：卡片出现时，地图展示全部候选点（半透明），已勾选的点位变为实心并带编号；酒店单选点位用方形 pin。

### 4.7 行程总览（`itinerary` 到达后，手账页内，位于叙事流下方，同一滚动容器）
以"**扉页**"开篇：
- 城市名 64px 衬线，旁边一枚朱砂圆形日期印章（`M/D – M/D` 手写体）。
- 一行统计（等宽字）：`N 天 · M 个站点 · 总通勤 X h Y min · 总里程 Z km · 预估花费 ¥W`。
- 如 `metrics.transit_saved_percent` 非空：手写体批注「比朴素排法少走了 X%」（朱砂下划线），点击跳到"优化对比"页签。
- `violations`：若有 `error` → 扉页下方红色批注块列出；`warning` → 折叠为「N 条提醒」可展开。每条点击后地图定位至对应 `day_index/poi_name`。
- 下方为**三个页签**（下划线式，不是胶囊）：**每日行程 · 出行与住宿 · 优化对比**。页签切换时不改变地图当前日。

---

## 5. 地图 `ItineraryMap.vue`（重写，全屏底层）

### 5.1 通用
- 容器全屏；为避免被手账页遮挡，所有 `fitView` / `setFitView` 需设置 padding：`[80, 80, 200(底部日程带), 左手账页宽度+40]`，手账页收起时动态更新。
- 点位（Marker）为**自绘 SVG**，非默认水滴：
  - 景点：朱砂圆 + 白色序号（当天内的顺序 1..n）
  - 餐饮：赭黄圆角方形 + 餐具图标（lunch/dinner 用 L / D 字母区分）
  - 酒店：黛青菱形 + 床图标
  - 选中：外加 2px 墨色圈 + 轻微放大 1.15，**不使用发光**
  - 非当前日的点：透明度 .35、无序号
- 路线 Polyline：当前日为黛青 `indigo-700` 3px 实线 + 白色 1.5px 描边底；步行段（`TransitLeg.mode === 'walking'`）改为虚线；`haversine_fallback` 来源的腿画成**点线**并在图例注明「直线估算」。其它日为 `paper-300` 2px。
- 路线出现时执行笔迹动画（§2.4）。
- 点位点击 → `selectedPoiId` 置位；手账页日程中该站高亮并滚动入视；同时底部日程带居中该站。
- 信息窗：纸片风格（paper-50、双线边框、4px 圆角），显示名称、到达-离开时间、分类、地址、预估花费、`detail_url`/`booking_url`（`rel="noopener noreferrer" target="_blank"`）。**文本一律通过 DOM API `textContent` 或 VNode 构造，禁止 innerHTML。**

### 5.2 无 Key 降级（SVG 拓扑图）
- 同样铺满全屏，背景为纸色 + 淡淡的经纬网格线（paper-200，1px）。
- 按真实经纬度做等距投影，保持长宽比，边距同 5.1。
- 点位与路线样式与高德版**完全一致**（共用一套 marker SVG 组件），确保降级后观感统一。
- 右下角小标注（手写体）：「地图为示意拓扑 · 配置高德 Key 后显示实景」。
- 无任何有坐标的点时：中央显示一个空罗盘线稿 + 「地图将随行程出现」。

---

## 6. 每日时间轴

### 6.1 手账页内 `TimelineTab.vue`（重写）
- 顶部**日选择器**：横向"书签"（Day 1 / Day 2 …，下方日期 + 星期；天气小图标取自当日 `weather`，雨天带雨滴）。选中书签为朱砂下划线 + 衬线加粗。数据 `selectedDayIndex` 双向绑定。
- 日标题：`theme` 衬线 22px；右侧小字等宽 `通勤 X min · Y km · ¥Z`。
- **站点列表**为竖向时间轴：
  - 左列：到达时间（等宽 14px，ink-900），其下离开时间（ink-400）。
  - 中线：1px 墨线贯穿；节点沿用地图 marker 的同款图标与颜色。
  - 右侧内容：名称（衬线 16）+ 分类/评分 + 停留时长。`meal_slot` 的站点右上角有「午 / 晚」小印章。
  - **站间通勤**：两站之间一段**虚线 + 交通图标 + `X min · Y km`**（`transit_from_prev`），`wait_minute > 0` 时显示赭黄批注「等待 N 分钟（未开门）」。
  - `notes` 以手写体小字呈现在站点下方。
  - 营业时间冲突风险（violations 中匹配该站）→ 站点左侧加赭黄/朱砂竖条与图标。
- hover / 点击站点 ↔ 地图联动（`selectedPoiId`）。
- 空日（`stops.length === 0`）：展示线稿插画 + 「这一天还空着」。

### 6.2 底部日程带（新增 `DayStrip.vue`）
- 与 6.1 数据相同，但为**横向缩略时间轴**：以一天时间（`day_start_minute`–`day_end_minute`）为 X 轴，每站一个按停留时长缩放的色块（颜色同点位类型），块间用通勤细线连接，餐次块带印章角标。
- 悬停显示 tooltip；点击与地图/时间轴联动。可上拉扩展为 60vh 时显示完整竖向时间轴（复用 6.1 组件）。

---

## 7. 抽屉与副页面

统一规范：从右侧滑入、宽 `min(480px, 92vw)`、纸色底、左缘双线边框；打开时地图不变暗，仅手账页轻微后退（`opacity:.9`）；`Esc` 关闭；焦点陷阱。

### 7.1 历史行程 `TripHistoryDrawer.vue`
- 以**"旧车票/票根"列表**展示 `trips`：左侧大号衬线城市名（`destination ?? title`），右侧等宽日期，状态用印章式小标签（规划中=黛青、待确认=赭黄、已完成=苔绿、失败/取消=朱砂/灰）。
- 顶部「新建行程」主按钮（回到 §4.2 封面）。
- 每项右侧「⋯」菜单：删除（需二次确认，文案强调"将级联删除该行程的所有记录与追踪"），确认弹层使用就地展开而非全局 modal。
- 加载骨架：灰色纸条，不使用 shimmer 光效，使用静态淡色块。
- 空：线稿旅行箱 + 「还没有行程，去规划第一趟吧」。

### 7.2 偏好档案 `PreferencesDrawer.vue`
- 排版为一张"**旅行者档案卡**"：出发城市、同行人、节奏（三选一分段控件：从容 / 均衡 / 紧凑）、预算（数字 + 范围切换"总预算/人均"）、交通偏好（驾车 / 公共交通 / 步行）、饮食忌口、偏好标签、避雷标签（标签输入控件）。
- 保存：底部固定「保存档案」+ 次级「重置」「清除全部」（`deletePreferences`，二次确认）。保存成功以"盖章"小动画反馈。
- 字段说明使用手写体小字。

### 7.3 执行追踪 `TraceDrawer.vue` —— "编辑台日志"
面向评委/开发者展示系统能力，**要好看且信息密度高**：
- 顶部 4 个大数字（衬线 40px + 小标签）：总耗时、LLM 调用次数、总 Tokens、缓存命中率。
- **瀑布图**：`spans` 按节点画水平条，并行 worker（`worker_id` 非空）并排画在同一泳道组并以括号标注"并行"；条颜色：成功=黛青，失败=朱砂，缓存命中=苔绿。条上不放字，右侧标注 `node · elapsed_ms`（等宽）。
- 并行加速比：用一个双条对比（`worker_sum_ms` 串行 vs `worker_wall_ms` 实际）+ 手写体「并行加速 ×N.N」。
- 数据源与修复轮次：`data_sources`、`repair_rounds`、`map_api_calls` 以"账本"两列表格呈现。
- 历史 run 切换：下拉选择 `tracesHistory`。无数据时给出空状态。

---

## 8. 优化对比 `OptimizationTab.vue` 与 出行住宿 `LogisticsTab.vue`

### 8.1 优化对比（核心卖点，要做得有说服力）
- 主视觉：**横向对比条**（每个基线一行）。行：`朴素顺序排法 / 最近邻排法 / 本方案` 等（取 `baselines` + 本方案）。X 轴为总通勤分钟数，本方案为朱砂实心条，其余为 paper-300；条末显示数值，并在本方案条后用手写体标注「少 X%」（`transit_saved_percent`）。
- 其下 4 个小指标（衬线大数字）：POI 锚定率 `poi_grounded_rate`、行程锚定率 `itinerary_grounded_rate`、违规数 `violation_count`、平均每站通勤 `avg_transit_per_stop_min`。违规=0 时配一枚苔绿"无冲突"印章。
- 说明文字一段（静态）：解释"算法负责坐标与时间窗，模型负责理解与叙事"，≤ 80 字。

### 8.2 出行与住宿
- **城际交通**：`logistics.intercity_options` 的每一项渲染为**车票样式小卡**（左：出发 → 到达城市；中：方式 / 时长 / 班次（取可用字段，缺失省略）；右：价格等宽）；`hub_transfer_tips` 作为手写体批注。
- **出发城市编辑**：行内编辑 + 复选「同时保存到偏好」→ `updateTripOrigin`，提交期间 `originUpdating` 显示局部 loading（卡片顶部 2px 朱砂进度线，无转圈）。
- **住宿**：`hotel_anchor` 一张大票据（名称、地址、评分、价格 + `price_source` 徽标、预订链接）。
- **费用拆分**：`estimated_hotel/ticket/meal/transit/land_total` 以**一条水平堆叠带 + 账本明细**呈现，每段颜色固定，旁注价格置信度图例。`budget_cny` 存在时，在带上画一条预算刻度线（超出则刻度线朱砂 + 批注）。

---

## 9. 状态、反馈与边界情况

| 场景 | 呈现 |
|---|---|
| `isStreaming` | 输入栏右侧主按钮变为「停止」（描边朱砂）；顶部书脊下方一条 2px 墨线从左到右不定长游走（reduced-motion 下为静态） |
| `isCancelling` | 按钮文案「正在收笔…」，禁用 |
| `409 RUN_IN_PROGRESS` | 手账页顶部批注块（文案见 `formatApiErrorMessage`），提供「停止当前任务」按钮 |
| 断线重连 | 书脊下方窄提示「连接中断，正在补全（第 n/3 次）」；成功后消失，无需提示 |
| `waiting_hitl` 恢复进入 | 直接把 `pendingInterrupt` 对应卡片置于叙事流底部并滚动到位 |
| `failed` | 叙事流末尾朱砂批注 +「重新规划」按钮 |
| `cancelled` | 灰色批注「已中止」+「继续」按钮（等同重发上一条） |
| 超长文本 / 空数据 | 所有数据缺失字段**省略而非显示 `null/undefined`**；评分为 `null` 显示「—」 |
| 价格来源 `default_heuristic` | 价格后追加手写体小标「约」 |
| 超窄内容 | 名称 `line-clamp-2`，数字不换行（`whitespace-nowrap`） |

输入栏 `⑤`：
- 位于手账页底部，纸色、顶部 1px 墨线；多行 textarea（1–6 行自适应），`Enter` 发送，`Shift+Enter` 换行；中文输入法组合期间（`isComposing`）不得发送。
- 左侧附件位**不要**（无此功能）。右侧发送为圆形朱砂按钮 + 纸色箭头图标。
- 行程完成后，placeholder 变为「想调整什么？比如：第二天少走点路」。

---

## 10. 组件与文件清单

保留：`api/*`、`composables/useTripWorkspace.ts`、`types/api.ts`、`utils/*`、`SafeMarkdown.vue`（可仅调样式）。

重写 / 新增：

```
src/
  styles/
    main.css                 # @theme 令牌、纸纹、字体 @font-face、基础排版、动效关键帧
    paper.css                # 双线边框、撕口、印章、批注 等可复用工具类 (@utility)
  assets/fonts/              # 自托管字体子集 (woff2)
  components/
    ui/
      PaperCard.vue          # 纸片容器 (variant: plain | ticket | note)
      Stamp.vue              # 印章 (text, tone, rotate)
      Annotation.vue         # 手写体批注块 (tone: info|warn|error)
      InkButton.vue          # 按钮 (primary 朱砂 | ghost | text)
      Chip.vue               # 标签/多选 Chip
      SegmentedControl.vue
      PinIcon.vue            # 地图/时间轴共用的点位图标 (type, index, selected)
      Drawer.vue             # 抽屉容器 (焦点陷阱、Esc)
      BottomSheet.vue        # 平板/手机吸附式面板
    TopBar.vue
    Cover.vue                # 空状态封面 (新)
    ChatPanel.vue
    WorkerProgressCard.vue
    Hitl1Card.vue
    Hitl2Card.vue
    ItineraryHeader.vue      # 扉页 (新)
    TimelineTab.vue
    DayStrip.vue             # 底部日程带 (新)
    LogisticsTab.vue
    OptimizationTab.vue
    ItineraryMap.vue
    TripHistoryDrawer.vue
    PreferencesDrawer.vue
    TraceDrawer.vue
  App.vue                    # 布局编排 + 响应式切换
```

- 所有组件使用 `<script setup lang="ts">`；props / emits 强类型；不得 `any`。
- 状态一律来自 `useTripWorkspace()`，在 `App.vue` 中创建一次并通过 props/emit 下发（或 provide/inject），**组件内不直接调用 API**。
- 新组件需为核心逻辑（HITL 提交载荷、日期色带选择、成本堆叠计算、瀑布图布局）编写 vitest 单测。

---

## 11. 提交载荷（务必与后端一致）

- HITL1 确认 → `ResumeStreamRequest`：`{ action: 'confirm', destination, start_date, days?, origin_city }`；换想法 → `{ action: 'revise', message }`。
- HITL2 确认 → `{ action: 'confirm', selected_poi_ids, custom_pois, selected_hotel_id, custom_hotel, dietary_restrictions }`。
- `days` 由所选日期窗口 `end_date - start_date + 1` 推算。
- 重复点击保护：提交后立即禁用确认按钮，直至收到下一个事件。

---

## 12. 验收清单（实现者自测）

1. `npm run build` 与 `npm run test` 均通过。
2. 全仓库 grep 无 `v-html`、`innerHTML`、`EventSource`、外链字体/CDN 样式。
3. 在**无高德 Key、全 Mock 模式**下，可完整走通：输入 → HITL1 盖章 → 并行进度 → HITL2 盖章 → 行程 → 优化对比 → 追踪抽屉 → 历史 → 偏好。
4. 1440×900、1024×768、390×844 三个视口无横向滚动、无元素重叠；地图 `fitView` 不被面板遮挡。
5. 仅用键盘可完成整条流程；所有按钮有可见焦点环；开启 `prefers-reduced-motion` 时无位移动画。
6. 页面中无任何紫色/渐变背景/发光阴影；对比度抽检（正文、次要文字、批注文字、印章文字）≥ 4.5:1。
7. 截图自检：首屏（封面）、HITL1、HITL2、行程完成（地图+时间轴+日程带）、追踪抽屉，五张图应让人第一眼认出是"手账/地图册"而非通用后台。

---

## 13. 实施顺序建议

1. 令牌 + 字体 + `ui/*` 基础组件 + 纸张工具类（先做一张静态样张页）。
2. `App.vue` 布局骨架 + 响应式 + 地图全屏层（含降级）。
3. 封面 + 对话叙事 + 页边注 + 并行进度。
4. HITL1 / HITL2 卡。
5. 扉页 + 时间轴 + 日程带 + 地图联动。
6. 优化对比 + 出行住宿。
7. 三个抽屉。
8. 动效打磨、无障碍与响应式走查、测试补齐。
