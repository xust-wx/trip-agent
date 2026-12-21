from __future__ import annotations

import asyncio
import difflib
import logging
import re
from collections.abc import Sequence
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx
from pydantic import BaseModel, Field

from trip_agent.core.cache import SQLiteCache
from trip_agent.core.config import Settings, get_settings
from trip_agent.mcp_client.amap_mcp import AMapAPIError, AMapMCPProvider
from trip_agent.mcp_client.base import MapProvider
from trip_agent.mcp_client.mock_provider import MockMapProvider, _estimate_leg
from trip_agent.schemas import (
    GeoPoint,
    GroundedPOI,
    POICandidate,
    POICategory,
    PriceConfidence,
    PriceSource,
    TimeWindow,
    TransitLeg,
    TransportMode,
    WeatherDay,
)

logger = logging.getLogger(__name__)

_TIME_RANGE_RE = re.compile(r"(\d{1,2}:\d{2})\s*[-~至]\s*(\d{1,2}:\d{2})")
_PARENS_RE = re.compile(r"[（(]([^）)]+)[）)]")
_GENERIC_SUFFIX_RE = re.compile(
    r"(风景名胜区|风景区|遗址公园|国家湿地公园|博物院|博物馆|公园|景区|旅游区)$"
)
_POI_SIMILARITY_THRESHOLD = 0.60

_FOREIGN_KEYWORDS: tuple[str, ...] = (
    "东京",
    "大阪",
    "京都",
    "北海道",
    "冲绳",
    "日本",
    "首尔",
    "釜山",
    "济州",
    "韩国",
    "曼谷",
    "普吉",
    "清迈",
    "芭提雅",
    "泰国",
    "新加坡",
    "吉隆坡",
    "巴厘岛",
    "越南",
    "芽庄",
    "马尔代夫",
    "巴黎",
    "伦敦",
    "罗马",
    "米兰",
    "巴塞罗那",
    "瑞士",
    "冰岛",
    "欧洲",
    "纽约",
    "洛杉矶",
    "旧金山",
    "美国",
    "加拿大",
    "悉尼",
    "墨尔本",
    "新西兰",
    "迪拜",
    "埃及",
)


def parse_open_window(raw_time: str | None, category: POICategory = "scenic") -> TimeWindow:
    """从高德详情字符串中解析开放时间窗；无法解析时给出按品类的合理默认值。"""
    if raw_time:
        if "24小时" in raw_time or "全天" in raw_time:
            return TimeWindow(open_minute=0, close_minute=1439)
        match = _TIME_RANGE_RE.search(raw_time)
        if match:
            try:
                return TimeWindow.from_hhmm(match.group(1), match.group(2))
            except ValueError:
                pass
    defaults: dict[POICategory, tuple[str, str]] = {
        "museum": ("09:00", "17:00"),
        "food": ("10:30", "21:30"),
        "shopping": ("10:00", "22:00"),
        "nightlife": ("18:00", "23:30"),
        "scenic": ("08:30", "18:00"),
        "nature": ("07:30", "18:00"),
        "hotel": ("00:00", "23:59"),
        "other": ("09:00", "21:00"),
    }
    open_s, close_s = defaults.get(category, ("09:00", "18:00"))
    return TimeWindow.from_hhmm(open_s, close_s)


_INDOOR_POI_KEYWORDS: tuple[str, ...] = (
    "博物馆",
    "博物院",
    "美术馆",
    "纪念馆",
    "科技馆",
    "展览馆",
    "展馆",
    "艺术馆",
    "艺术中心",
    "海洋馆",
    "水族馆",
    "极地馆",
    "蜡像馆",
    "书店",
    "购物中心",
    "商场",
    "银泰",
    "万象城",
    "大悦城",
    "大剧院",
    "剧场",
    "演艺",
    "茶馆",
    "室内",
)


def infer_category(type_str: str, fallback: POICategory = "scenic") -> POICategory:
    t = type_str or ""
    if any(
        kw in t
        for kw in (
            "商务住宅",
            "住宅",
            "小区",
            "楼宇",
            "写字楼",
            "公司",
            "企业",
            "政府",
            "交通设施",
            "停车场",
            "地名地址",
            "售票处",
            "游客中心",
            "出入口",
            "公交",
            "地铁",
        )
    ):
        return "other"
    if "住宿" in t or "酒店" in t or "宾馆" in t:
        return "hotel"
    if "餐饮" in t or "餐厅" in t or "小吃" in t or "火锅" in t:
        return "food"
    if (
        "博物馆" in t
        or "博物院" in t
        or "美术馆" in t
        or "纪念馆" in t
        or "展览馆" in t
        or "艺术馆" in t
        or "科技馆" in t
    ):
        return "museum"
    if "购物" in t or "商业" in t or "商圈" in t:
        return "shopping"
    if "公园" in t or "湿地" in t or "湖" in t or "山" in t or "植物园" in t or "海滩" in t:
        return "nature"
    if "酒吧" in t or "夜市" in t:
        return "nightlife"

    # 兼容高德 MCP 列表搜索仅返回数字 typecode（如 "110201|140100"）的情况
    for code in re.split(r"[|;,]", t):
        clean_code = code.strip()
        if not clean_code or not clean_code.isdigit():
            continue
        if clean_code.startswith(
            ("12", "15", "17", "19", "07", "01", "02", "03", "09", "13", "16")
        ):
            return "other"
        if clean_code.startswith("10"):
            return "hotel"
        if clean_code.startswith("05"):
            return "food"
        if clean_code.startswith("1401"):
            return "museum"
        if clean_code.startswith("06"):
            return "shopping"

    return fallback


_NON_HOTEL_TYPE_CUES: tuple[str, ...] = (
    "住宅",
    "小区",
    "商务住宅",
    "写字楼",
    "商住",
    "停车场",
    "地名地址",
    "公交",
    "地铁",
)
_HOTEL_NOISE_NAME_CUES: tuple[str, ...] = (
    "小区",
    "社区",
    "家园",
    "家属院",
    "宿舍",
    "物业",
    "售楼",
    "写字楼",
    "停车场",
    "售票处",
    "游客中心",
    "出入口",
)
_TRANSIT_STATION_NAME_CUES: tuple[str, ...] = (
    "公交站",
    "地铁站",
)
_HOTEL_SUBBUILDING_RE = re.compile(
    r"(?:\d+号楼|[-－—][A-Za-z0-9东西南北]+座|[-－—].*(?:楼|阁|厅|院|馆|停车场|入口|出口))$"
)
_FORMAL_HOTEL_WORDS: tuple[str, ...] = (
    "酒店",
    "宾馆",
    "饭店",
    "民宿",
    "客栈",
    "旅馆",
    "青旅",
    "招待所",
    "度假村",
    "山庄",
    "驿站",
    "会馆",
    "行馆",
    "酒店式公寓",
)
CHAIN_HOTEL_BRANDS: tuple[str, ...] = (
    "维也纳国际",
    "维也纳3好",
    "希尔顿欢朋",
    "希尔顿花园",
    "希尔顿逸林",
    "桔子水晶",
    "如家精选",
    "如家商旅",
    "智选假日",
    "皇冠假日",
    "开元名都",
    "开元名庭",
    "锦江之星",
    "锦江都城",
    "格林豪泰",
    "格林东方",
    "城市便捷",
    "亚朵轻居",
    "亚朵S",
    "华尔道夫",
    "香格里拉",
    "JW万豪",
    "假日酒店",
    "桔子酒店",
    "你好酒店",
    "全季",
    "亚朵",
    "汉庭",
    "海友",
    "漫心",
    "星程",
    "禧玥",
    "花间堂",
    "施柏阁",
    "萨和",
    "如家",
    "和颐",
    "扉缦",
    "逸扉",
    "维也纳",
    "丽枫",
    "麗枫",
    "希岸",
    "喆啡",
    "康铂",
    "白玉兰",
    "7天",
    "七天",
    "潮漫",
    "速8",
    "布丁",
    "宜必思",
    "美居",
    "诺富特",
    "索菲特",
    "铂尔曼",
    "美爵",
    "万豪",
    "万怡",
    "万枫",
    "喜来登",
    "威斯汀",
    "瑞吉",
    "艾美",
    "W酒店",
    "希尔顿",
    "康莱德",
    "洲际",
    "英迪格",
    "华邑",
    "金普顿",
    "凯悦",
    "君悦",
    "柏悦",
    "温德姆",
    "华美达",
    "戴斯",
    "豪生",
    "开元",
    "曼居",
    "柏曼",
    "宜尚",
    "尚客优",
    "骏怡",
    "兰欧",
)


