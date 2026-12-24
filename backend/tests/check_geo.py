"""片区化（地理一致性）自检 —— 纯函数，不联网

用法（在 backend/ 目录下）：
    python tests/check_geo.py

覆盖用户实际遇到的那个故障：
  成都市区 + 青城山 + 元通古镇 被塞进同一趟行程，
  两两相距 40 公里，酒店/餐饮/通勤全部失真。

要验证的行为：
  1. 近的点归到一簇，远的分开；
  2. 一天只装一个片区的景点；
  3. 片区比天数多 → 只保留主要片区，被丢掉的景点要在提示里点名；
  4. 含必去景点的片区不许被丢；
  5. 片区比天数少 → 把大片区摊到多余的天上（同片区玩两天）；
  6. 没坐标的景点不能被悄悄丢掉。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.tools.geo_plan import CLUSTER_KM, cluster_points, regroup_days  # noqa: E402
from app.tools.geo_plan import _dist_km                                  # noqa: E402

CASES = []

# 成都市区（彼此很近）
CITY = [
    ("武侯祠", 104.0475, 30.6455),
    ("锦里", 104.0490, 30.6440),
    ("宽窄巷子", 104.0555, 30.6690),
    ("杜甫草堂", 104.0290, 30.6600),
]
# 都江堰青城山（离市区约 55 公里）
QINGCHENG = [("青城山景区", 103.5700, 30.9000)]
# 崇州元通古镇（离市区约 40 公里、离青城山约 45 公里）
YUANTONG = [("元通古镇", 103.6200, 30.7000)]


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def _day(index, spots):
    return {
        "day_index": index,
        "date": f"2026-12-{15 + index}",
        "attractions": [
            {"name": n, "location": {"longitude": lng, "latitude": lat}}
            for n, lng, lat in spots
        ],
    }


def check_clustering():
    print("\n===== 聚类 =====")
    pts = [(lng, lat) for _, lng, lat in CITY + QINGCHENG + YUANTONG]
    clusters = cluster_points(pts)
    check("三个片区被分成三簇", len(clusters) == 3, f"实际 {len(clusters)} 簇")
    sizes = sorted(len(c["members"]) for c in clusters)
    check("市区四个点在同一簇", sizes == [1, 1, 4], str(sizes))


def check_regroup_spread():
    """用户遇到的情况：一天里混了两个相距 40 公里的点"""
    print("\n===== 跨片区被拆开 =====")
    # 3 个片区（市区 / 青城山 / 元通），但只有 2 天 → 必须丢掉一个片区
    days = [_day(0, CITY[:2] + QINGCHENG), _day(1, CITY[2:] + YUANTONG)]
    warnings = regroup_days(days, CLUSTER_KM, must_names=[])

    # 断言：每天的景点两两距离不超过阈值（这就是"不合理"的量化定义）
    worst = 0.0
    for day in days:
        pts = [(a["location"]["longitude"], a["location"]["latitude"]) for a in day["attractions"]]
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                worst = max(worst, _dist_km(pts[i], pts[j]))
    check(f"任意同天两景点距离 ≤ {CLUSTER_KM} 公里", worst <= CLUSTER_KM,
          f"实际最大 {worst:.1f} 公里")
    check("被挤掉的景点写进了提示", any("没有安排" in w for w in warnings), str(warnings))
    kept = [a["name"] for d in days for a in d["attractions"]]
    check("市区景点（最大片区）都保留", all(n in kept for n, _, _ in CITY), str(kept))
    check("每天都标了片区号", all("_cluster" in d for d in days),
          str([d["_cluster"] for d in days]))


def check_must_visit_kept():
    """用户指定了远处的景点：宁可牺牲一个"顺路"的点，也不能丢掉它"""
    print("\n===== 必去景点优先保留 =====")
    must_day = _day(0, CITY[:3])
    must_day["attractions"][0]["user_specified"] = True
    days = [must_day, _day(1, CITY[3:]), _day(2, QINGCHENG), _day(3, YUANTONG)]
    # 4 个片区、3 天；必去点在第一个片区
    regroup_days(days, CLUSTER_KM, must_names=["武侯祠"])
    kept = [a["name"] for d in days for a in d["attractions"]]
    check("必去景点仍在行程里", "武侯祠" in kept, str(kept))


def check_fewer_clusters_than_days():
    """3 天但只有 1 个片区：把片区摊开，别让后两天空着"""
    print("\n===== 片区少于天数 =====")
    days = [_day(0, CITY), _day(1, []), _day(2, [])]
    regroup_days(days, CLUSTER_KM, must_names=[])
    counts = [len(d["attractions"]) for d in days]
    check("每天都有景点", all(c > 0 for c in counts), str(counts))
    check("景点总数没变", sum(counts) == len(CITY), str(sum(counts)))
    check("摊开的几天属于同一片区",
          len({d["_cluster"] for d in days}) == 1, str([d["_cluster"] for d in days]))

    # 回归：原来"每次只搬 1 个"，10 个点分 2 天会变成 9/1
    def _many(n=10):
        return [{"name": f"点{i}",
                 "location": {"longitude": 104.05 + i * 0.002,
                              "latitude": 30.65 + i * 0.001}} for i in range(n)]

    def _empty_day(index):
        return {"day_index": index, "date": f"2026-12-{15 + index}", "attractions": []}

    days2 = [_empty_day(0), _empty_day(1)]
    days2[0]["attractions"] = _many()
    regroup_days(days2, CLUSTER_KM, must_names=[])
    counts2 = [len(d["attractions"]) for d in days2]
    check("10 个点分 2 天要均分（5/5，不是 9/1）", counts2 == [5, 5], str(counts2))

    days3 = [_empty_day(0), _empty_day(1), _empty_day(2)]
    days3[0]["attractions"] = _many()
    regroup_days(days3, CLUSTER_KM, must_names=[])
    counts3 = [len(d["attractions"]) for d in days3]
    check("10 个点分 3 天，每天相差不超过 1", max(counts3) - min(counts3) <= 1,
          str(counts3))


def check_no_coord_kept():
    print("\n===== 没坐标的景点不被吞掉 =====")
    day0 = _day(0, CITY[:2])
    day0["attractions"].append({"name": "某未收录景点", "location": {"longitude": 0.0, "latitude": 0.0}})
    days = [day0, _day(1, [])]
    regroup_days(days, CLUSTER_KM, must_names=[])
    names = [a["name"] for d in days for a in d["attractions"]]
    check("没坐标的景点仍留在行程里（排程时会报缺坐标）", "某未收录景点" in names, str(names))


def main():
    check_clustering()
    check_regroup_spread()
    check_must_visit_kept()
    check_fewer_clusters_than_days()
    check_no_coord_kept()
    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
