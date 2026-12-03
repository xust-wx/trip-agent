from __future__ import annotations

import datetime as dt
from typing import Any

from trip_agent.mcp_client.base import MapProvider
from trip_agent.schemas import GeoPoint, TransitLeg, TransportMode, WeatherDay

# 内置高质量 Mock 城市真值数据（真实 GCJ-02 经纬度、真实开放时间与闭馆日）
# 用于在未配置高德 Key 时无缝跑通全链路开发、算法单元测试与演示。
_MOCK_POIS: dict[str, list[dict[str, Any]]] = {
    "北京": [
        {
            "poi_id": "MOCK_BJ_001",
            "name": "故宫博物院",
            "city": "北京",
            "address": "北京市东城区景山前街4号",
            "location": "116.397026,39.918058",
            "type": "风景名胜;博物馆",
            "rating": 4.9,
            "open_time": "08:30-17:00",
            "closed_weekdays": [0],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_BJ_002",
            "name": "天安门广场",
            "city": "北京",
            "address": "北京市东城区东长安街",
            "location": "116.397477,39.903738",
            "type": "风景名胜;广场",
            "rating": 4.9,
            "open_time": "05:00-22:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_BJ_003",
            "name": "景山公园",
            "city": "北京",
            "address": "北京市西城区景山西街44号",
            "location": "116.396894,39.925279",
            "type": "风景名胜;公园",
            "rating": 4.8,
            "open_time": "06:30-21:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_BJ_004",
            "name": "中国国家博物馆",
            "city": "北京",
            "address": "北京市东城区东长安街16号",
            "location": "116.401394,39.905212",
            "type": "科教文化服务;博物馆",
            "rating": 4.9,
            "open_time": "09:00-17:00",
            "closed_weekdays": [0],
            "indoor": True,
        },
        {
            "poi_id": "MOCK_BJ_005",
            "name": "颐和园",
            "city": "北京",
            "address": "北京市海淀区新建宫门路19号",
            "location": "116.275473,39.999982",
            "type": "风景名胜;公园",
            "rating": 4.9,
            "open_time": "06:30-19:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_BJ_006",
            "name": "圆明园遗址公园",
            "city": "北京",
            "address": "北京市海淀区清华西路28号",
            "location": "116.300568,40.008078",
            "type": "风景名胜;公园",
            "rating": 4.7,
            "open_time": "07:00-19:30",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_BJ_007",
            "name": "天坛公园",
            "city": "北京",
            "address": "北京市东城区天坛内东里7号",
            "location": "116.410886,39.881949",
            "type": "风景名胜;公园",
            "rating": 4.8,
            "open_time": "06:00-21:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_BJ_008",
            "name": "南锣鼓巷",
            "city": "北京",
            "address": "北京市东城区交道口街道",
            "location": "116.403119,39.937119",
            "type": "购物服务;特色商业街",
            "rating": 4.5,
            "open_time": "09:00-22:30",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_BJ_009",
            "name": "什刹海",
            "city": "北京",
            "address": "北京市西城区地安门西大街",
            "location": "116.386327,39.940352",
            "type": "风景名胜;湖泊",
            "rating": 4.7,
            "open_time": "00:00-23:59",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_BJ_010",
            "name": "四季民福烤鸭店(故宫店)",
            "city": "北京",
            "address": "北京市东城区南池子大街11号",
            "location": "116.402139,39.913677",
            "type": "餐饮服务;中餐厅",
            "rating": 4.8,
            "open_time": "10:30-21:30",
            "closed_weekdays": [],
            "indoor": True,
        },
        {
            "poi_id": "MOCK_BJ_011",
            "name": "798艺术区",
            "city": "北京",
            "address": "北京市朝阳区酒仙桥路4号",
            "location": "116.495932,39.984094",
            "type": "科教文化服务;美术馆",
            "rating": 4.6,
            "open_time": "10:00-18:00",
            "closed_weekdays": [],
            "indoor": True,
        },
        {
            "poi_id": "MOCK_BJ_012",
            "name": "奥林匹克公园(鸟巢水立方)",
            "city": "北京",
            "address": "北京市朝阳区国家体育场南路1号",
            "location": "116.396574,39.992943",
            "type": "风景名胜;公园",
            "rating": 4.7,
            "open_time": "08:00-22:00",
            "closed_weekdays": [],
            "indoor": False,
        },
    ],
    "杭州": [
        {
            "poi_id": "MOCK_HZ_001",
            "name": "西湖风景名胜区(断桥残雪)",
            "city": "杭州",
            "address": "杭州市西湖区北山街",
            "location": "120.151098,30.258281",
            "type": "风景名胜;湖泊",
            "rating": 4.9,
            "open_time": "00:00-23:59",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_HZ_002",
            "name": "灵隐寺",
            "city": "杭州",
            "address": "杭州市西湖区灵隐路法云弄1号",
            "location": "120.101425,30.240872",
            "type": "风景名胜;寺庙",
            "rating": 4.8,
            "open_time": "07:00-17:30",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_HZ_003",
            "name": "雷峰塔景区",
            "city": "杭州",
            "address": "杭州市西湖区南山路15号",
            "location": "120.148732,30.231178",
            "type": "风景名胜;塔",
            "rating": 4.7,
            "open_time": "08:00-20:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_HZ_004",
            "name": "浙江省博物馆(之江馆区)",
            "city": "杭州",
            "address": "杭州市西湖区文景路",
            "location": "120.104672,30.156411",
            "type": "科教文化服务;博物馆",
            "rating": 4.8,
            "open_time": "09:00-17:00",
            "closed_weekdays": [0],
            "indoor": True,
        },
        {
            "poi_id": "MOCK_HZ_005",
            "name": "河坊街历史文化街区",
            "city": "杭州",
            "address": "杭州市上城区河坊街",
            "location": "120.171228,30.241439",
            "type": "购物服务;特色商业街",
            "rating": 4.6,
            "open_time": "09:00-22:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_HZ_006",
            "name": "西溪国家湿地公园",
            "city": "杭州",
            "address": "杭州市西湖区天目山路518号",
            "location": "120.062815,30.268854",
            "type": "风景名胜;湿地公园",
            "rating": 4.7,
            "open_time": "08:00-17:30",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_HZ_007",
            "name": "楼外楼(孤山路店)",
            "city": "杭州",
            "address": "杭州市西湖区孤山路30号",
            "location": "120.141982,30.251204",
            "type": "餐饮服务;中餐厅",
            "rating": 4.6,
            "open_time": "10:30-21:00",
            "closed_weekdays": [],
            "indoor": True,
        },
        {
            "poi_id": "MOCK_HZ_008",
            "name": "京杭大运河小河直街",
            "city": "杭州",
            "address": "杭州市拱墅区小河直街",
            "location": "120.135562,30.312791",
            "type": "风景名胜;历史街区",
            "rating": 4.7,
            "open_time": "09:00-22:00",
            "closed_weekdays": [],
            "indoor": False,
        },
    ],
    "成都": [
        {
            "poi_id": "MOCK_CD_001",
            "name": "成都大熊猫繁育研究基地",
            "city": "成都",
            "address": "成都市成华区熊猫大道1375号",
            "location": "104.145632,30.738126",
            "type": "风景名胜;动物园",
            "rating": 4.9,
            "open_time": "07:30-18:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_CD_002",
            "name": "宽窄巷子",
            "city": "成都",
            "address": "成都市青羊区长顺上街127号",
            "location": "104.053242,30.663791",
            "type": "风景名胜;历史街区",
            "rating": 4.7,
            "open_time": "00:00-23:59",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_CD_003",
            "name": "武侯祠博物馆",
            "city": "成都",
            "address": "成都市武侯区武侯祠大街231号",
            "location": "104.048045,30.646118",
            "type": "科教文化服务;博物馆",
            "rating": 4.8,
            "open_time": "09:00-18:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_CD_004",
            "name": "锦里古街",
            "city": "成都",
            "address": "成都市武侯区武侯祠大街231号附1号",
            "location": "104.049711,30.645492",
            "type": "购物服务;特色商业街",
            "rating": 4.6,
            "open_time": "09:00-22:30",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_CD_005",
            "name": "杜甫草堂博物馆",
            "city": "成都",
            "address": "成都市青羊区青华路37号",
            "location": "104.028217,30.659852",
            "type": "科教文化服务;博物馆",
            "rating": 4.8,
            "open_time": "09:00-18:00",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_CD_006",
            "name": "春熙路太古里",
            "city": "成都",
            "address": "成都市锦江区中纱帽街8号",
            "location": "104.081534,30.653411",
            "type": "购物服务;商圈",
            "rating": 4.8,
            "open_time": "10:00-22:30",
            "closed_weekdays": [],
            "indoor": False,
        },
        {
            "poi_id": "MOCK_CD_007",
            "name": "成都博物馆",
            "city": "成都",
            "address": "成都市青羊区小河街1号",
            "location": "104.062621,30.658485",
            "type": "科教文化服务;博物馆",
            "rating": 4.9,
            "open_time": "09:00-17:00",
            "closed_weekdays": [0],
            "indoor": True,
        },
        {
            "poi_id": "MOCK_CD_008",
            "name": "建设路小吃街",
            "city": "成都",
            "address": "成都市成华区建设巷",
            "location": "104.101125,30.671312",
            "type": "餐饮服务;小吃街",
            "rating": 4.7,
            "open_time": "11:00-23:00",
            "closed_weekdays": [],
            "indoor": False,
        },
    ],
}