def detect_chain_hotel_brand(name: str, type_str: str = "") -> str | None:
    """识别酒店所属知名连锁品牌，未命中返回 None。"""
    text = f"{name or ''} {type_str or ''}".strip().lower()
    if not text:
        return None
    for brand in CHAIN_HOTEL_BRANDS:
        if brand.lower() in text:
            return brand
    return None


def is_chain_hotel_poi(
    name: str,
    type_str: str = "",
    raw_metadata: dict[str, Any] | None = None,
) -> bool:
    """判定 POI 是否属于连锁酒店品牌（优先品牌名表，其次类型含连锁酒店标志）。"""
    meta = raw_metadata or {}
    if meta.get("is_chain_hotel") is True:
        return True
    if detect_chain_hotel_brand(name, type_str) is not None:
        return True
    combined_type = f"{type_str or ''} {meta.get('type') or ''}".strip()
    return "连锁" in combined_type and not any(
        k in f"{name or ''} {combined_type}" for k in ("民宿", "客栈", "青旅", "招待所")
    )


_RESIDENTIAL_AMB_WORDS: tuple[str, ...] = (
    "美寓",
    "公寓",
    "花园",
    "公馆",
    "新村",
    "大厦",
    "苑",
    "居",
)


def is_valid_hotel_poi(
    name: str,
    type_str: str,
    category: POICategory,
    raw_metadata: dict[str, Any] | None = None,
) -> bool:
    """校验 POI 是否为真实可预订住宿酒店，拦截小区、住宅公寓及内部楼栋子 POI。"""
    if category != "hotel":
        return False

    clean_name = (name or "").strip()
    if not clean_name:
        return False

    meta_type = str((raw_metadata or {}).get("type") or "")
    combined_type = " ".join(part for part in (type_str or "", meta_type) if part).strip()

    if any(cue in combined_type for cue in _NON_HOTEL_TYPE_CUES):
        return False

    digit_codes = [c.strip() for c in re.split(r"[|;,]", combined_type) if c.strip().isdigit()]
    if digit_codes and not any(c.startswith("10") for c in digit_codes):
        return False

    if any(cue in clean_name for cue in _HOTEL_NOISE_NAME_CUES):
        return False

    main_name = _PARENS_RE.sub("", clean_name).strip()
    has_formal_word = any(word in clean_name for word in _FORMAL_HOTEL_WORDS)
    if any(cue in main_name for cue in _TRANSIT_STATION_NAME_CUES) and not has_formal_word:
        return False

    if _HOTEL_SUBBUILDING_RE.search(clean_name):
        return False

    if not has_formal_word:
        if any(word in clean_name for word in _RESIDENTIAL_AMB_WORDS):
            return False
        if (
            not combined_type
            or "住宿服务相关" in combined_type
            or not any(k in combined_type for k in ("宾馆酒店", "旅馆", "1001"))
        ):
            return False

    return True


_SCENIC_FACILITY_NAME_CUES: tuple[str, ...] = (
    "停车场",
    "停车库",
    "停车楼",
    "停车位",
    "出入口",
    "进站口",
    "出站口",
    "检票处",
    "检票口",
    "售票处",
    "售票点",
    "售票厅",
    "游客中心",
    "游客服务中心",
    "卫生间",
    "洗手间",
    "公厕",
    "厕所",
    "快递",
    "驿站",
    "服务站",
    "加油站",
    "充电站",
    "公交站",
    "地铁站",
    "自动取款机",
    "ATM",
    "物业",
    "售楼处",
    "住宅小区",
)
_SCENIC_FACILITY_TYPE_CUES: tuple[str, ...] = (
    "停车场",
    "公交站",
    "地铁站",
    "交通设施",
    "售票处",
    "游客中心",
    "公共厕所",
    "商务住宅",
    "住宅区",
    "住宅小区",
)
_SCENIC_NON_ATTRACTION_TYPE_CUES: tuple[str, ...] = (
    "洗浴",
    "足浴",
    "足疗",
    "推拿",
    "按摩",
    "桑拿",
    "会所",
    "美容",
    "美发",
    "美甲",
    "棋牌",
    "KTV",
    "ktv",
    "网吧",
    "网咖",
    "台球",
    "生活服务",
    "餐饮服务",
    "住宿服务",
    "金融保险",
    "医疗保健",
    "诊所",
    "医院",
    "药店",
    "汽车服务",
    "修理",
    "公司企业",
    "建材",
    "五金",
    "便利店",
    "超市",
    "专卖店",
)
_SCENIC_FACILITY_TYPECODES: tuple[str, ...] = (
    "01",
    "02",
    "03",
    "07",
    "0803",
    "0804",
    "09",
    "12",
    "1505",
    "1507",
    "1509",
    "16",
    "17",
    "2003",
)
_SCENIC_POSITIVE_NAME_CUES: tuple[str, ...] = (
    "景区",
    "公园",
    "博物馆",
    "博物院",
    "美术馆",
    "纪念馆",
    "寺",
    "观",
    "塔",
    "山",
    "湖",
    "园",
    "院",
    "广场",
    "古镇",
    "遗址",
    "故居",
    "乐园",
    "动物园",
    "海洋馆",
    "科技馆",
    "展览馆",
    "剧场",
    "书院",
    "街区",
    "风景",
    "名胜",
    "湿地",
)
_COMMERCIAL_BRANCH_RE = re.compile(
    r"[（(][^）)]*(?:路店|街店|大道店|广场店|分店|营业厅|总店)[）)]$"
)
_COMMERCIAL_SUFFIX_RE = re.compile(r"(?:洗浴|足浴|足道|会所|美容|KTV|大药房|棋牌)$", re.IGNORECASE)


def is_valid_scenic_poi(
    name: str,
    type_str: str,
    category: POICategory,
    raw_metadata: dict[str, Any] | None = None,
) -> bool:
    """校验 POI 是否为真实可游览景点，拦截附属设施、生活服务、商铺分店与足浴娱乐等。"""
    if category in ("hotel", "food"):
        return False

    clean_name = (name or "").strip()
    if not clean_name:
        return False

    if any(cue in clean_name for cue in _SCENIC_FACILITY_NAME_CUES):
        return False

    meta_type = str((raw_metadata or {}).get("type") or "")
    combined_type = " ".join(part for part in (type_str or "", meta_type) if part).strip()
    if any(cue in combined_type for cue in _SCENIC_FACILITY_TYPE_CUES):
        return False
    if any(cue in combined_type for cue in _SCENIC_NON_ATTRACTION_TYPE_CUES):
        return False

    if not any(cue in clean_name for cue in _SCENIC_POSITIVE_NAME_CUES) and (
        _COMMERCIAL_BRANCH_RE.search(clean_name) or _COMMERCIAL_SUFFIX_RE.search(clean_name)
    ):
        return False

    digit_codes = [c.strip() for c in re.split(r"[|;,]", combined_type) if c.strip().isdigit()]
    return not (digit_codes and all(c.startswith(_SCENIC_FACILITY_TYPECODES) for c in digit_codes))


