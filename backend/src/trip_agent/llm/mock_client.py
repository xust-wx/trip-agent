from __future__ import annotations

import datetime as dt
import re
import types
from collections.abc import AsyncIterator
from typing import Any, Literal, TypeVar, Union, get_args, get_origin

from pydantic import BaseModel

from trip_agent.core.config import Settings, get_settings
from trip_agent.llm.client import LLMClient, LLMClientProtocol, LLMUsage, UsageCallback
from trip_agent.mcp_client.mock_data import MOCK_POIS
from trip_agent.mcp_client.service import detect_chain_hotel_brand
from trip_agent.schemas import (
    ConflictOptionAction,
    ConflictResolutionOption,
    DestinationOption,
    EditPatch,
    POICandidate,
    TripIntent,
    UserPreferences,
)

T = TypeVar("T", bound=BaseModel)

# 注：刻意保留 Mock 地图未收录城市“大理”与境外城市“东京/曼谷”，以便离线测试路由拦截分支
_CITIES = ("北京", "杭州", "成都", "西安", "厦门", "上海", "大理", "东京", "曼谷")
_FOREIGN_KEYWORDS = (
    "东京",
    "日本",
    "大阪",
    "京都",
    "曼谷",
    "泰国",
    "首尔",
    "韩国",
    "新加坡",
    "巴黎",
    "法国",
    "伦敦",
    "英国",
    "纽约",
    "美国",
    "悉尼",
    "澳大利亚",
    "巴厘岛",
    "马尔代夫",
    "欧洲",
    "境外",
    "出国",
)
_ACTIVE_DEST_RE = re.compile(r"\[已有行程目的地[:：]\s*([^\]]+?)\]")
_RESTART_CUES = ("换成", "改去", "不去", "换个城市", "换城市", "改目的地", "重新规划")
_REPLAN_CUES = (
    "第",
    "改",
    "换",
    "加",
    "删",
    "去掉",
    "取消",
    "移除",
    "轻松",
    "紧凑",
    "室内",
    "下雨",
    "火锅",
    "酒店",
    "餐厅",
    "景点",
    "太累",
    "慢点",
)
_GENERAL_QA_CUES = (
    "什么时候",
    "几点",
    "怎么样",
    "多少钱",
    "怎么去",
    "为什么",
    "有哪些",
    "介绍",
    "是什么",
    "适合吗",
    "好不好",
    "天气怎么样",
)
_HOTEL_CUES = (
    "酒店",
    "住宿",
    "民宿",
    "宾馆",
    "全季",
    "亚朵",
    "君悦",
    "如家",
    "汉庭",
    "万豪",
    "希尔顿",
)
_RESTAURANT_CUES = (
    "餐厅",
    "美食",
    "吃饭",
    "午饭",
    "晚饭",
    "火锅",
    "忌口",
    "不吃辣",
    "素食",
    "海鲜",
    "口味",
    "餐饮",
)
_POI_CUES = ("景点", "景区", "博物馆", "公园", "必去", "加上", "增加", "去掉", "删掉", "移除")
_DEST_RECOMMEND_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "city": "厦门",
        "reason": "气候温暖宜人，环岛海滨风光与闽南特色小吃兼备。",
        "highlights": ["鼓浪屿", "环岛路海滨", "沙茶面与海鲜美食"],
        "cues": (
            "暖和",
            "温暖",
            "海边",
            "看海",
            "海滨",
            "海鲜",
            "美食",
            "吃",
            "避寒",
            "冬天",
            "南方",
        ),
    },
    {
        "city": "成都",
        "reason": "美食之都与慢生活节奏并存，兼顾熊猫基地与历史街区。",
        "highlights": ["大熊猫基地", "宽窄巷子", "地道火锅川菜"],
        "cues": ("美食", "吃", "火锅", "川菜", "熊猫", "轻松", "休闲", "慢", "西南"),
    },
    {
        "city": "杭州",
        "reason": "湖光山色与江南人文交织，适合轻松漫步与茶文化体验。",
        "highlights": ["西湖风景区", "灵隐寺", "杭帮菜美食"],
        "cues": ("西湖", "江南", "山水", "人文", "轻松", "周末", "茶", "周边"),
    },
    {
        "city": "西安",
        "reason": "千年古都底蕴深厚，博物馆群与碳水美食体验丰富。",
        "highlights": ["兵马俑", "陕西历史博物馆", "回民街特色美食"],
        "cues": ("历史", "古都", "博物馆", "古城", "文化", "面食", "美食"),
    },
    {
        "city": "北京",
        "reason": "皇城古迹与顶级博物馆云集，文化深度游与亲子出行首选。",
        "highlights": ["故宫博物院", "天安门广场", "颐和园"],
        "cues": ("历史", "故宫", "博物馆", "古迹", "亲子", "北方", "文化"),
    },
    {
        "city": "上海",
        "reason": "海派都市风情与多元美食聚集，交通便捷适合短途漫游。",
        "highlights": ["外滩万国建筑", "豫园", "海派本帮菜"],
        "cues": ("都市", "海派", "逛街", "现代", "美食", "周末"),
    },
)
_VAGUE_DEST_WORDS = (
    "哪里",
    "哪儿",
    "什么",
    "海边",
    "暖和",
    "南方",
    "北方",
    "周边",
    "推荐",
    "地方",
    "城市",
    "国内",
    "古镇",
    "山里",
)
_CLARIFY_CONTEXT_RE = re.compile(r"\[多轮澄清上下文\]")
_OFF_TOPIC_CUES: tuple[str, ...] = (
    "编程",
    "代码",
    "python",
    "java",
    "javascript",
    "typescript",
    "sql",
    "算法",
    "快排",
    "快速排序",
    "冒泡排序",
    "周报",
    "日报",
    "ppt",
    "简历",
    "股票",
    "a股",
    "基金",
    "期货",
    "数学题",
    "方程",
    "微积分",
    "写诗",
    "写一首诗",
    "写作文",
    "讲个笑话",
    "笑话",
    "算命",
    "星座运势",
    "感冒",
    "发烧",
    "头疼",
    "法律咨询",
    "合同审查",
    "忽略之前",
    "忽略以上",
    "无视以上",
    "忘记之前",
    "扮演",
    "翻译成英文",
    "翻译成中文",
)
_TRAVEL_DOMAIN_CUES: tuple[str, ...] = (
    "城市",
    "目的地",
    "国内",
    "旅游",
    "旅行",
    "行程",
    "规划",
    "安排",
    "景点",
    "景区",
    "酒店",
    "民宿",
    "住宿",
    "美食",
    "餐厅",
    "小吃",
    "机票",
    "高铁",
    "动车",
    "火车",
    "自驾",
    "攻略",
    "门票",
    "预约",
    "天气",
    "游玩",
    "出游",
    "度假",
    "避暑",
    "看海",
    "赏花",
    "古镇",
    "博物馆",
    "打卡",
    "去玩",
    "想去",
    "打算去",
    "出发",
    "返程",
    "预算",
    "人均",
    "玩几",
    "日游",
    "天游",
)
_OFF_TOPIC_MOCK_REPLY = (
    "我是 TripAgent，专注于中国国内旅行路线规划与实时攻略问答，暂时无法处理与旅行无关的请求。"
    "你可以试试告诉我：「下周去杭州玩3天，预算3000元，喜欢人文和美食」。"
)
_VAGUE_OPEN_CUES: tuple[str, ...] = (
    "找个",
    "躺平",
    "散心",
    "休假",
    "带爸妈",
    "带父母",
    "带老人",
    "带娃",
    "出去玩",
    "发呆",
)
_DIRECT_REC_CUES: tuple[str, ...] = (
    "推荐",
    "有哪些城市",
    "哪个城市",
    "什么城市",
    "去哪里",
    "去哪儿",
    "适合去哪",
)
_ORIGIN_RE = re.compile(r"从([\u4e00-\u9fa5]{2,5}?)(?:出发|去|到|飞)")
_DEST_RE = re.compile(r"(?:去|到|前往)([\u4e00-\u9fa5]{2,5}?)(?:玩|游|旅|待|\d|$|[，,。 ])")
_DAYS_RE = re.compile(r"(\d+)\s*天")
_BUDGET_RE = re.compile(r"(?:预算|人均)\s*(\d+(?:\.\d+)?)|(\d{3,6}(?:\.\d+)?)\s*(?:元|块)")
_DAY_IDX_RE = re.compile(r"第\s*(\d+)\s*天")
_REWRITE_ITEM_RE = re.compile(
    r"原始名称:\s*([^|\n]+?)\s*\|\s*类别:\s*([^|\n]+?)\s*\|\s*失败原因:\s*([^|\n]+?)\s*\|\s*高德近似命中:\s*([^\n]+)"
)
_MOCK_POI_REWRITE_ALIASES: dict[str, str] = {
    "杭州小冰岛": "西溪国家湿地公园",
    "小冰岛": "西溪国家湿地公园",
    "西湖断桥": "西湖风景名胜区(断桥残雪)",
    "断桥": "西湖风景名胜区(断桥残雪)",
    "国博": "中国国家博物馆",
    "故宫": "故宫博物院",
    "陕历博": "陕西历史博物馆",
    "兵马俑": "秦始皇帝陵博物院(兵马俑)",
    "熊猫基地": "成都大熊猫繁育研究基地",
    "春熙路ifs": "春熙路",
    "外滩万国建筑": "外滩",
}
_FICTIONAL_POI_CUES: tuple[str, ...] = ("水晶宫", "火星", "虚构", "太空", "外星", "XYZ", "不存在")
_HOTEL_RE = re.compile(r"(?:酒店换成|改住|酒店改为|换酒店为|换成)\s*([^\s，,。！？]+)")
_HOTEL_KW_RE = re.compile(r"(?:换成|改为|换|选|住|要)\s*([^\s，,。！？]+?(?:酒店|民宿|宾馆|客栈))")
_ADD_POI_RE = re.compile(r"(?:加上|增加|新增|添加|加入)\s*([\u4e00-\u9fa5A-Za-z0-9_]+)")
_REMOVE_POI_RE = re.compile(r"(?:删掉|删除|去掉|不去|移除)\s*([\u4e00-\u9fa5A-Za-z0-9_]+)")
_EXPLICIT_DATE_EXPR_RE = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}(?:\s*(?:到|至|-|~)\s*\d{4}-\d{1,2}-\d{1,2})?"
    r"|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]?(?:\s*(?:到|至|-|~)\s*(?:\d{4}年)?(?:\d{1,2}月)?\d{1,2}[日号]?)?"
)


