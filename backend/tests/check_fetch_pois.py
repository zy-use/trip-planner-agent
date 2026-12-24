"""POI 拉取的纯逻辑自检 —— 不联网（只测过滤/去重/排序规则）

联网那部分（fetch_keyword）不在这里测：它依赖高德配额和网络，
用真实数据跑 --dry-run 更有意义。这里锁住的是"规则"，改规则要能立刻看出来。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.rag.fetch_pois import (          # noqa: E402
    base_name,
    collapse_subnames,
    dedupe,
    keep_poi,
    normalize,
    rank,
)

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def main():
    print("\n===== 分类过滤 =====")
    check("公园保留", keep_poi({"name": "交子公园", "type": "风景名胜;公园广场;公园"}))
    check("博物馆保留", keep_poi({"name": "成都博物馆", "type": "科教文化服务;博物馆;博物馆"}))
    check("写字楼剔除", not keep_poi({"name": "金融城双子塔", "type": "商务住宅;楼宇;商务写字楼"}))
    check("停车场剔除", not keep_poi({"name": "某停车场", "type": "交通设施服务;停车场"}))
    # 回归：锦里带餐饮分类（景区里有餐厅），早期版本整串匹配"餐饮"把它误杀
    check("景区带餐饮分类仍保留（锦里）",
          keep_poi({"name": "锦里古街",
                    "type": "风景名胜;风景名胜;国家级景点|餐饮服务;快餐厅;快餐厅"}))
    check("纯餐厅剔除", not keep_poi({"name": "陈麻婆豆腐", "type": "餐饮服务;中餐厅"}))

    print("\n===== 名称规则 =====")
    check("分堂剔除", not keep_poi({"name": "杜甫草堂-仰止堂", "type": "风景名胜;风景名胜"}))
    check("括号剔除", not keep_poi({"name": "某景区(东门)", "type": "风景名胜;风景名胜"}))

    print("\n===== 主体去重 =====")
    check("去掉东区/西区", base_name("桂溪生态公园东区") == "桂溪生态公园"
          and base_name("桂溪生态公园西区") == "桂溪生态公园")
    check("去掉停车场", base_name("人民公园停车场") == "人民公园")

    pois = [
        {"name": "桂溪生态公园"},
        {"name": "桂溪生态公园东区"},
        {"name": "人民公园"},
        {"name": "人民公园停车场"},
    ]
    names = [p["name"] for p in dedupe(pois)]
    check("同主体只留一条", names == ["桂溪生态公园", "人民公园"], str(names))

    print("\n===== 子条目折叠 =====")
    subs = [
        {"name": "成都武侯祠博物馆"},
        {"name": "成都武侯祠博物馆文物区"},
        {"name": "成都博物馆"},
        {"name": "成都博物馆C区"},
    ]
    kept = [p["name"] for p in collapse_subnames(subs)]
    check("子条目被折叠", kept == ["成都博物馆", "成都武侯祠博物馆"], str(kept))

    print("\n===== 主景点优先 =====")
    ranked = rank([
        {"name": "某社区公园", "type": "风景名胜;公园广场;公园"},
        {"name": "成都武侯祠博物馆", "type": "科教文化服务;博物馆;博物馆"},
        {"name": "某古镇", "type": "风景名胜;风景名胜;国家级景点"},
    ])
    check("国家级/博物馆排前面",
          [p["name"] for p in ranked][:2] == ["成都武侯祠博物馆", "某古镇"],
          str([p["name"] for p in ranked]))

    print("\n===== 归一化 =====")
    n = normalize({"name": " 武侯祠 ", "type": "风景名胜", "address": "某路1号",
                   "location": "104.0475,30.6455"}, "景点")
    check("拆出经纬度", n["lng"] == 104.0475 and n["lat"] == 30.6455, str(n))
    check("名字去空格", n["name"] == "武侯祠")
    n2 = normalize({"name": "x", "location": "坏数据"}, "景点")
    check("坐标异常不崩", n2["lng"] is None and n2["lat"] is None)

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