def _infer_indoor(
    name: str,
    type_str: str,
    category: POICategory,
    raw_indoor: Any,
) -> bool:
    """判定 POI 是否属于室内场景，兼顾显式标注、大类默认与常见室内场馆关键词。"""
    if raw_indoor is not None:
        return bool(raw_indoor)
    if category in ("museum", "food", "shopping", "hotel"):
        return True
    combined = f"{name} {type_str}"
    return any(kw in combined for kw in _INDOOR_POI_KEYWORDS)


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _is_category_compatible(candidate_cat: POICategory, target_cat: POICategory) -> bool:
    """校验候选与目标类别是否兼容：酒店/餐厅分别严格隔离，其余游览类可互通。"""
    if candidate_cat == "hotel" or target_cat == "hotel":
        return candidate_cat == "hotel" and target_cat == "hotel"
    if candidate_cat == "food" or target_cat == "food":
        return candidate_cat == "food" and target_cat == "food"
    return True


_SCENIC_ALIAS_MAP: dict[str, tuple[str, ...]] = {
    "兵马俑": ("秦始皇帝陵博物院", "秦始皇兵马俑博物馆"),
    "秦始皇兵马俑": ("秦始皇帝陵博物院", "秦始皇帝陵博物院(兵马俑)"),
    "秦始皇帝陵博物院(兵马俑)": ("秦始皇帝陵博物院", "兵马俑"),
    "大熊猫基地": ("成都大熊猫繁育研究基地",),
    "熊猫基地": ("成都大熊猫繁育研究基地",),
    "成都熊猫基地": ("成都大熊猫繁育研究基地",),
    "灵隐寺": ("杭州灵隐寺", "灵隐飞来峰景区", "灵隐寺(飞来峰)"),
    "灵隐寺飞来峰": ("杭州灵隐寺", "灵隐寺"),
    "故宫": ("故宫博物院", "北京故宫博物院"),
    "紫禁城": ("故宫博物院",),
    "西湖": ("西湖风景名胜区", "杭州西湖风景名胜区"),
    "国博": ("中国国家博物馆",),
    "陕历博": ("陕西历史博物馆",),
    "天坛": ("天坛公园",),
    "颐和园": ("颐和园",),
    "武侯祠": ("成都武侯祠博物馆", "武侯祠"),
    "杜甫草堂": ("成都杜甫草堂博物馆", "杜甫草堂"),
    "鼓浪屿": ("鼓浪屿风景名胜区", "鼓浪屿"),
    "外滩": ("外滩", "上海外滩"),
    "豫园": ("豫园",),
    "钟楼": ("西安钟楼", "钟楼"),
    "大雁塔": ("大雁塔", "大慈恩寺"),
}


POPULAR_WARMUP_CITIES: tuple[str, ...] = (
    "北京",
    "上海",
    "杭州",
    "成都",
    "西安",
    "厦门",
    "广州",
    "深圳",
    "南京",
    "苏州",
    "重庆",
    "武汉",
    "长沙",
    "青岛",
    "大理",
    "丽江",
    "三亚",
    "桂林",
    "昆明",
    "哈尔滨",
    "珠海",
    "洛阳",
    "福州",
    "天津",
    "济南",
    "沈阳",
    "合肥",
    "南昌",
    "南宁",
    "贵阳",
)


def _normalize_cache_city(city: str) -> str:
    clean = re.sub(r"\s+", "", str(city or ""))
    for suffix in ("特别行政区", "市"):
        if len(clean) > len(suffix) and clean.endswith(suffix):
            clean = clean[: -len(suffix)]
            break
    return clean.lower()


def _normalize_cache_keywords(keywords: str) -> str:
    s = str(keywords or "").replace("（", "(").replace("）", ")")
    return " ".join(s.split()).lower()


def _normalize_scenic_query_variants(name: str, city: str = "") -> list[str]:
    """为必去景点生成归一化查询变体（原文 -> 别名词典 -> 去括号/去后缀）。"""
    clean = str(name or "").strip()
    if not clean:
        return []

    raw_list: list[str] = [clean]
    compact = re.sub(r"\s+", "", clean)
    no_parens = _PARENS_RE.sub("", clean).strip()
    no_parens_compact = re.sub(r"\s+", "", no_parens)

    for key in (clean, compact, no_parens, no_parens_compact):
        if key in _SCENIC_ALIAS_MAP:
            raw_list.extend(_SCENIC_ALIAS_MAP[key])

    if no_parens and no_parens != clean:
        raw_list.append(no_parens)
    for inner in _PARENS_RE.findall(clean):
        inner_clean = inner.strip()
        if len(inner_clean) >= 2:
            raw_list.append(inner_clean)
            if inner_clean in _SCENIC_ALIAS_MAP:
                raw_list.extend(_SCENIC_ALIAS_MAP[inner_clean])

    stem = _GENERIC_SUFFIX_RE.sub("", no_parens).strip()
    if len(stem) >= 2 and stem not in raw_list:
        raw_list.append(stem)

    city_clean = city.strip().removesuffix("市")
    if city_clean and city_clean in clean and len(no_parens) > len(city_clean) + 1:
        stripped_city = no_parens.removeprefix(city_clean).strip()
        if len(stripped_city) >= 2:
            raw_list.append(stripped_city)

    deduped: list[str] = []
    seen: set[str] = set()
    for item in raw_list:
        norm = item.strip()
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            deduped.append(norm)
    return deduped


def _normalize_poi_token(name: str, city: str = "") -> str:
    s = re.sub(r"\s+", "", name).lower()
    c = city.strip().removesuffix("市").removesuffix("特别行政区").lower()
    if c and s.startswith(c) and len(s) > len(c) + 1:
        s = s[len(c) :]
    return s


def _poi_name_similarity(query: str, target_name: str, city: str = "") -> float:
    """计算候选名与高德真实 POI 名称的相似度（0.0~1.0），自动归一化括号别名。"""
    q_norm = _normalize_poi_token(query, city)
    if not q_norm or not target_name.strip():
        return 0.0

    q_aliases = [_normalize_poi_token(m, city) for m in _PARENS_RE.findall(query)]
    q_main = _normalize_poi_token(_PARENS_RE.sub("", query), city)
    q_stem = _GENERIC_SUFFIX_RE.sub("", q_main)
    query_forms = [
        f for f in dict.fromkeys([q_norm, q_main, q_stem, *q_aliases]) if f and len(f) >= 2
    ] or [q_norm]

    aliases = [_normalize_poi_token(m, city) for m in _PARENS_RE.findall(target_name)]
    main_raw = _PARENS_RE.sub("", target_name)
    main_norm = _normalize_poi_token(main_raw, city)
    stem_norm = _GENERIC_SUFFIX_RE.sub("", main_norm)

    variants = [v for v in (main_norm, *aliases) if v]
    stems = [v for v in (stem_norm, *aliases) if v and len(v) >= 2]

    best = 0.0
    alias_set = set(q_aliases)
    for q_form in query_forms:
        for variant in variants:
            if q_form == variant:
                return 1.0
            if len(q_form) >= 2 and q_form in variant:
                best = max(best, 0.85)
            raw_ratio = difflib.SequenceMatcher(None, q_form, variant).ratio()
            if len(variant) < len(q_form) and variant not in alias_set:
                cov = len(variant) / len(q_form)
                if cov < 0.55:
                    raw_ratio = min(raw_ratio, cov)
            best = max(best, raw_ratio)

        for stem in stems:
            if q_form == stem:
                return 1.0
            raw_ratio = difflib.SequenceMatcher(None, q_form, stem).ratio()
            if stem in q_form:
                cov = len(stem) / len(q_form)
                if cov < 0.55 and stem not in alias_set:
                    raw_ratio = min(raw_ratio, cov)
                    best = max(best, raw_ratio)
                else:
                    best = max(best, cov, raw_ratio)
            elif len(stem) < len(q_form) and stem not in alias_set:
                cov = len(stem) / len(q_form)
                if cov < 0.55:
                    raw_ratio = min(raw_ratio, cov)
                best = max(best, raw_ratio)
            else:
                best = max(best, raw_ratio)
    return best


