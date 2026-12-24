"""骨架卡生成器自检 —— 纯本地，不联网

要验证：
  1. 渲染出来的卡能被 parse_card 读回（字段没丢）；
  2. **事实字段留空**：骨架卡绝不能参与门票/开放时间的合并（否则就成了编数据）；
  3. 同名 POI 去重；已存在的卡不被覆盖（否则人工补的事实会被冲掉）；
  4. 通用建议按 POI 类型给；
  5. coverage 能把"还差哪些卡"列成清单。
"""
import os
import shutil
import sys
from datetime import date
from pathlib import Path

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.rag.cards import parse_card                        # noqa: E402
from app.rag.generate import (                              # noqa: E402
    advice_for,
    card_markdown,
    coverage,
    write_cards,
)
from app.rag.index import KnowledgeBase                     # noqa: E402

CASES = []

POIS = [
    {"name": "成都博物馆", "type": "科教文化服务;博物馆", "address": "天府广场西侧"},
    {"name": "人民公园", "type": "风景名胜;公园", "address": "少城路12号"},
    {"name": "成都博物馆", "type": "科教文化服务;博物馆", "address": "重复条目"},
    {"name": "", "type": "景点"},
]


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def main():
    print("\n===== 渲染 -> 解析 往返 =====")
    text = card_markdown(POIS[0], "成都", today=date(2026, 12, 24))
    card = parse_card(text)
    meta = card["meta"]
    check("城市/名称/类型都对", meta["city"] == "成都" and meta["name"] == "成都博物馆"
          and meta["type"] == "博物馆", str(meta))
    check("标记为 skeleton", meta.get("status") == "skeleton")
    check("事实字段为空（绝不能猜）",
          not (meta.get("ticket") or "").strip()
          and not (meta.get("open_time") or "").strip()
          and not (meta.get("closed") or "").strip())
    check("正文里有地址", "天府广场西侧" in card["body"], card["body"])

    print("\n===== 通用建议按类型给 =====")
    check("博物馆 -> 提示周一闭馆",
          any("周一" in line for line in advice_for("科教文化服务;博物馆")))
    check("公园 -> 提示看天气",
          any("天气" in line for line in advice_for("风景名胜;公园")))
    check("认不出来 -> 给'未收录'的诚实说法",
          "未收录" in advice_for("").pop())

    print("\n===== 写入：去重 + 不覆盖 =====")
    # 沙箱里系统临时目录不可写，用工作区内的临时目录
    tmp = Path(BASE) / ".tmp_kb_test"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        out = tmp / "成都"
        r1 = write_cards(POIS, "成都", out_dir=out)
        check("同名只写一次，空名跳过", r1["written"] == 2 and r1["skipped"] == 2, str(r1))
        check("文件确实落盘", len(list(out.glob("*.md"))) == 2)

        # 模拟人工补过事实，再跑一次生成器：不能被覆盖
        target = out / "成都博物馆.md"
        target.write_text(target.read_text(encoding="utf-8").replace(
            "ticket:", "ticket: 免费"), encoding="utf-8")
        r2 = write_cards(POIS, "成都", out_dir=out)
        check("已存在的卡不覆盖", r2["written"] == 0 and r2["skipped"] == 4, str(r2))
        check("人工补的事实还在", "ticket: 免费" in target.read_text(encoding="utf-8"))

        print("\n===== 骨架卡不参与事实合并 =====")
        kb = KnowledgeBase(directory=out)
        # 成都博物馆被别人手工补了 ticket，因此它能取到事实；
        # 人民公园还是骨架 -> 必须返回 None（走高德）
        check("已填事实的卡能取到", kb.fact_for("成都博物馆", "成都") is not None)
        check("骨架卡返回 None（事实仍走高德）",
              kb.fact_for("人民公园", "成都") is None)

        print("\n===== 覆盖度报告 =====")
        rep = coverage("成都", directory=out)
        check("统计到 2 张卡", rep["total"] == 2, str(rep))
        check("1 张已填 / 1 张骨架", rep["filled"] == 1 and rep["skeleton"] == 1, str(rep))
        check("待补清单点名了骨架卡", rep["missing"] == ["人民公园"], str(rep["missing"]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
