"""知识卡片（Knowledge Card）—— 知识库的最小单位

为什么不用"把攻略 PDF 切块"：
  切块（chunk）是按字数切的，一句话可能被切成两半；而旅游问题通常正好对应
  "一个地方"（武侯祠要不要预约），所以**一景点一卡**比固定切块命中率高得多，
  而且卡片可以人工维护、可以 diff、可以标注来源。

卡片格式（Markdown + 极简 front matter，不引入 yaml 依赖）：

    ---
    city: 成都
    name: 武侯祠
    type: 景点
    tags: 三国,祠庙,预约
    updated: 2026-12-01
    source: 景区官网与公开资料（示例）
    ---
    # 武侯祠
    - 建议时长：2 小时
    ...

硬规矩：**卡片里不写价格、不写营业时间、不写坐标**。
  这三类事实以高德为准（我们已经有权威来源）。卡片写了只会和高德打架，
  用户看到两个数字就都不信了。卡片只回答"怎么玩、注意什么"。
"""
import re
from pathlib import Path
from typing import Dict, List

META_FIELDS = ("city", "name", "type", "tags", "updated", "source",
               # 事实字段：高德缺失时兜底，也可用来交叉校验
               "ticket", "open_time", "closed",
               # skeleton=骨架卡（事实待补）；filled=已填事实
               "status",
               # national=全国通用（不属于任何城市）；city=城市卡；poi=单点卡
               "scope",
               # 高德评分，用来判断"热门"，也方便问答时提一句口碑
               "rating",
               # 票价的口径/来源（"官网 50" "街区免费，院落联票40"），便于核对
               "price_note")

# 通用卡放在这个目录下，不参与"按城市过滤"
SHARED_DIR = "_shared"

# 这些文件是"给人看的目录/说明"，不是知识卡：
# 不排除的话，INDEX.md 会被当成一张巨型卡片索引进去，污染检索（实测踩到过）
SKIP_FILES = {"index.md", "readme.md"}

CARD_DIR = Path(__file__).resolve().parents[2] / "data" / "kb"

_FRONT_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _parse_meta(block: str) -> Dict[str, str]:
    meta: Dict[str, str] = {}
    for line in block.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        if key in META_FIELDS:
            meta[key] = value.strip()
    return meta


def parse_card(text: str, path: str = "") -> Dict:
    """把一张卡的 Markdown 解析成 {"meta": {...}, "body": "...", "path": ...}"""
    # 去掉 BOM：Windows 记事本 / PowerShell 的 UTF8 默认会写 BOM，
    # 带 BOM 时 ^--- 匹配不上，整张卡的 front matter 会被当成正文（名字变空）
    text = (text or "").lstrip("\ufeff")
    m = _FRONT_RE.match(text or "")
    meta, body = {}, text or ""
    if m:
        meta = _parse_meta(m.group(1))
        body = text[m.end():]
    body = body.strip()
    # 正文里的一级标题如果和 name 重复，从检索文本里去掉，避免"武侯祠"出现两次影响打分
    return {"meta": meta, "body": body, "path": path}


def load_cards(directory: Path = None) -> List[Dict]:
    """递归读取目录下所有 .md 卡片"""
    directory = Path(directory or CARD_DIR)
    if not directory.exists():
        return []
    cards: List[Dict] = []
    for path in sorted(directory.rglob("*.md")):
        if path.name.lower() in SKIP_FILES or path.name.startswith("_"):
            continue
        try:
            # utf-8-sig：自动吃掉 BOM（用户用记事本/Excel 导出时常带）
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        card = parse_card(text, str(path))
        if not card["body"]:
            continue
        # 目录名兜底城市名（data/kb/chengdu/xxx.md 没写 city 时也能过滤）
        meta = card["meta"]
        if path.parent.name == SHARED_DIR:
            meta["scope"] = "national"
            meta.pop("city", None)          # 通用卡不属于任何城市
        else:
            meta.setdefault("city", path.parent.name)
            meta.setdefault("scope", "city")
        cards.append(card)
    return cards


def card_text(card: Dict) -> str:
    """拼出用于检索的文本：名称 + 标签 + 正文（名称重复一次以加权）"""
    meta = card.get("meta") or {}
    tags = meta.get("tags", "").replace(",", " ")
    # 标签重复一次 = 给"意图词"加权（下雨/雨天/亲子/行程节奏这类词通常写在 tags 里）
    # 名称重复一次 = 让"问的就是这个点"压过"正文里顺带提到"
    parts = [meta.get("name", ""), meta.get("type", ""),
             tags, tags,
             meta.get("name", ""),            # 名称再出现一次 = 加权重
             card.get("body", "")]
    return "\n".join(p for p in parts if p)


def title_text(card: Dict) -> str:
    """字段一：名称 + 类型 + 标签（"这张卡讲的是什么"）

    单独建索引的理由：正文里顺带提到一个词，和"这张卡就是讲这个"，
    权重必须不同。否则"下雨了怎么办"会被一张只在正文提了句"下雨天"的
    景点卡抢走（语料越多越明显）。
    """
    meta = card.get("meta") or {}
    tags = meta.get("tags", "").replace(",", " ")
    parts = [meta.get("name", ""), meta.get("name", ""),
             meta.get("type", ""), tags, tags]
    return "\n".join(p for p in parts if p)


def body_text(card: Dict) -> str:
    """字段二：正文。权重比标题低（见 index.BODY_WEIGHT）"""
    return card.get("body", "") or ""