def _extract_verified_cost(
    merged: dict[str, Any], *, category: POICategory = "scenic"
) -> float | None:
    biz_ext = _as_dict(merged.get("biz_ext"))
    business = _as_dict(merged.get("business"))
    candidates = (
        merged.get("cost"),
        merged.get("lowest_price"),
        biz_ext.get("cost"),
        biz_ext.get("lowest_price"),
        business.get("cost"),
        business.get("lowest_price"),
    )
    for raw_cost in candidates:
        if raw_cost in (None, "", []):
            continue
        try:
            val = float(raw_cost)
        except (TypeError, ValueError):
            continue
        if category == "hotel":
            if val >= 50.0:
                return val
        elif val >= 0:
            return val
    return None


_TIER1_HOT_CITIES: tuple[str, ...] = (
    "北京",
    "上海",
    "深圳",
    "广州",
    "杭州",
    "三亚",
    "香港",
    "澳门",
)
_TIER2_TOURIST_CITIES: tuple[str, ...] = (
    "成都",
    "重庆",
    "西安",
    "南京",
    "苏州",
    "厦门",
    "青岛",
    "武汉",
    "长沙",
    "昆明",
    "丽江",
    "大理",
    "珠海",
    "宁波",
    "无锡",
)
_TOP_LUXURY_HOTEL_CUES: tuple[str, ...] = (
    "国宾馆",
    "钓鱼台",
    "安缦",
    "宝格丽",
    "柏悦",
    "悦榕庄",
    "四季",
    "丽思",
    "瑞吉",
    "华尔道夫",
    "文华东方",
    "半岛",
)
_HIGH_LUXURY_HOTEL_CUES: tuple[str, ...] = (
    "五星",
    "豪华",
    "君悦",
    "香格里拉",
    "万豪",
    "希尔顿",
    "洲际",
    "凯宾斯基",
    "威斯汀",
    "凯悦",
    "喜来登",
    "温德姆",
    "索菲特",
    "皇冠假日",
    "西子宾馆",
    "度假村",
    "艾迪逊",
)
_MIDSCALE_HOTEL_CUES: tuple[str, ...] = (
    "四星",
    "高档",
    "亚朵",
    "全季",
    "桔子水晶",
    "美居",
    "假日",
    "开元",
    "维也纳国际",
    "漫心",
    "逸扉",
    "智选假日",
    "万枫",
    "希尔顿欢朋",
    "麗枫",
    "丽枫",
    "希岸",
)
_ECONOMY_HOTEL_CUES: tuple[str, ...] = (
    "三星",
    "经济型连锁",
    "经济",
    "快捷",
    "如家",
    "汉庭",
    "7天",
    "七天",
    "锦江之星",
    "格林豪泰",
    "宜必思",
    "布丁",
    "速8",
    "轻住",
    "都市118",
    "海友",
    "民宿",
    "客栈",
)
_HOSTEL_HOTEL_CUES: tuple[str, ...] = (
    "青旅",
    "青年旅舍",
    "招待所",
    "旅馆",
)


def _city_hotel_price_factor(city: str) -> float:
    clean = (city or "").strip().removesuffix("市").removesuffix("特别行政区")
    if not clean:
        return 1.0
    if any(c in clean for c in _TIER1_HOT_CITIES):
        return 1.15
    if any(c in clean for c in _TIER2_TOURIST_CITIES):
        return 1.0
    return 0.78


def _estimate_hotel_fallback_cost(
    name: str, type_str: str, star: str, rating: float | None, city: str = ""
) -> float:
    """当高德未返回酒店最低价时，按城市层级、档位与评分给出保守参考每晚估价。"""
    text = f"{name} {type_str} {star}".lower()
    if any(cue in text for cue in _TOP_LUXURY_HOTEL_CUES):
        base = 1200.0
    elif any(cue in text for cue in _HIGH_LUXURY_HOTEL_CUES):
        base = 720.0
    elif any(cue in text for cue in _MIDSCALE_HOTEL_CUES):
        base = 360.0
    elif any(cue in text for cue in _ECONOMY_HOTEL_CUES):
        base = 190.0
    elif any(cue in text for cue in _HOSTEL_HOTEL_CUES):
        base = 120.0
    elif rating is not None and rating >= 4.8:
        base = 380.0
    elif rating is not None and rating >= 4.5:
        base = 300.0
    else:
        base = 220.0

    scaled = base * _city_hotel_price_factor(city)
    return float(max(80, int(round(scaled / 10.0) * 10)))


def _sanitize_http_url(raw_url: Any) -> str:
    text = str(raw_url or "").strip()
    if text.startswith(("https://", "http://")):
        return text
    return ""


# 携程酒店列表页标准城市 ID 映射（未命中时回退 cityName 参数，确保携程列表页可直接检索不报错）
_CTRIP_CITY_IDS: dict[str, int] = {
    "北京": 1,
    "上海": 2,
    "天津": 3,
    "重庆": 4,
    "哈尔滨": 5,
    "大连": 6,
    "青岛": 7,
    "西安": 10,
    "敦煌": 11,
    "南京": 12,
    "无锡": 13,
    "苏州": 14,
    "扬州": 15,
    "镇江": 16,
    "杭州": 17,
    "舟山": 19,
    "绍兴": 22,
    "黄山": 23,
    "厦门": 25,
    "张家界": 27,
    "成都": 28,
    "深圳": 30,
    "珠海": 31,
    "广州": 32,
    "桂林": 33,
    "昆明": 34,
    "西双版纳": 35,
    "大理": 36,
    "丽江": 37,
    "贵阳": 38,
    "乌鲁木齐": 39,
    "拉萨": 41,
    "海口": 42,
    "三亚": 43,
    "香港": 58,
    "澳门": 59,
    "银川": 99,
    "兰州": 100,
    "呼和浩特": 103,
    "太原": 105,
    "西宁": 124,
    "大同": 136,
    "济南": 144,
    "长春": 158,
    "吉林": 159,
    "威海": 179,
    "北海": 189,
    "长沙": 206,
    "常州": 213,
    "潮州": 215,
    "东莞": 223,
    "佛山": 251,
    "福州": 258,
    "合肥": 278,
    "惠州": 299,
    "金华": 308,
    "洛阳": 350,
    "开封": 351,
    "宁波": 375,
    "南昌": 376,
    "南宁": 380,
    "泉州": 406,
    "汕头": 447,
    "沈阳": 451,
    "武汉": 477,
    "温州": 491,
    "延吉": 523,
    "烟台": 533,
    "义乌": 536,
    "郑州": 559,
    "嘉兴": 571,
    "台州": 578,
    "台北": 617,
    "香格里拉": 648,
    "阳朔": 702,
}


_AUTONOMOUS_PREFECTURE_ALIASES: dict[str, str] = {
    "大理白族自治州": "大理",
    "西双版纳傣族自治州": "西双版纳",
    "迪庆藏族自治州": "香格里拉",
    "延边朝鲜族自治州": "延吉",
    "湘西土家族苗族自治州": "凤凰",
    "阿坝藏族羌族自治州": "九寨沟",
}