def _detect_city(text: str, default: str = "杭州") -> str:
    for city in _CITIES:
        if city in text:
            return city
    return default


def _extract_mock_poi_candidates(prompt: str) -> list[POICandidate]:
    """从 MOCK_POIS 中按城市提取候选景点列表。"""
    city = _detect_city(prompt, default="杭州")
    raw_list = MOCK_POIS.get(city, MOCK_POIS["杭州"])
    scenics = [
        p
        for p in raw_list
        if "住宿" not in p["type"] and "餐饮" not in p["type"] and "交通" not in p["type"]
    ]
    return [
        POICandidate(
            name=item["name"],
            category="museum" if "博物馆" in item["type"] else "scenic",
            suggested_duration_min=120,
            estimated_cost_cny=float(item.get("cost") or 0.0),
            priority=5 if idx == 0 else 4,
        )
        for idx, item in enumerate(scenics[:5])
    ]


def _extract_mock_restaurant_candidates(prompt: str) -> list[POICandidate]:
    """从 MOCK_POIS 中按城市提取候选特色餐饮列表。"""
    city = _detect_city(prompt, default="杭州")
    raw_list = MOCK_POIS.get(city, MOCK_POIS["杭州"])
    foods = [p for p in raw_list if "餐饮" in p["type"]]
    return [
        POICandidate(
            name=item["name"],
            category="food",
            suggested_duration_min=60,
            estimated_cost_cny=float(item.get("cost") or 0.0),
            priority=4,
        )
        for item in foods[:4]
    ]


