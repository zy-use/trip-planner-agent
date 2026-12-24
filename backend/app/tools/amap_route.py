"""真实道路路径 —— 调高德 Web 服务路径规划，替代"直线距离 × 1.35"

为什么必须换成真路线：
  直线画在地图上是"穿楼过河"的假线，里程也偏小，用户拿它判断"景点排得合不合理"
  会得出错误结论。实测武侯祠 → 杜甫草堂：直线约 2.9 公里，实际步行 3.9 公里、52 分钟。

三种出行方式对应三个接口：
  步行      -> /v3/direction/walking
  自驾/打车 -> /v3/direction/driving
  公共交通  -> /v3/direction/transit/integrated（需要城市名）

两个务实的处理：
  1. **1 公里以内直接按步行算**：公交接口对"200 米"这种距离根本没有方案，
     硬查只会失败；这么近的距离人也是走过去。
  2. **公交查不到时退步行**（而不是退直线）：能走到的距离，步行时间和路径都是真的。

仍然拿不到就返回 None，上层退回直线估算并把 leg.source 标成 "straight"，
界面上能看出"这段是估的"。绝不把估算包装成实测。
"""
import math
import time
from typing import Dict, List, Optional, Tuple

import requests

DIRECTION_URL = "https://restapi.amap.com/v3/direction/{mode}"

MODE_BY_TRANSPORT = {
    "步行": "walking",
    "自驾": "driving",
    "打车": "driving",
    "公共交通": "transit/integrated",
}

MODE_LABEL = {
    "walking": "步行",
    "driving": "驾车",
    "transit/integrated": "公交",
}

WALK_ONLY_KM = 1.0      # 这么近的距离，直接按步行规划


def _distance_km(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """两点直线距离，只用来决定"要不要走路"和排序，不参与展示"""
    r = 6371.0
    lng1, lat1 = a
    lng2, lat2 = b
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _parse_polyline(text: Optional[str]) -> List[List[float]]:
    """"104.03,30.66;104.04,30.67" -> [[104.03,30.66], ...]"""
    if not text:
        return []
    points = []
    for chunk in str(text).split(";"):
        if "," not in chunk:
            continue
        lng, lat = chunk.split(",")[:2]
        try:
            points.append([float(lng), float(lat)])
        except ValueError:
            continue
    return points


def _steps_path(steps: List[Dict]) -> List[List[float]]:
    path: List[List[float]] = []
    for step in steps or []:
        path.extend(_parse_polyline(step.get("polyline")))
    return path


class AmapRouter:
    """一次 /plan 用一个实例：内部缓存 + 轻限速，避免重复请求同一段路"""

    def __init__(self, key: str, transportation: str = "公共交通", city: str = "",
                 timeout: float = 8.0):
        self.key = key
        self.mode = MODE_BY_TRANSPORT.get(transportation, "driving")
        self.city = city
        self.timeout = timeout
        self._cache: Dict[Tuple, Optional[Dict]] = {}
        self.calls = 0
        self.failures = 0

    # ------------------------------------------------------------------
    def leg(self, a: Tuple[float, float], b: Tuple[float, float]) -> Optional[Dict]:
        """a、b 都是 (经度, 纬度)，返回 {"distance_km","minutes","path","mode","source"}"""
        ck = (round(a[0], 5), round(a[1], 5), round(b[0], 5), round(b[1], 5))
        if ck in self._cache:
            return self._cache[ck]

        info = None
        for mode in self._candidate_modes(a, b):
            info = self._fetch(mode, a, b)
            if info:
                break
        if info is None:
            self.failures += 1
        self._cache[ck] = info
        return info

    def _candidate_modes(self, a, b) -> List[str]:
        """按顺序尝试的接口：先试最合适的，再退一步"""
        if self.mode.startswith("transit"):
            return ["walking"] if _distance_km(a, b) <= WALK_ONLY_KM \
                else ["transit/integrated", "walking"]
        if self.mode == "walking":
            return ["walking"]
        return ["driving"]

    # ------------------------------------------------------------------
    def _fetch(self, mode: str, a, b) -> Optional[Dict]:
        params = {
            "origin": f"{a[0]:.6f},{a[1]:.6f}",
            "destination": f"{b[0]:.6f},{b[1]:.6f}",
            "key": self.key,
        }
        if mode.startswith("transit"):
            params["city"] = self.city or "全国"
        try:
            self.calls += 1
            resp = requests.get(DIRECTION_URL.format(mode=mode), params=params,
                                timeout=self.timeout)
            data = resp.json()
            if str(data.get("status")) != "1":
                return None
            return self._parse(data, mode)
        except Exception as e:                      # 网络/配额/超时，一律降级
            print(f"    路径规划失败（{mode}）{type(e).__name__}: {e}")
            return None
        finally:
            time.sleep(0.12)                        # 轻限速，避免触发高德 QPS

    def _parse(self, data: Dict, mode: str) -> Optional[Dict]:
        route = data.get("route") or {}
        if mode.startswith("transit"):
            transits = route.get("transits") or []
            if not transits:
                return None
            t = transits[0]
            path: List[List[float]] = []
            for seg in t.get("segments") or []:
                path.extend(_steps_path((seg.get("walking") or {}).get("steps") or []))
                for line in (seg.get("bus") or {}).get("buslines") or []:
                    path.extend(_parse_polyline(line.get("polyline")))
            if not path:
                return None
            return self._build(t.get("distance"), t.get("duration"), path, mode)

        paths = route.get("paths") or []
        if not paths:
            return None
        p = paths[0]
        path = _steps_path(p.get("steps") or [])
        if not path:
            return None
        return self._build(p.get("distance"), p.get("duration"), path, mode)

    def _build(self, distance, duration, path: List[List[float]], mode: str) -> Optional[Dict]:
        try:
            meters = float(distance)
            seconds = float(duration)
        except (TypeError, ValueError):
            return None
        if meters <= 0:
            return None
        return {
            "distance_km": round(meters / 1000.0, 2),
            "minutes": max(1, int(round(seconds / 60.0))),
            "path": path,
            "mode": MODE_LABEL.get(mode, mode),
            "source": "amap",
        }


def build_leg_fn(key: str, transportation: str, city: str):
    """给排程器用的 leg 函数；没有 key 就返回 None（排程器退回直线估算）"""
    if not key:
        return None
    return AmapRouter(key, transportation, city).leg