def _normalize_ctrip_city_key(city: str) -> str:
    clean = str(city or "").strip()
    if clean in _AUTONOMOUS_PREFECTURE_ALIASES:
        return _AUTONOMOUS_PREFECTURE_ALIASES[clean]
    for suffix in ("特别行政区", "自治州", "地区", "市"):
        if len(clean) > len(suffix) and clean.endswith(suffix):
            clean = clean[: -len(suffix)]
            break
    return _AUTONOMOUS_PREFECTURE_ALIASES.get(clean, clean)


def build_ctrip_hotel_url(
    *,
    city: str,
    name: str,
    checkin: str | None = None,
    checkout: str | None = None,
) -> str:
    """构建携程酒店实时查价列表 URL（使用新版 cityId/searchWord/directSearch/old 参数）。"""
    clean_name = str(name or "").strip()
    if not clean_name:
        return ""
    clean_city = _normalize_ctrip_city_key(city)
    params: list[tuple[str, str]] = [("countryId", "1")]
    city_id = _CTRIP_CITY_IDS.get(clean_city)
    if city_id is not None:
        city_id_str = str(city_id)
        params.extend(
            [
                ("cityId", city_id_str),
                ("optionId", city_id_str),
                ("cityName", clean_city),
                ("destName", clean_city),
            ]
        )
        search_word = clean_name
    else:
        if clean_city:
            params.extend([("cityName", clean_city), ("destName", clean_city)])
            search_word = (
                f"{clean_city} {clean_name}" if clean_city not in clean_name else clean_name
            )
        else:
            search_word = clean_name
    params.extend([("searchWord", search_word), ("searchType", "CT")])
    if checkin and re.fullmatch(r"\d{4}-\d{2}-\d{2}", checkin.strip()):
        params.append(("checkin", checkin.strip()))
    if checkout and re.fullmatch(r"\d{4}-\d{2}-\d{2}", checkout.strip()):
        params.append(("checkout", checkout.strip()))
    params.extend(
        [
            ("crn", "1"),
            ("curr", "CNY"),
            ("locale", "zh-CN"),
            ("directSearch", "1"),
            ("old", "1"),
        ]
    )
    return f"https://hotels.ctrip.com/hotels/list?{urlencode(params)}"


def build_poi_links(
    *,
    poi_id: str,
    name: str,
    city: str,
    source: str,
    category: POICategory,
) -> tuple[str, str]:
    """生成高德详情/搜索直达链接，以及酒店专属的携程实时查价搜索链接。"""
    clean_id = poi_id.strip()
    clean_name = name.strip()
    clean_city = city.strip().removesuffix("市")
    query_text = f"{clean_city} {clean_name}".strip()

    if source == "amap_mcp" and clean_id and not clean_id.startswith("mock_"):
        detail_url = f"https://ditu.amap.com/place/{quote(clean_id, safe='')}"
    elif clean_name:
        detail_url = f"https://ditu.amap.com/search?query={quote(query_text)}"
    else:
        detail_url = ""

    booking_url = (
        build_ctrip_hotel_url(city=city, name=clean_name)
        if category == "hotel" and clean_name
        else ""
    )
    return detail_url, booking_url


class TravelMatrixResult(BaseModel):
    """N×N 通行矩阵封装，显式标明真实测距/估算/球面降级来源。"""

    distance_m: list[list[int]]
    duration_min: list[list[int]]
    source: Literal["amap_mcp", "mock", "haversine_fallback"]
    is_estimated: bool = False
    estimation_note: str = ""


GroundFailureReason = Literal[
    "ok",
    "no_hits",
    "category_mismatch",
    "invalid_scenic",
    "invalid_hotel",
    "low_similarity",
    "error",
]


class GroundingAttempt(BaseModel):
    """单次 POI 实体对齐诊断结果（供 Worker 失败自改写重试使用）。"""

    candidate: POICandidate
    grounded: GroundedPOI | None = None
    failure_reason: GroundFailureReason = "ok"
    nearby_hits: list[dict[str, str]] = Field(default_factory=list)