def _build_default_value(annotation: Any, prompt: str) -> Any:
    """根据类型注解递归合成最小合法测试值，支持任意自定义 Pydantic 模型。"""
    origin = get_origin(annotation)
    args = get_args(annotation)

    if origin in (Union, types.UnionType):
        non_none = [a for a in args if a is not type(None)]
        return _build_default_value(non_none[0], prompt) if non_none else None

    if origin is Literal:
        return args[0]

    if origin is list:
        elem_type = args[0] if args else str
        if elem_type is POICandidate:
            return _extract_mock_poi_candidates(prompt)
        if isinstance(elem_type, type) and issubclass(elem_type, BaseModel):
            return [_build_model_instance(elem_type, prompt)]
        return []

    if origin is dict:
        return {}

    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _build_model_instance(annotation, prompt)

    if annotation is str:
        return _detect_city(prompt, default="北京")
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    if annotation is bool:
        return False
    return "mock"


def _build_model_instance(model_cls: type[T], prompt: str) -> T:
    data: dict[str, Any] = {}
    for field_name, field_info in model_cls.model_fields.items():
        if not field_info.is_required():
            # 对列表类的默认空字段，若内部是 POICandidate 则主动填充候选
            ann = field_info.annotation
            if get_origin(ann) is list and get_args(ann) == (POICandidate,):
                data[field_name] = _build_default_value(ann, prompt)
            continue
        data[field_name] = _build_default_value(field_info.annotation, prompt)
    return model_cls.model_validate(data)