def _normalize_city(city: str) -> str:
    return city.strip().removesuffix("市")


def _estimate_leg(origin: GeoPoint, destination: GeoPoint, mode: TransportMode) -> tuple[int, int]:
    """根据球面距离与城市路网迂回系数估算真实通勤距离(m)与时长(min)。"""
    straight_km = origin.haversine_km(destination)
    road_km = straight_km * 1.28
    distance_m = round(road_km * 1000)
    if distance_m < 50:
        return 0, 0
    if mode == "walking":
        minutes = max(2, round((road_km / 4.5) * 60))
    elif mode == "driving":
        # 城市均速 ~24km/h + 上下车缓冲 4 分钟
        minutes = max(5, round((road_km / 24.0) * 60) + 4)
    else:
        # 公共交通：均速 ~18km/h + 换乘候车缓冲 10 分钟
        minutes = max(8, round((road_km / 18.0) * 60) + 10)
    return distance_m, minutes


class MockMapProvider(MapProvider):
    """离线高保真 Mock 地图提供者（零 Key 即可完整运行与单测）。"""

    provider_name = "mock"

    def __init__(self) -> None:
        self._id_index: dict[str, dict[str, Any]] = {}
        for pois in _MOCK_POIS.values():
            for p in pois:
                self._id_index[p["poi_id"]] = p

    async def list_tools(self) -> list[str]:
        return [
            "maps_text_search",
            "maps_search_detail",
            "maps_weather",
            "maps_direction_driving",
            "maps_direction_walking",
            "maps_direction_transit_integrated",
            "maps_distance",
        ]

    async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
        city_key = _normalize_city(city)
        pool = _MOCK_POIS.get(city_key, [])
        kw = keywords.strip().lower()
        if not kw:
            return pool[:5]

        scored: list[tuple[int, dict[str, Any]]] = []
        for item in pool:
            name_l = item["name"].lower()
            type_l = item["type"].lower()
            if kw == name_l:
                scored.append((100, item))
            elif kw in name_l or name_l in kw:
                scored.append((80, item))
            elif kw in type_l:
                scored.append((50, item))
            else:
                # 字符重叠度作为模糊匹配
                overlap = len(set(kw) & set(name_l))
                if overlap >= 2:
                    scored.append((overlap * 10, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:5]]

    async def get_poi_detail(self, poi_id: str) -> dict[str, Any] | None:
        return self._id_index.get(poi_id)

    async def get_weather(self, city: str) -> list[WeatherDay]:
        today = dt.date.today()
        samples = [
            ("晴", "晴", "22", "11", False),
            ("多云", "阴", "20", "12", False),
            ("小雨", "多云", "17", "10", True),
            ("晴", "多云", "23", "13", False),
        ]
        result: list[WeatherDay] = []
        for idx, (dw, nw, dt_t, nt_t, rainy) in enumerate(samples):
            day_str = (today + dt.timedelta(days=idx)).isoformat()
            result.append(
                WeatherDay(
                    date=day_str,
                    day_weather=dw,
                    night_weather=nw,
                    day_temp=dt_t,
                    night_temp=nt_t,
                    is_rainy=rainy,
                )
            )
        return result

    async def get_route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        mode: TransportMode,
        city: str = "",
    ) -> TransitLeg:
        distance_m, duration_min = _estimate_leg(origin, destination, mode)
        return TransitLeg(
            from_poi_id=origin.to_amap_str(),
            to_poi_id=destination.to_amap_str(),
            mode=mode,
            distance_m=distance_m,
            duration_min=duration_min,
            polyline=[origin, destination],
            source="mock",
        )

    async def get_distances(
        self,
        origins: list[GeoPoint],
        destination: GeoPoint,
        mode: TransportMode,
    ) -> list[tuple[int, int]]:
        return [_estimate_leg(orig, destination, mode) for orig in origins]
