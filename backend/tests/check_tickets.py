"""门票清单导出/导入自检 —— 不联网

要验证：
  1. 导出：表头正确、按评分排序、带 BOM（Excel 不乱码）；
  2. 导入：只填有值的行、空行跳过；
  3. 不覆盖已有人工票价（除非 force）；
  4. 填了票价后状态变 filled（后续自动补齐不再动它）；
  5. 找不到卡片的名字会被报告，而不是静默丢掉。
"""
import csv
import os
import shutil
import sys
from pathlib import Path

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.rag.cards import load_cards                    # noqa: E402
from app.rag.tickets import export_city, import_city    # noqa: E402

CASES = []

CARD_TMPL = """---
scope: poi
city: 成都
name: {name}
type: 景点
tags: 测试
updated: 2026-12-01
source: 测试
rating: {rating}
ticket: {ticket}
open_time: 09:00-17:00
closed:
status: {status}
---

# {name}

- 正文不能动
"""


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def main():
    tmp = Path(BASE) / ".tmp_tickets_test"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)

    cards = tmp / "kb" / "成都"
    cards.mkdir(parents=True)
    (cards / "热门景点.md").write_text(
        CARD_TMPL.format(name="热门景点", rating="4.9", ticket="", status="partial"),
        encoding="utf-8")
    (cards / "次热门.md").write_text(
        CARD_TMPL.format(name="次热门", rating="4.2", ticket="", status="partial"),
        encoding="utf-8")
    (cards / "已有票价.md").write_text(
        CARD_TMPL.format(name="已有票价", rating="4.5", ticket="免费", status="filled"),
        encoding="utf-8")

    try:
        print("\n===== 导出 =====")
        csv_path = export_city("成都", cards_dir=cards, out_path=tmp / "成都.csv")
        raw = csv_path.read_bytes()
        check("导出带 BOM（Excel 不乱码）", raw[:3] == b"\xef\xbb\xbf")
        rows = list(csv.DictReader(csv_path.open(encoding="utf-8-sig")))
        check("导出 3 行", len(rows) == 3, str(len(rows)))
        check("按评分降序", [r["名称"] for r in rows] == ["热门景点", "已有票价", "次热门"],
              str([r["名称"] for r in rows]))
        check("表头是中文", list(rows[0].keys())[:5] == ["名称", "城市", "类型", "评分", "票价"],
              str(list(rows[0].keys())))
        check("已有票价被带出来（方便核对）", rows[1]["票价"] == "免费", rows[1]["票价"])

        print("\n===== 导入 =====")
        # 模拟用户填表：热门景点填 50，次热门留空，已有票价试图改成 30，另加一个不存在的名字
        with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["名称", "城市", "类型", "评分", "票价", "闭馆日", "开放时间"])
            writer.writeheader()
            writer.writerows([
                {"名称": "热门景点", "城市": "成都", "类型": "景点", "评分": "4.9",
                 "票价": "50", "闭馆日": "", "开放时间": ""},
                {"名称": "次热门", "城市": "成都", "类型": "景点", "评分": "4.2",
                 "票价": "", "闭馆日": "", "开放时间": ""},
                {"名称": "已有票价", "城市": "成都", "类型": "景点", "评分": "4.5",
                 "票价": "30", "闭馆日": "", "开放时间": ""},
                {"名称": "不存在的景点", "城市": "成都", "类型": "景点", "评分": "",
                 "票价": "10", "闭馆日": "", "开放时间": ""},
            ])

        stats = import_city("成都", csv_path, cards_dir=cards)
        by_name = {c["meta"]["name"]: c["meta"] for c in load_cards(cards)}

        check("只更新了有值的行", stats["updated"] == 1, str(stats))
        check("空行被跳过", stats["skipped_empty"] == 1, str(stats))
        check("找不到的名字被报告", stats["not_found"] == ["不存在的景点"], str(stats["not_found"]))
        check("填进去的票价正确", by_name["热门景点"].get("ticket") == "50",
              by_name["热门景点"].get("ticket"))
        check("填了票价 -> 状态变 filled", by_name["热门景点"].get("status") == "filled",
              by_name["热门景点"].get("status"))
        check("已有人工票价不被覆盖", by_name["已有票价"].get("ticket") == "免费",
              by_name["已有票价"].get("ticket"))
        check("正文没被动", "正文不能动" in (cards / "热门景点.md").read_text(encoding="utf-8"))

        print("\n===== force 覆盖 =====")
        stats = import_city("成都", csv_path, cards_dir=cards, force=True)
        by_name = {c["meta"]["name"]: c["meta"] for c in load_cards(cards)}
        check("--force 时才覆盖", by_name["已有票价"].get("ticket") == "30",
              by_name["已有票价"].get("ticket"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