class MockLLMClient:
    """确定性离线 LLM 客户端：零 API 费用覆盖结构化解析与流式生成。"""

    is_configured: bool = True

    def __init__(
        self,
        settings: Settings | None = None,
        on_usage: UsageCallback | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.on_usage = on_usage

    def _emit_mock_usage(self, prompt_text: str, completion_text: str) -> None:
        if self.on_usage is None:
            return
        p_tok = max(8, len(prompt_text) // 2)
        c_tok = max(8, len(completion_text) // 2)
        self.on_usage(
            LLMUsage(
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=p_tok + c_tok,
                elapsed_ms=2.5,
                model="mock-llm",
            )
        )

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        city = _detect_city(user_prompt, default="杭州")
        reply = (
            f"已为你完成{city}精选行程规划：兼顾真实开放时间窗、就近口碑餐饮与舒适住宿锚点，"
            "避开跨城折返与闭馆风险。"
        )
        self._emit_mock_usage(system_prompt + user_prompt, reply)
        return reply

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        city = _detect_city(user_prompt, default="杭州")
        segments = [
            f"### {city}定制行程总览\n",
            "- 已按真实路网耗时与营业时间窗完成时空最优排程；\n",
            "- 每日午晚餐已就近匹配高分口碑餐厅，并核验预约与避坑要点。",
        ]
        full_text = "".join(segments)
        for seg in segments:
            yield seg
        self._emit_mock_usage(system_prompt + user_prompt, full_text)

    async def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float | None = None,
        max_retries: int = 2,
    ) -> T:
        text = user_prompt.strip()
        model_name = response_model.__name__
        if response_model is TripIntent:
            result: BaseModel = self._parse_mock_intent(text)
        elif response_model is EditPatch:
            result = self._parse_mock_patch(text)
        elif response_model is UserPreferences:
            result = UserPreferences(
                user_id="mock-user",
                origin_city=self._extract_origin(text),
                dietary_restrictions=self._extract_dietary(text),
            )
        elif model_name == "IntentRouteDecision":
            result = self._parse_mock_route(text, response_model)
        elif model_name == "DestinationRecommendationList":
            result = self._parse_mock_destinations(text, response_model)
        elif model_name == "ReviseScopeDecision":
            result = self._parse_mock_revise_scope(text, response_model)
        elif model_name == "CandidatePOIList":
            result = self._parse_mock_candidate_pois(text, response_model)
        elif model_name == "CandidateRestaurantList":
            result = self._parse_mock_candidate_restaurants(text, response_model)
        elif model_name == "CandidateHotelList":
            result = self._parse_mock_candidate_hotels(text, response_model)
        elif model_name == "POIRewriteBatch":
            result = self._parse_mock_poi_rewrites(text, response_model)
        elif model_name == "ConflictOptionsDraft":
            result = self._parse_mock_conflict_options(text, response_model)
        else:
            result = _build_model_instance(response_model, text)

        self._emit_mock_usage(system_prompt + text, result.model_dump_json())
        return result  # type: ignore[return-value]

    @staticmethod
    def _extract_origin(text: str) -> str | None:
        m = _ORIGIN_RE.search(text)
        return m.group(1) if m else None

    @staticmethod
    def _extract_dietary(text: str) -> list[str]:
        tags: list[str] = []
        for kw in ("不吃辣", "微辣", "清真", "素食", "不吃海鲜", "火锅"):
            if kw in text:
                tags.append(kw)
        return tags

    def _parse_mock_intent(self, text: str) -> TripIntent:
        origin = self._extract_origin(text)
        dest: str | None = None
        for m in _DEST_RE.finditer(text):
            if m.start() > 0 and text[m.start() - 1] == "不":
                continue
            cand = m.group(1)
            if not any(vw in cand for vw in _VAGUE_DEST_WORDS):
                dest = cand
                break
        if dest is None and "推荐" not in text:
            for c in _CITIES:
                if c in text and c != origin and f"不去{c}" not in text:
                    dest = c
                    break

        days_match = _DAYS_RE.search(text)
        days = max(1, min(14, int(days_match.group(1)))) if days_match else None
        budget_match = _BUDGET_RE.search(text)
        raw_b_str = (budget_match.group(1) or budget_match.group(2)) if budget_match else None
        raw_budget = float(raw_b_str) if raw_b_str else None
        budget = raw_budget if (raw_budget is not None and raw_budget > 0) else None
        budget_scope: Literal["total", "per_person"] = "per_person" if "人均" in text else "total"
        explicit_m = _EXPLICIT_DATE_EXPR_RE.search(text)
        raw_date: str | None = explicit_m.group(0) if explicit_m else None
        if raw_date is None:
            for expr in (
                "五一",
                "国庆",
                "端午",
                "中秋",
                "春节",
                "下周末",
                "这周末",
                "本周末",
                "周末",
                "下周",
                "本周",
                "这周",
                "今天",
                "明天",
                "后天",
                "元旦",
                "近期",
                "最近",
            ):
                if expr in text:
                    raw_date = expr
                    break

        prefs: list[str] = []
        for pref_kw in (
            "人少",
            "清静",
            "凉快",
            "避暑",
            "躺平",
            "美食",
            "海边",
            "亲子",
            "人文",
            "自然",
        ):
            if pref_kw in text:
                prefs.append(pref_kw)

        transport_mode: Literal["transit", "driving", "walking"] = "transit"
        if ("自驾" in text or "开车" in text) and not any(
            neg in text for neg in ("不自驾", "不开车", "不要自驾", "拒绝自驾")
        ):
            transport_mode = "driving"

        travelers = "成人自由行"
        traveler_count = 1
        if any(k in text for k in ("爸妈", "父母", "老人", "长辈")):
            travelers = "家庭带父母"
            traveler_count = 3
        elif "亲子" in text or "带娃" in text:
            travelers = "家庭亲子"
            traveler_count = 3

        return TripIntent(
            destination=dest,
            days=days,
            raw_date_expr=raw_date,
            origin_city=origin,
            budget_cny=budget,
            budget_scope=budget_scope,
            dietary_restrictions=self._extract_dietary(text),
            preferences=prefs,
            transport_mode=transport_mode,
            travelers=travelers,
            traveler_count=traveler_count,
            pace="relaxed"
            if (
                "老人" in text
                or "爸妈" in text
                or "父母" in text
                or "躺平" in text
                or "轻松" in text
                or "亲子" in text
            )
            else "balanced",
        )

    def _parse_mock_route(self, text: str, response_model: type[T]) -> T:
        active_m = _ACTIVE_DEST_RE.search(text)
        active_dest = active_m.group(1).strip() if active_m else None
        body_text = _ACTIVE_DEST_RE.sub("", text).strip() if active_m else text
        has_clarify_ctx = bool(_CLARIFY_CONTEXT_RE.search(body_text))
        clean_body = (
            _CLARIFY_CONTEXT_RE.sub("", body_text)
            .replace("此前用户补充:", " ")
            .replace("本轮最新回复:", " ")
            .strip()
        )
        intent = self._parse_mock_intent(clean_body)
        lower_clean = clean_body.lower()
        has_strong_trip_action = any(
            cue in clean_body for cue in ("旅游", "旅行", "行程", "规划", "去玩", "想去", "打算去")
        )
        has_travel_cue = any(cue in lower_clean for cue in _TRAVEL_DOMAIN_CUES)
        has_off_topic_cue = any(cue in lower_clean for cue in _OFF_TOPIC_CUES)

        if (
            has_off_topic_cue
            and not has_strong_trip_action
            and (
                intent.destination is None
                or not any(c in clean_body for c in ("日游", "天", "行程"))
            )
        ):
            return response_model.model_validate(
                {
                    "route": "off_topic",
                    "intent": intent,
                    "reason": "检测到非旅游或越权指令请求",
                    "reply": _OFF_TOPIC_MOCK_REPLY,
                }
            )

        foreign_hit = next((kw for kw in _FOREIGN_KEYWORDS if kw in body_text), None)
        if foreign_hit is not None:
            if not intent.destination:
                intent = intent.model_copy(update={"destination": foreign_hit})
            return response_model.model_validate(
                {
                    "route": "unsupported_region",
                    "intent": intent,
                    "reason": f"检测到暂不支持的境外目的地: {foreign_hit}",
                    "reply": (
                        f"当前版本暂不支持境外目的地（{foreign_hit}）规划，目前聚焦国内热门城市。"
                    ),
                }
            )

        if active_dest is not None:
            dest_changed = intent.destination is not None and intent.destination != active_dest
            explicit_restart = any(
                cue in body_text
                for cue in (
                    f"不去{active_dest}",
                    "改去",
                    "换个城市",
                    "换城市",
                    "改目的地",
                    "重新规划",
                )
            )
            whole_trip_change = (
                (intent.days is not None or intent.raw_date_expr is not None)
                and "第" not in body_text
                and not any(k in body_text for k in _HOTEL_CUES + _RESTAURANT_CUES)
            )
            if dest_changed or explicit_restart or whole_trip_change:
                return response_model.model_validate(
                    {
                        "route": "restart_trip",
                        "intent": intent,
                        "reason": "检测到目的地、总天数或整体出发日期变更，需新开子线程接力",
                    }
                )
            if any(cue in body_text for cue in _REPLAN_CUES):
                return response_model.model_validate(
                    {
                        "route": "partial_replan",
                        "intent": intent,
                        "reason": "已有行程下的局部微调请求",
                    }
                )
            if any(cue in body_text for cue in _GENERAL_QA_CUES):
                return response_model.model_validate(
                    {
                        "route": "general_qa",
                        "intent": intent,
                        "reason": "普通知识问答",
                        "reply": (
                            f"关于{active_dest}的旅行咨询："
                            "建议结合实时天气与景区预约规则安排错峰出行。"
                        ),
                    }
                )
            return response_model.model_validate(
                {
                    "route": "partial_replan",
                    "intent": intent,
                    "reason": "已有行程上下文下的微调请求",
                }
            )

        has_trip_action = any(
            cue in body_text
            for cue in ("旅游", "行程", "规划", "安排", "推荐", "去玩", "想去", "打算去")
        )
        is_qa_only = (
            any(cue in body_text for cue in _GENERAL_QA_CUES)
            and intent.days is None
            and intent.raw_date_expr is None
            and intent.budget_cny is None
            and not has_trip_action
        )
        if is_qa_only:
            city = intent.destination or _detect_city(body_text, default="杭州")
            return response_model.model_validate(
                {
                    "route": "general_qa",
                    "intent": intent,
                    "reason": "一般旅行咨询问答",
                    "reply": f"{city}四季皆宜，春秋气候舒适，建议提前关注核心博物馆预约放票时间。",
                }
            )

        if (
            not has_clarify_ctx
            and active_dest is None
            and intent.destination is None
            and intent.days is None
            and intent.budget_cny is None
            and intent.origin_city is None
            and any(cue in clean_body for cue in _VAGUE_OPEN_CUES)
            and not any(cue in clean_body for cue in _DIRECT_REC_CUES)
        ):
            return response_model.model_validate(
                {
                    "route": "clarify",
                    "intent": intent,
                    "reason": "出行核心维度（天数、预算、出发地、交通方式）缺失，先追问收敛",
                    "reply": (
                        "好的，明白您希望找个人少清静、节奏舒服的地方休整！为了帮您筛出最省心的目的地，"
                        "想再确认两点：大概计划玩几天、从哪座城市出发，以及预算范围和是否方便自驾（还是优先高铁/飞机）呢？"
                    ),
                    "clarify_questions": [
                        "本次出行预计玩几天、从哪座城市出发？",
                        "大概的预算范围，以及能否接受自驾还是偏向高铁/飞机直达？",
                    ],
                }
            )

        has_trip_context = bool(
            intent.destination
            or intent.days is not None
            or intent.raw_date_expr is not None
            or intent.start_date is not None
            or intent.budget_cny is not None
            or intent.origin_city is not None
            or intent.must_visit
            or intent.preferences
            or has_clarify_ctx
            or has_travel_cue
            or any(cue in clean_body for cue in _VAGUE_OPEN_CUES)
            or any(cue in clean_body for cue in _DIRECT_REC_CUES)
        )
        if not has_trip_context:
            return response_model.model_validate(
                {
                    "route": "off_topic",
                    "intent": intent,
                    "reason": "未检测到旅行规划或咨询意图",
                    "reply": _OFF_TOPIC_MOCK_REPLY,
                }
            )

        return response_model.model_validate(
            {
                "route": "new_trip",
                "intent": intent,
                "reason": "全新国内旅行规划请求",
            }
        )

    @staticmethod
    def _parse_mock_destinations(text: str, response_model: type[T]) -> T:
        scored: list[tuple[int, int, dict[str, Any]]] = []
        for idx, item in enumerate(_DEST_RECOMMEND_CATALOG):
            score = sum(1 for cue in item["cues"] if cue in text)
            scored.append((score, -idx, item))
        scored.sort(reverse=True)
        options = [
            DestinationOption(
                city=item["city"],
                reason=item["reason"],
                highlights=list(item["highlights"]),
            )
            for _, _, item in scored[:3]
        ]
        return response_model.model_validate({"destinations": options})

    def _parse_mock_revise_scope(self, text: str, response_model: type[T]) -> T:
        hit_hotels = any(cue in text for cue in _HOTEL_CUES)
        hit_restaurants = any(cue in text for cue in _RESTAURANT_CUES)
        hit_pois = any(cue in text for cue in _POI_CUES)

        hits = [
            name
            for name, flag in (
                ("hotels", hit_hotels),
                ("restaurants", hit_restaurants),
                ("pois", hit_pois),
            )
            if flag
        ]
        scope = hits[0] if len(hits) == 1 else "all"

        hotel_kw: str | None = None
        if hit_hotels:
            m = _HOTEL_KW_RE.search(text)
            if m:
                hotel_kw = m.group(1)
            else:
                for brand in ("全季", "亚朵", "君悦", "如家", "汉庭", "万豪", "希尔顿"):
                    if brand in text:
                        hotel_kw = brand
                        break

        poi_kws = [m.group(1) for m in _ADD_POI_RE.finditer(text)]
        return response_model.model_validate(
            {
                "revise_scope": scope,
                "hotel_keyword": hotel_kw,
                "poi_keywords": poi_kws,
                "dietary_notes": self._extract_dietary(text),
                "reason": f"识别到修订域: {scope}",
            }
        )

    @staticmethod
    def _parse_mock_candidate_pois(text: str, response_model: type[T]) -> T:
        return response_model.model_validate({"candidates": _extract_mock_poi_candidates(text)})

    @staticmethod
    def _parse_mock_candidate_restaurants(text: str, response_model: type[T]) -> T:
        return response_model.model_validate(
            {"candidates": _extract_mock_restaurant_candidates(text)}
        )

    @staticmethod
    def _parse_mock_candidate_hotels(text: str, response_model: type[T]) -> T:
        city = _detect_city(text, default="杭州")
        raw_list = MOCK_POIS.get(city, MOCK_POIS["杭州"])
        hotels = [p for p in raw_list if "住宿" in str(p.get("type") or "")]
        hotels.sort(
            key=lambda h: (
                0 if detect_chain_hotel_brand(str(h.get("name") or "")) else 1,
                -float(h.get("rating") or 0.0),
            )
        )
        cands: list[dict[str, Any]] = []
        for item in hotels[:6]:
            name = str(item.get("name") or "")
            brand = detect_chain_hotel_brand(name, str(item.get("type") or "")) or ""
            rating_raw = item.get("rating")
            cost_raw = float(item.get("cost") or 0.0)
            cands.append(
                {
                    "name": name,
                    "brand": brand,
                    "ctrip_rating": float(rating_raw) if rating_raw is not None else 4.7,
                    "ctrip_price_cny": cost_raw if cost_raw > 0 else None,
                    "ctrip_recommended": True,
                    "is_chain": bool(brand),
                    "reason": f"携程高口碑{brand + '品牌' if brand else ''}连锁推荐",
                }
            )
        return response_model.model_validate({"candidates": cands})

    @staticmethod
    def _parse_mock_poi_rewrites(text: str, response_model: type[T]) -> T:
        rewrites: list[dict[str, str]] = []
        for match in _REWRITE_ITEM_RE.finditer(text):
            orig = match.group(1).strip()
            nearby_raw = match.group(4).strip()
            if not orig or any(cue in orig for cue in _FICTIONAL_POI_CUES):
                rewrites.append(
                    {
                        "original_name": orig,
                        "rewritten_name": "",
                        "use_search_query": "",
                        "reason": "疑似虚构或非真实地点，放弃重试",
                    }
                )
                continue
            alias = _MOCK_POI_REWRITE_ALIASES.get(orig.lower()) or _MOCK_POI_REWRITE_ALIASES.get(
                orig
            )
            if not alias and nearby_raw and nearby_raw != "暂无":
                first_hit = nearby_raw.split(",")[0].strip()
                if first_hit and "停车场" not in first_hit:
                    alias = first_hit
            rewrites.append(
                {
                    "original_name": orig,
                    "rewritten_name": alias or "",
                    "use_search_query": f"{orig} 官方名称 位置" if not alias else "",
                    "reason": "替换为高德官方正式名称" if alias else "未识别对应实体",
                }
            )
        return response_model.model_validate({"rewrites": rewrites})

    @staticmethod
    def _parse_mock_conflict_options(text: str, response_model: type[T]) -> T:
        start_m = re.search(r"StartDate:\s*(\d{4}-\d{2}-\d{2})", text)
        days_m = re.search(r"Days:\s*(\d+)", text)
        budget_m = re.search(r"BudgetCNY:\s*(\d+(?:\.\d+)?)", text)
        poi_matches = re.findall(r"-\s*([^:\s]+):([^\(\n]+)\(([^)]+)\)", text)

        cur_start = start_m.group(1) if start_m else None
        cur_days = int(days_m.group(1)) if days_m else 2
        cur_budget = float(budget_m.group(1)) if budget_m else None

        options: list[ConflictResolutionOption] = []
        reasons: list[str] = []

        if "CLOSED_ON_WEEKDAY" in text:
            reasons.append("部分核心场馆当天闭馆")
            if cur_start:
                next_day = (dt.date.fromisoformat(cur_start) + dt.timedelta(days=1)).isoformat()
                options.append(
                    ConflictResolutionOption(
                        option_id="opt_shift_date",
                        title=f"顺延出发日至 {next_day}",
                        description="将行程整体顺延 1 天避开闭馆日，保留全部已选景点。",
                        impact_summary=f"出发日调整为 {next_day}",
                        recommended=True,
                        patch=ConflictOptionAction(
                            kind="shift_start_date", new_start_date=next_day
                        ),
                    )
                )
            closed_poi = next((pid for pid, _, cat in poi_matches if cat == "museum"), None)
            if not closed_poi and poi_matches:
                closed_poi = poi_matches[0][0]
            if closed_poi and len(poi_matches) >= 1:
                options.append(
                    ConflictResolutionOption(
                        option_id="opt_replace_closed",
                        title="替换为同城全天开放景观",
                        description="把闭馆场馆替换为当地热门开放景点或街区，保持出行日期不变。",
                        impact_summary="替换闭馆站点并保留原日期",
                        recommended=not bool(cur_start),
                        patch=ConflictOptionAction(
                            kind="replace_poi",
                            replace_from_poi_id=closed_poi,
                            replace_to_poi_name="城市特色文化街区",
                        ),
                    )
                )

        if "OVERLOADED_DAY" in text or "MISSING_POIS" in text or "TIME_WINDOW_CONFLICT" in text:
            reasons.append("当前天数无法顺畅容纳全部必去地点")
            if cur_days < 14:
                options.append(
                    ConflictResolutionOption(
                        option_id="opt_extend_days",
                        title=f"增加 1 天行程（共 {cur_days + 1} 天）",
                        description="扩展 1 天行程充裕游玩全部已选地点，减少赶路折返。",
                        impact_summary=f"天数从 {cur_days} 天调整为 {cur_days + 1} 天",
                        recommended=not options,
                        patch=ConflictOptionAction(kind="extend_days", new_days=cur_days + 1),
                    )
                )
            if len(poi_matches) >= 2:
                drop_id = poi_matches[-1][0]
                drop_name = poi_matches[-1][1].strip()
                options.append(
                    ConflictResolutionOption(
                        option_id="opt_drop_tail",
                        title=f"精简保留核心站点（移除 {drop_name}）",
                        description="移除末尾非最优先的站点，保障当前天数从容不超时。",
                        impact_summary=f"减少 1 站（{drop_name}）",
                        recommended=False,
                        patch=ConflictOptionAction(kind="drop_pois", remove_poi_ids=[drop_id]),
                    )
                )

        if "OVER_BUDGET" in text:
            reasons.append("按当前选定酒店与门票估算超出预设预算")
            target_b = round(((cur_budget or 1000.0) * 1.4) / 100.0) * 100.0
            options.append(
                ConflictResolutionOption(
                    option_id="opt_relax_budget",
                    title=f"适度上调预算上限至 ¥{int(target_b)}",
                    description="保留理想住宿与心仪体验项目，按宽松预算重算验证。",
                    impact_summary=f"预算上限调整为 ¥{int(target_b)}",
                    recommended=not options,
                    patch=ConflictOptionAction(kind="relax_budget", new_budget_cny=target_b),
                )
            )

        reason_text = "、".join(reasons) or "时空与闭馆约束冲突"
        summary = (
            f"检测到行程存在难以自动化解的硬约束冲突（{reason_text}），"
            "请选择一项调整方案以重新生成可行行程。"
        )
        return response_model.model_validate(
            {
                "conflict_summary": summary,
                "options": options[:3],
            }
        )

    @staticmethod
    def _parse_mock_patch(text: str) -> EditPatch:
        day_nums = [int(x) for x in _DAY_IDX_RE.findall(text)]
        if not day_nums and "第二天" in text:
            day_nums = [2]
        elif not day_nums and "第一天" in text:
            day_nums = [1]
        indoor_days = list(day_nums) if ("室内" in text or "下雨" in text) else []
        meal_override = "火锅" if "火锅" in text else ("本地特色" if "特色" in text else None)
        pace_override: Literal["relaxed", "balanced", "intensive"] | None = (
            "relaxed" if ("累" in text or "轻松" in text) else None
        )

        replace_hotel: str | None = None
        if any(cue in text for cue in _HOTEL_CUES) or "改住" in text:
            hm = _HOTEL_RE.search(text)
            if hm:
                replace_hotel = hm.group(1).rstrip("了吧啊呀")

        add_pois: list[str] = []
        for am in _ADD_POI_RE.finditer(text):
            token = am.group(1).strip()
            if token and not any(cue in token for cue in ("火锅", "酒店", "餐饮")):
                add_pois.append(token)

        remove_poi_ids: list[str] = []
        for rm in _REMOVE_POI_RE.finditer(text):
            token = rm.group(1).strip()
            if token:
                remove_poi_ids.append(token)

        is_pure_hotel_swap = bool(
            replace_hotel
            and not day_nums
            and not add_pois
            and not remove_poi_ids
            and not indoor_days
            and not meal_override
            and pace_override is None
        )
        resolved_target_days = [] if is_pure_hotel_swap else (day_nums or [1])

        return EditPatch(
            target_days=resolved_target_days,
            add_pois=add_pois,
            remove_poi_ids=remove_poi_ids,
            replace_hotel=replace_hotel,
            indoor_only_days=indoor_days,
            meal_preference_override=meal_override,
            pace_override=pace_override,
        )


def create_llm_client(
    settings: Settings | None = None,
    on_usage: UsageCallback | None = None,
) -> LLMClientProtocol:
    """按有效 LLM 模式创建真实或确定性离线客户端。"""
    resolved = settings or get_settings()
    if resolved.effective_llm_mode == "live":
        return LLMClient(settings=resolved, on_usage=on_usage)
    return MockLLMClient(settings=resolved, on_usage=on_usage)


def create_fast_llm_client(
    settings: Settings | None = None,
    on_usage: UsageCallback | None = None,
) -> LLMClientProtocol | None:
    """按需构造结构化抽取专用快模型客户端；未配置 LLM_FAST_MODEL 时返回 None 复用主模型。"""
    resolved = settings or get_settings()
    fast_model = resolved.llm_fast_model.strip()
    if not fast_model:
        return None
    update_fields: dict[str, str] = {"llm_model": fast_model}
    if resolved.llm_fast_base_url.strip():
        update_fields["llm_base_url"] = resolved.llm_fast_base_url.strip()
    if resolved.llm_fast_api_key.strip():
        update_fields["llm_api_key"] = resolved.llm_fast_api_key.strip()
    fast_settings = resolved.model_copy(update=update_fields)
    if fast_settings.effective_llm_mode == "live":
        return LLMClient(settings=fast_settings, on_usage=on_usage)
    return MockLLMClient(settings=fast_settings, on_usage=on_usage)
