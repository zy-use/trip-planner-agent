"""营业时间解析与回写自检 —— 不联网（用真实脏文本当样本）

高德 opentime_week 的文本非常乱（分季节、分星期、带"最晚进入"、节假日例外），
这一层如果解析错，排程会按错误时间安排景点，比"没有数据"更糟。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from pathlib import Path                      # noqa: E402

from app.rag.enrich_facts import (            # noqa: E402
    fill_from_records,
    parse_opentime,
    update_card,
)

CASES = []

# 实测样本：成都博物馆的真实返回
REAL_MUSEUM = (
    "07/04-08/31 周二–周四, 周日 09:00–18:30开放 最晚进入18:00；"
    "07/04-08/31 周五–周六 09:00–20:30开放 最晚进入20:00；"
    "07/04-08/31 周一 全天不开放；"
    "01/01-07/03 周一 全天不开放；09/01-12/31 周一 全天不开放；"
    "01/01-07/03 周二–周四, 周日 09:00–17:00开放 最晚进入16:30；"
    "09/01-12/31 周二–周四, 周日 09:00–17:00开放 最晚进入16:30；"
    "09/01-12/31 周五–周六 09:00–20:30开放；"
    "劳动节,端午节,中秋节,国庆节 09:00–20:30开放 最晚进入20:00"
)


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def main():
    print("\n===== 解析真实脏文本 =====")
    got = parse_opentime(REAL_MUSEUM)
    check("取出保守窗口（最早开门 + 最早关门）",
          got["open_time"] == "09:00-17:00", got["open_time"])
    check("识别周一闭馆", "周一闭馆" in got["closed"], got["closed"])
    check("提到节假日例外", "法定节假日除外" in got["closed"], got["closed"])

    print("\n===== 其他常见写法 =====")
    check("24 小时 -> 全天开放", parse_opentime("24小时开放")["open_time"] == "全天开放")
    check("全天开放字样", parse_opentime("全年 全天开放")["open_time"] == "全天开放")
    check("单一窗口", parse_opentime("09:00–18:00")["open_time"] == "09:00-18:00")
    check("跨零点归一", parse_opentime("18:00-02:00")["open_time"] == "18:00-24:00")
    check("中文破折号也能认", parse_opentime("08:30—17:30")["open_time"] == "08:30-17:30")
    check("空文本返回空", parse_opentime("")["open_time"] == "")
    check("认不出返回空（不硬编）", parse_opentime("需预约")["open_time"] == "")
    check("只识别闭馆日", parse_opentime("周一闭馆")["closed"] == "周一闭馆")

    print("\n===== 回写卡片（只改 front matter） =====")
    tmp = Path(BASE) / ".tmp_facts_test"
    tmp.mkdir(exist_ok=True)
    card = tmp / "测试景点.md"
    card.write_text(
        "---\nscope: poi\ncity: 成都\nname: 测试景点\ntype: 博物馆\n"
        "tags: x\nupdated: 2026-12-01\nsource: 测试\nrating: 4.5\n"
        "ticket:\nopen_time:\nclosed:\nstatus: skeleton\n---\n\n# 测试景点\n\n- 正文不能动\n",
        encoding="utf-8")
    try:
        changed = update_card(card, "09:00-17:00", "周一闭馆")
        text = card.read_text(encoding="utf-8")
        check("确实改了文件", changed)
        check("写入了 open_time", "open_time: 09:00-17:00" in text)
        check("写入了 closed", "closed: 周一闭馆" in text)
        check("状态升级为 partial（有开放时间、没票价）", "status: partial" in text)
        check("正文一字未动", "- 正文不能动" in text)
        check("重复回写不再改动（幂等）", update_card(card, "10:00-18:00", "周二闭馆") is False)
        check("人工填的不会被覆盖", "open_time: 09:00-17:00" in card.read_text(encoding="utf-8"))

        stats = fill_from_records({"测试景点": {"opentime_week": "24小时"}}, tmp)
        check("批量回写：已是全天开放就不再改",
              stats["updated"] == 0, str(stats))

        # 回归：人工填过事实（status=filled）的卡，已有值不能被覆盖；
        # 但空字段可以补（门票是人工填的，不代表闭馆日也有）
        curated = tmp / "人工卡.md"
        curated.write_text(
            "---\nscope: poi\ncity: 成都\nname: 人工卡\ntype: 景点\n"
            "ticket: 50\nopen_time: 08:00-18:00\nclosed:\nstatus: filled\n---\n\n# 人工卡\n",
            encoding="utf-8")
        changed = update_card(curated, "09:00-17:00", "周一闭馆", force=True)
        text = curated.read_text(encoding="utf-8")
        check("人工卡已有值不被覆盖", "open_time: 08:00-18:00" in text)
        check("人工卡的空字段可以补（否则永远补不上闭馆日）",
              "closed: 周一闭馆" in text, text.replace("\n", " ")[:80])
        check("确实发生了改动（补的是空字段）", changed is True)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