class MapService:
    """统一地图服务门面：封装 MCP/Mock 切换、SQLite 持久化缓存、实体对齐与耗时矩阵构建。"""

    def __init__(
        self,
        settings: Settings | None = None,
        provider: MapProvider | None = None,
        cache: SQLiteCache | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        if provider is not None:
            self.provider = provider
        elif self.settings.effective_amap_mode == "mcp":
            self.provider = AMapMCPProvider(
                endpoint_url=self.settings.amap_mcp_endpoint,
                max_concurrency=self.settings.amap_max_concurrency,
            )
        else:
            self.provider = MockMapProvider()

        self.cache = cache or SQLiteCache(
            db_path=self.settings.resolved_cache_db_path,
            default_ttl=self.settings.cache_ttl_seconds,
        )

    @property
    def mode(self) -> str:
        return self.provider.provider_name

    def check_city_support(self, city: str) -> tuple[bool, str]:
        """检查目的地是否在国内支持范围及当前地图源覆盖范围内。"""
        clean = city.strip().removesuffix("市").removesuffix("特别行政区")
        if not clean:
            return False, "请提供有效的国内目的地城市名称。"
        if any(fk in clean for fk in _FOREIGN_KEYWORDS):
            return (
                False,
                f"当前仅专注中国国内真实路网与高德 POI 数据，暂不支持境外目的地「{city}」。",
            )
        supported = self.provider.supported_cities()
        if supported is not None and clean not in supported:
            cities_str = "/".join(supported)
            return (
                False,
                (
                    f"当前处于离线 Mock 演示模式，仅内置 {cities_str} 6 城真值数据；"
                    f"如需规划「{city}」，请在配置中填入 AMAP_API_KEY 解锁全国城市。"
                ),
            )
        return True, ""

    async def list_tools(self) -> list[str]:
        return await self.provider.list_tools()

    async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
        payload = {
            "provider": self.mode,
            "keywords": _normalize_cache_keywords(keywords),
            "city": _normalize_cache_city(city),
        }
        cached = await self.cache.get("poi_search", payload)
        if cached:
            return cached
        res = await self.provider.search_poi(keywords=keywords, city=city)
        if res:
            await self.cache.set("poi_search", payload, res)
        return res

    async def search_around(
        self, location: GeoPoint, keywords: str, radius_m: int = 5000
    ) -> list[dict[str, Any]]:
        payload = {
            "provider": self.mode,
            "location": location.to_amap_str(),
            "keywords": _normalize_cache_keywords(keywords),
            "radius_m": radius_m,
        }
        cached = await self.cache.get("poi_around", payload)
        if cached:
            return cached
        res = await self.provider.search_around(
            location=location, keywords=keywords, radius_m=radius_m
        )
        if res:
            await self.cache.set("poi_around", payload, res)
        return res

    async def geocode_city(self, city: str) -> GeoPoint | None:
        payload = {"provider": self.mode, "city": _normalize_cache_city(city)}
        cached = await self.cache.get("geocode_city", payload)
        if cached is not None:
            return GeoPoint.model_validate(cached)
        try:
            pt = await self.provider.geocode_city(city=city)
        except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError) as exc:
            logger.warning("geocode_city failed (%s): %s", city, exc)
            return None
        if pt is not None:
            await self.cache.set("geocode_city", payload, pt.model_dump())
        return pt

    async def get_poi_detail(self, poi_id: str) -> dict[str, Any] | None:
        payload = {"provider": self.mode, "poi_id": poi_id}
        cached = await self.cache.get("poi_detail", payload)
        if cached is not None:
            return cached
        res = await self.provider.get_poi_detail(poi_id=poi_id)
        if res:
            await self.cache.set("poi_detail", payload, res)
        return res

    async def get_weather(self, city: str) -> list[WeatherDay]:
        payload = {"provider": self.mode, "city": _normalize_cache_city(city)}
        cached = await self.cache.get("weather", payload)
        if cached:
            return [WeatherDay.model_validate(item) for item in cached]
        res = await self.provider.get_weather(city=city)
        if res:
            await self.cache.set("weather", payload, [w.model_dump() for w in res], ttl=10800)
        return res

    async def get_route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        mode: TransportMode,
        city: str = "",
    ) -> TransitLeg:
        payload = {
            "provider": self.mode,
            "origin": origin.to_amap_str(),
            "destination": destination.to_amap_str(),
            "mode": mode,
            "city": _normalize_cache_city(city),
        }
        cached = await self.cache.get("route", payload)
        if cached is not None:
            return TransitLeg.model_validate(cached)
        try:
            leg = await self.provider.get_route(
                origin=origin, destination=destination, mode=mode, city=city
            )
            await self.cache.set("route", payload, leg.model_dump())
            return leg
        except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError) as exc:
            logger.warning("get_route failed, using haversine_fallback: %s", exc)
            dist_m, dur_min = _estimate_leg(origin, destination, mode)
            return TransitLeg(
                from_poi_id=origin.to_amap_str(),
                to_poi_id=destination.to_amap_str(),
                mode=mode,
                distance_m=dist_m,
                duration_min=dur_min,
                polyline=[origin, destination],
                source="haversine_fallback",
            )

    async def _raw_to_grounded(
        self,
        raw_item: dict[str, Any],
        city: str,
        fallback_category: POICategory = "scenic",
        duration_min: int = 90,
        fallback_cost: float = 0.0,
        priority: int = 3,
    ) -> GroundedPOI | None:
        poi_id = str(raw_item.get("poi_id") or "")
        detail = await self.get_poi_detail(poi_id) if poi_id else None
        nested_raw = _as_dict(raw_item.get("raw"))
        merged: dict[str, Any] = {**nested_raw, **raw_item, **_as_dict(detail)}
        biz_ext = {**_as_dict(nested_raw.get("biz_ext")), **_as_dict(merged.get("biz_ext"))}
        business = {**_as_dict(nested_raw.get("business")), **_as_dict(merged.get("business"))}
        merged["biz_ext"] = biz_ext
        merged["business"] = business

        loc_str = str(merged.get("location") or raw_item.get("location") or "")
        if "," not in loc_str:
            return None
        location = GeoPoint.from_amap_str(loc_str)

        type_str = str(merged.get("type") or "")
        category = infer_category(type_str, fallback=fallback_category)
        open_raw = (
            merged.get("open_time")
            or merged.get("opentime2")
            or business.get("opentime_today")
            or biz_ext.get("open_time")
        )
        open_window = parse_open_window(str(open_raw) if open_raw else None, category=category)

        closed_weekdays = merged.get("closed_weekdays")
        if not isinstance(closed_weekdays, list):
            closed_weekdays = [0] if category == "museum" else []

        rating_val = merged.get("rating") or biz_ext.get("rating")
        try:
            rating = float(rating_val) if rating_val not in (None, "", []) else None
        except (TypeError, ValueError):
            rating = None

        verified_cost = _extract_verified_cost(merged, category=category)
        poi_name = str(merged.get("name") or "")
        poi_city = str(merged.get("city") or city)
        if verified_cost is not None:
            cost_cny = verified_cost
            p_source: PriceSource = "amap_verified"
            p_conf: PriceConfidence = "high"
        elif fallback_cost > 0:
            cost_cny = fallback_cost
            p_source = "llm_estimated"
            p_conf = "medium"
        elif category == "hotel":
            cost_cny = _estimate_hotel_fallback_cost(
                poi_name, type_str, str(merged.get("star") or ""), rating, city=poi_city
            )
            p_source = "default_heuristic"
            p_conf = "low"
        else:
            cost_cny = 0.0
            p_source = "default_heuristic"
            p_conf = "low"

        poi_source: Literal["amap_mcp", "mock", "search"] = (
            "amap_mcp" if self.mode == "amap_mcp" else "mock"
        )
        final_poi_id = poi_id or f"{self.mode}_{poi_name or 'poi'}"
        default_detail_url, default_booking_url = build_poi_links(
            poi_id=final_poi_id,
            name=poi_name,
            city=poi_city,
            source=poi_source,
            category=category,
        )
        detail_url = _sanitize_http_url(merged.get("detail_url")) or default_detail_url
        booking_url = (
            _sanitize_http_url(merged.get("booking_url")) or default_booking_url
            if category == "hotel"
            else ""
        )

        if category == "hotel":
            merged.setdefault("rating_source", "amap")
            chain_brand = detect_chain_hotel_brand(poi_name, type_str)
            merged.setdefault("is_chain_hotel", bool(chain_brand) or ("连锁" in type_str))
            if chain_brand:
                merged.setdefault("chain_brand", chain_brand)

        indoor = _infer_indoor(poi_name, type_str, category, merged.get("indoor"))
        return GroundedPOI(
            poi_id=final_poi_id,
            name=poi_name,
            city=poi_city,
            address=str(merged.get("address") or ""),
            location=location,
            category=category,
            rating=rating,
            open_window=open_window,
            closed_weekdays=closed_weekdays,
            suggested_duration_min=duration_min,
            estimated_cost_cny=cost_cny,
            price_source=p_source,
            price_confidence=p_conf,
            priority=priority,
            indoor=indoor,
            source=poi_source,
            detail_url=detail_url,
            booking_url=booking_url,
            raw_metadata=merged,
        )

    async def ground_raw_item(
        self,
        raw_item: dict[str, Any],
        city: str,
        fallback_category: POICategory = "scenic",
        duration_min: int = 90,
        fallback_cost: float = 0.0,
        priority: int = 3,
    ) -> GroundedPOI | None:
        """安全将单条原始地图 POI 字典转换为 GroundedPOI，异常时告警并降级返回 None。"""
        try:
            return await self._raw_to_grounded(
                raw_item=raw_item,
                city=city,
                fallback_category=fallback_category,
                duration_min=duration_min,
                fallback_cost=fallback_cost,
                priority=priority,
            )
        except (
            AMapAPIError,
            httpx.HTTPError,
            TimeoutError,
            RuntimeError,
            OSError,
            ValueError,
        ) as exc:
            logger.warning(
                "ground_raw_item failed (%s/%s): %s",
                city,
                raw_item.get("name") or raw_item.get("poi_id") or "",
                exc,
            )
            return None

    async def ground_candidate_with_diagnostics(
        self, candidate: POICandidate, city: str
    ) -> GroundingAttempt:
        """将单个 LLM 候选 POI 与地图真值库对齐，并保留失败原因与近似命中详情。"""
        try:
            hits = await self.search_poi(keywords=candidate.name, city=city)
        except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError) as exc:
            logger.warning("ground_candidate search error (%s/%s): %s", city, candidate.name, exc)
            return GroundingAttempt(candidate=candidate, grounded=None, failure_reason="error")

        if not hits:
            logger.info(
                "POI grounding miss (filtered hallucination): %s in %s", candidate.name, city
            )
            return GroundingAttempt(candidate=candidate, grounded=None, failure_reason="no_hits")

        nearby_hits: list[dict[str, str]] = [
            {
                "name": str(item.get("name") or ""),
                "type": str(item.get("type") or ""),
                "address": str(item.get("address") or ""),
            }
            for item in hits[:5]
            if str(item.get("name") or "").strip()
        ]

        best_item: dict[str, Any] | None = None
        best_score = -1.0
        saw_cat_mismatch = False
        saw_invalid_hotel = False
        saw_invalid_scenic = False
        saw_low_sim = False

        for item in hits[:5]:
            raw_name = str(item.get("name") or "")
            raw_type = str(item.get("type") or "")
            target_cat = infer_category(raw_type, fallback=candidate.category)
            if not _is_category_compatible(candidate.category, target_cat):
                saw_cat_mismatch = True
                continue
            if candidate.category == "hotel" and not is_valid_hotel_poi(
                raw_name, raw_type, target_cat, item
            ):
                saw_invalid_hotel = True
                continue
            if candidate.category not in ("hotel", "food") and not is_valid_scenic_poi(
                raw_name, raw_type, target_cat, item
            ):
                saw_invalid_scenic = True
                continue
            sim = _poi_name_similarity(candidate.name, raw_name, city=city)
            if sim < _POI_SIMILARITY_THRESHOLD:
                saw_low_sim = True
                continue
            if sim > best_score:
                best_score = sim
                best_item = item

        if best_item is None:
            reason: GroundFailureReason = "low_similarity"
            if saw_low_sim:
                reason = "low_similarity"
            elif saw_invalid_hotel:
                reason = "invalid_hotel"
            elif saw_invalid_scenic:
                reason = "invalid_scenic"
            elif saw_cat_mismatch:
                reason = "category_mismatch"
            logger.info(
                "POI grounding rejected (%s): %s in %s (top=%s)",
                reason,
                candidate.name,
                city,
                hits[0].get("name"),
            )
            return GroundingAttempt(
                candidate=candidate,
                grounded=None,
                failure_reason=reason,
                nearby_hits=nearby_hits,
            )

        grounded_res = await self._raw_to_grounded(
            raw_item=best_item,
            city=city,
            fallback_category=candidate.category,
            duration_min=candidate.suggested_duration_min,
            fallback_cost=candidate.estimated_cost_cny,
            priority=candidate.priority,
        )
        if (
            grounded_res is not None
            and candidate.category == "hotel"
            and not is_valid_hotel_poi(
                grounded_res.name,
                str((grounded_res.raw_metadata or {}).get("type") or ""),
                grounded_res.category,
                grounded_res.raw_metadata,
            )
        ):
            return GroundingAttempt(
                candidate=candidate,
                grounded=None,
                failure_reason="invalid_hotel",
                nearby_hits=nearby_hits,
            )
        if (
            grounded_res is not None
            and candidate.category not in ("hotel", "food")
            and not is_valid_scenic_poi(
                grounded_res.name,
                str((grounded_res.raw_metadata or {}).get("type") or ""),
                grounded_res.category,
                grounded_res.raw_metadata,
            )
        ):
            return GroundingAttempt(
                candidate=candidate,
                grounded=None,
                failure_reason="invalid_scenic",
                nearby_hits=nearby_hits,
            )
        return GroundingAttempt(
            candidate=candidate,
            grounded=grounded_res,
            failure_reason="ok" if grounded_res is not None else "no_hits",
            nearby_hits=nearby_hits,
        )

    async def ground_candidate(self, candidate: POICandidate, city: str) -> GroundedPOI | None:
        """将单个 LLM 候选 POI 与地图真值库对齐；不满足类别或名称相似度门槛则过滤。"""
        attempt = await self.ground_candidate_with_diagnostics(candidate, city)
        return attempt.grounded

    async def ground_must_visit_poi(self, name: str, city: str) -> GroundingAttempt:
        """必去景点独立锚定通道：别名词典 -> 括号/后缀归一化变体 -> 核心词兜底匹配。"""
        clean = str(name or "").strip()
        if not clean:
            return GroundingAttempt(
                candidate=POICandidate(name="", category="scenic", priority=5),
                grounded=None,
                failure_reason="no_hits",
            )

        variants = _normalize_scenic_query_variants(clean, city)
        last_attempt: GroundingAttempt | None = None

        for variant in variants:
            cand = POICandidate(name=variant, category="scenic", priority=5)
            attempt = await self.ground_candidate_with_diagnostics(cand, city)
            if attempt.grounded is not None:
                grounded = attempt.grounded
                meta = dict(grounded.raw_metadata or {})
                meta["must_visit_channel"] = True
                if clean.lower() != grounded.name.strip().lower():
                    meta.setdefault("must_visit_alias", clean)
                enriched = grounded.model_copy(
                    update={"priority": max(5, grounded.priority), "raw_metadata": meta}
                )
                return attempt.model_copy(update={"grounded": enriched})
            if last_attempt is None:
                last_attempt = attempt

        # 兜底：若存在合规景点命中但因全称差异导致标准阈值略低，允许合理核心词包容匹配
        for variant in variants[:3]:
            try:
                hits = await self.search_poi(keywords=variant, city=city)
            except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError):
                continue
            v_core = _normalize_poi_token(_PARENS_RE.sub("", variant), city)
            v_stem = _GENERIC_SUFFIX_RE.sub("", v_core)
            best_item: dict[str, Any] | None = None
            best_score = 0.0
            for item in hits[:5]:
                raw_name = str(item.get("name") or "")
                raw_type = str(item.get("type") or "")
                target_cat = infer_category(raw_type, fallback="scenic")
                if not _is_category_compatible("scenic", target_cat):
                    continue
                if not is_valid_scenic_poi(raw_name, raw_type, target_cat, item):
                    continue
                t_core = _normalize_poi_token(_PARENS_RE.sub("", raw_name), city)
                t_stem = _GENERIC_SUFFIX_RE.sub("", t_core)
                sim = _poi_name_similarity(variant, raw_name, city=city)
                core_overlap = (len(v_stem) >= 2 and v_stem in t_core) or (
                    len(t_stem) >= 2
                    and t_stem in v_core
                    and len(t_stem) / max(1, len(v_core)) >= 0.6
                )
                if sim >= 0.45 or (core_overlap and sim >= 0.35):
                    score = sim + (0.2 if core_overlap else 0.0)
                    if score > best_score:
                        best_score = score
                        best_item = item
            if best_item is not None:
                grounded_fb = await self._raw_to_grounded(
                    raw_item=best_item,
                    city=city,
                    fallback_category="scenic",
                    duration_min=90,
                    fallback_cost=0.0,
                    priority=5,
                )
                if grounded_fb is not None and is_valid_scenic_poi(
                    grounded_fb.name,
                    str((grounded_fb.raw_metadata or {}).get("type") or ""),
                    grounded_fb.category,
                    grounded_fb.raw_metadata,
                ):
                    meta = dict(grounded_fb.raw_metadata or {})
                    meta["must_visit_channel"] = True
                    if clean.lower() != grounded_fb.name.strip().lower():
                        meta.setdefault("must_visit_alias", clean)
                    enriched = grounded_fb.model_copy(update={"priority": 5, "raw_metadata": meta})
                    return GroundingAttempt(
                        candidate=POICandidate(name=clean, category="scenic", priority=5),
                        grounded=enriched,
                        failure_reason="ok",
                        nearby_hits=last_attempt.nearby_hits if last_attempt else [],
                    )

        if last_attempt is not None:
            return last_attempt
        return GroundingAttempt(
            candidate=POICandidate(name=clean, category="scenic", priority=5),
            grounded=None,
            failure_reason="no_hits",
        )

    async def search_category_pois(
        self,
        city: str,
        category: Literal["hotel", "food", "scenic"],
        keywords: str = "",
        limit: int = 6,
    ) -> list[GroundedPOI]:
        """按大类（酒店/餐厅/景点）批量检索并对齐真实高分 POI（启用城市+类别级缓存）。"""
        cache_payload = {
            "provider": self.mode,
            "city": _normalize_cache_city(city),
            "category": category,
            "keywords": _normalize_cache_keywords(keywords),
            "limit": int(limit),
        }
        cached = await self.cache.get("category_pois", cache_payload)
        if isinstance(cached, list) and cached:
            return [GroundedPOI.model_validate(item) for item in cached]

        default_kw = {"hotel": "酒店", "food": "餐厅", "scenic": "景点"}[category]
        query = f"{keywords} {default_kw}".strip() if keywords else default_kw
        try:
            hits = await self.search_poi(keywords=query, city=city)
        except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError) as exc:
            logger.warning("search_category_pois failed (%s/%s): %s", city, category, exc)
            return []
        default_dur = 60 if category == "food" else (30 if category == "hotel" else 120)

        out: list[GroundedPOI] = []
        seen: set[str] = set()
        for item in hits:
            grounded = await self.ground_raw_item(
                raw_item=item,
                city=city,
                fallback_category=category,
                duration_min=default_dur,
            )
            if grounded is None or grounded.poi_id in seen:
                continue
            if category == "hotel" and not is_valid_hotel_poi(
                grounded.name,
                str((grounded.raw_metadata or {}).get("type") or ""),
                grounded.category,
                grounded.raw_metadata,
            ):
                continue
            if category == "food" and grounded.category != "food":
                continue
            if category == "scenic" and not is_valid_scenic_poi(
                grounded.name,
                str((grounded.raw_metadata or {}).get("type") or ""),
                grounded.category,
                grounded.raw_metadata,
            ):
                continue
            seen.add(grounded.poi_id)
            out.append(grounded)
            if len(out) >= limit:
                break
        if out:
            await self.cache.set(
                "category_pois",
                cache_payload,
                [item.model_dump() for item in out],
            )
        return out

    async def warmup_popular_cities(
        self,
        cities: Sequence[str] | None = None,
        *,
        categories: Sequence[Literal["hotel", "food", "scenic"]] = ("scenic", "hotel", "food"),
    ) -> int:
        """按城市 + 类别预热高频城市缓存，返回成功写入的条目总数。"""
        targets = list(cities) if cities is not None else list(POPULAR_WARMUP_CITIES)
        supported = self.provider.supported_cities()
        if supported is not None:
            supported_set = {_normalize_cache_city(c) for c in supported}
            targets = [c for c in targets if _normalize_cache_city(c) in supported_set]

        warmed = 0
        for city in targets:
            for category in categories:
                try:
                    items = await self.search_category_pois(city=city, category=category, limit=6)
                    warmed += len(items)
                except Exception:  # noqa: BLE001
                    logger.warning("warmup_popular_cities skipped %s/%s", city, category)
        return warmed

    async def ground_candidates_with_diagnostics(
        self, candidates: list[POICandidate], city: str
    ) -> tuple[list[GroundedPOI], list[GroundingAttempt]]:
        """并发批量校验候选 POI，返回去重真值列表及每条候选的对齐诊断结果。"""
        use_legacy_override = type(
            self
        ).ground_candidate is not MapService.ground_candidate or "ground_candidate" in vars(self)

        async def _eval_one(cand: POICandidate) -> GroundingAttempt:
            if use_legacy_override:
                res = await self.ground_candidate(cand, city)
                return GroundingAttempt(
                    candidate=cand,
                    grounded=res,
                    failure_reason="ok" if res is not None else "no_hits",
                )
            return await self.ground_candidate_with_diagnostics(cand, city)

        raw_attempts = await asyncio.gather(
            *(_eval_one(c) for c in candidates),
            return_exceptions=True,
        )
        dedup: dict[str, GroundedPOI] = {}
        attempts: list[GroundingAttempt] = []
        for cand, item in zip(candidates, raw_attempts, strict=True):
            if isinstance(item, BaseException):
                logger.warning("POI grounding error: %s", item)
                attempts.append(
                    GroundingAttempt(candidate=cand, grounded=None, failure_reason="error")
                )
                continue
            attempts.append(item)
            grounded = item.grounded
            if grounded is None:
                continue
            existing = dedup.get(grounded.poi_id)
            if existing is None or grounded.priority > existing.priority:
                dedup[grounded.poi_id] = grounded
        return list(dedup.values()), attempts

    async def ground_candidates(
        self, candidates: list[POICandidate], city: str
    ) -> list[GroundedPOI]:
        """并发批量校验候选 POI，自动去重并保留最高优先级条目。"""
        grounded, _ = await self.ground_candidates_with_diagnostics(candidates, city)
        return grounded

    async def build_travel_matrix_detailed(
        self,
        pois: list[GroundedPOI],
        mode: TransportMode,
    ) -> TravelMatrixResult:
        """构建 N x N 通行矩阵并附带来源与估算标记，单列失败自动降级 Haversine。"""
        n = len(pois)
        dist_matrix = [[0] * n for _ in range(n)]
        dur_matrix = [[0] * n for _ in range(n)]
        base_src: Literal["amap_mcp", "mock", "haversine_fallback"] = (
            "amap_mcp" if self.mode == "amap_mcp" else "mock"
        )
        if n <= 1:
            return TravelMatrixResult(
                distance_m=dist_matrix,
                duration_min=dur_matrix,
                source=base_src,
                is_estimated=False,
            )

        origins = [p.location for p in pois]

        async def _fetch_col(dest_idx: int) -> tuple[int, list[tuple[int, int]], bool]:
            dest = pois[dest_idx].location
            payload = {
                "provider": self.mode,
                "origins": [o.to_amap_str() for o in origins],
                "destination": dest.to_amap_str(),
                "mode": mode,
            }
            cached = await self.cache.get("distance_col", payload)
            if cached:
                return dest_idx, [(int(d), int(t)) for d, t in cached], False
            try:
                pairs = await self.provider.get_distances(
                    origins=origins, destination=dest, mode=mode
                )
                if pairs:
                    await self.cache.set("distance_col", payload, [[d, t] for d, t in pairs])
                return dest_idx, pairs, False
            except (
                AMapAPIError,
                httpx.HTTPError,
                TimeoutError,
                RuntimeError,
                OSError,
            ) as exc:
                logger.warning(
                    "get_distances col=%d failed, falling back to haversine: %s", dest_idx, exc
                )
                fb_pairs = [_estimate_leg(orig, dest, mode) for orig in origins]
                return dest_idx, fb_pairs, True

        cols = await asyncio.gather(*(_fetch_col(j) for j in range(n)))
        used_fallback = False
        for j, pairs, col_fb in cols:
            if col_fb:
                used_fallback = True
            for i, (dist_m, dur_min) in enumerate(pairs):
                if i != j:
                    if dist_m <= 0 and pois[i].location.haversine_km(pois[j].location) >= 0.05:
                        dist_m = _estimate_leg(pois[i].location, pois[j].location, mode)[0]
                    dist_matrix[i][j] = dist_m
                    dur_matrix[i][j] = dur_min

        if used_fallback:
            return TravelMatrixResult(
                distance_m=dist_matrix,
                duration_min=dur_matrix,
                source="haversine_fallback",
                is_estimated=True,
                estimation_note="部分或全部测距接口失败，已降级为球面直线路网估算",
            )
        is_transit_est = base_src == "amap_mcp" and mode == "transit"
        return TravelMatrixResult(
            distance_m=dist_matrix,
            duration_min=dur_matrix,
            source=base_src,
            is_estimated=is_transit_est,
            estimation_note=(
                "公交矩阵由高德驾车路网耗时换算估算（单段导航请用 get_route）"
                if is_transit_est
                else ""
            ),
        )

    async def build_travel_matrix(
        self,
        pois: list[GroundedPOI],
        mode: TransportMode,
    ) -> tuple[list[list[int]], list[list[int]]]:
        """构建 N x N 真实通行矩阵：(distance_matrix_m, duration_matrix_min)。"""
        res = await self.build_travel_matrix_detailed(pois, mode)
        return res.distance_m, res.duration_min
