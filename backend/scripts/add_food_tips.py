"""给热门景点补"附近吃什么"，并给城市卡加"吃什么"一节

为什么不用单独的餐厅卡：
  餐厅会倒闭、换址、换招牌菜，卡片写完半年就过期；而"这片区域有什么类型的小吃、
  哪条街偏游客价"这类信息能放好几年。所以只写**品类/方向/避坑**，不写店名。

幂等：卡片里已有"附近吃什么"就跳过；城市卡已有"## 吃什么"就跳过。
"""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from app.rag.cards import CARD_DIR, load_cards   # noqa: E402
from app.rag.enrich_facts import FRONT_RE        # noqa: E402

NEARBY = {
    "武侯祠": "锦里一带小吃集中（三大炮、糖油果子），偏游客价；想吃实在的往武侯祠大街北侧居民区走。",
    "锦里": "街内小吃偏游客价，先看价再点；出街往武侯祠大街北侧走两条街，价格差一半。",
    "宽窄巷子景区": "主街餐饮贵；步行约 10 分钟到奎星楼街，本地小吃和川菜更集中、更实在。",
    "人民公园": "园内鹤鸣茶社可喝茶配小吃；周边小南街、祠堂街一带小馆子多。",
    "天府广场": "地下与周边商场餐饮方便，适合赶时间；想吃本地味往春熙路背后的巷子走。",
    "春熙路步行街": "商场餐饮多但排队久；想吃本地味往暑袜街、华兴街一带钻。",
    "大慈寺": "寺内素斋清淡；太古里餐饮偏贵，往东大街方向更实在。",
    "文殊院": "院内香园素斋便宜好吃；周边文殊坊小吃集中。",
    "青羊宫": "周边小馆子多；往一环路西二段、蜀锦织绣博物馆一带走。",
    "成都杜甫草堂博物馆": "浣花溪一带偏贵；往青华路、草堂北路居民区更实在。",
    "四川博物院": "浣花溪周边餐饮少，建议看完去杜甫草堂或青羊宫一带吃。",
    "成都博物馆": "天府广场地下商业餐饮方便；想吃好往人民公园方向走。",
    "金沙遗址博物馆(暂停开放)": "周边餐饮较少，建议回市区或去金沙遗址路一带。",
    "都江堰景区": "景区内贵；出景区到灌县古城/南桥一带吃，选择多、价格正常。",
    "灌县古城": "老街小吃集中（葱葱卷、豆花）；晚上南桥边餐馆多。",
    "南桥": "桥头一带餐馆密集，适合看完景区直接吃饭。",
    "青城山景区": "山上餐饮少且贵，建议山下或都江堰市区吃。",
    "街子古镇": "汤麻饼、醪糟是本地特色；镇口农家菜实惠。",
    "洛带古镇": "伤心凉粉、油烫鹅是招牌，老街中段更集中。",
    "黄龙溪古镇": "河边餐馆多、主打河鲜；周末排队，避开饭点高峰。",
    "元通古镇": "江边茶馆配小菜，镇上有本地糕点。",
    "安仁古镇": "公馆菜偏贵，镇口小馆更实在。",
    "四川建川博物馆聚落": "园区内餐饮少，建议在安仁镇上吃。",
    "西岭雪山风景名胜区": "山上餐饮贵，自带干粮；山下花水湾有餐馆。",
    "东郊记忆": "园区内咖啡/简餐偏贵；往建设路小吃街走更实在。",
    "成都自然博物馆": "周边餐饮少，建议回市区或去东郊记忆一带。",
    "昭觉寺": "寺内素斋；周边川陕路一带小馆子多。",
    "宝光桂湖文化旅游区宝光寺": "寺内素斋口碑好；新都城区餐饮便宜。",
    "望丛祠": "周边餐饮少，建议回郫都城区吃。",
    "望江楼公园": "公园旁川大南门一带小吃密集，性价比高。",
    "石经寺": "山上餐饮少，建议下山到洛带或龙泉驿城区。",
    "大源中央公园": "高新区商场餐饮多但偏贵。",
    "交子公园": "周边商场餐饮多、价格偏高；适合看夜景时顺便吃。",
    "双子塔夜景打卡点": "附近是商务区，餐饮偏贵；往居民区方向走更实在。",
    "安顺廊桥": "桥边餐厅偏贵；往镗钯街、香香巷一带走更实在。",
    "天府芙蓉园": "园区餐饮少，建议回市区吃。",
}

CITY_SECTION = """## 吃什么

- **火锅**：本地人吃牛油老火锅，锅底越煮越辣；怕辣先点微辣或鸳鸯锅，油碟配蒜泥香油。
- **串串香**：按签计价，最后数签结账；别一次拿太多，煮久了口感差。
- **川菜**：麻婆豆腐、回锅肉、宫保鸡丁、夫妻肺片是基础款；居民区小馆比景区店实在。
- **小吃**：三大炮、糖油果子、钵钵鸡、甜水面、冰粉、蛋烘糕；锦里/宽窄巷子偏游客价。
- **兔头/冷淡杯**：本地夜宵代表，接受度看个人。
- **避坑**：景区主街价格普遍高一倍；走两条街进居民区，同款便宜很多；点菜前问清单价。

"""


def apply_nearby(city: str = "成都") -> dict:
    directory = CARD_DIR / city
    cards = {((c.get("meta") or {}).get("name") or "").strip(): c
             for c in load_cards(directory)}
    added, skipped, missing = [], [], []
    for name, tip in NEARBY.items():
        card = cards.get(name)
        if not card:
            missing.append(name)
            continue
        path = Path(card["path"])
        text = path.read_text(encoding="utf-8-sig")
        if "附近吃什么" in text:
            skipped.append(name)
            continue
        path.write_text(text.rstrip() + f"\n- **附近吃什么**：{tip}\n", encoding="utf-8")
        added.append(name)
    return {"added": added, "skipped": skipped, "missing": missing}


def apply_city_section(city: str = "成都") -> bool:
    """城市卡插入「吃什么」一节（放在「适合人群」之前，读起来顺）"""
    path = CARD_DIR / city / f"{city}交通与出行建议.md"
    if not path.exists():
        return False
    text = path.read_text(encoding="utf-8-sig")
    if "## 吃什么" in text:
        return False
    marker = "## 适合人群"
    if marker not in text:
        text = text.rstrip() + "\n\n" + CITY_SECTION
    else:
        text = text.replace(marker, CITY_SECTION + marker, 1)
    path.write_text(text, encoding="utf-8")
    return True


def main() -> int:
    result = apply_nearby()
    changed = apply_city_section()
    print(f"景点卡补「附近吃什么」：新增 {len(result['added'])}，已存在 {len(result['skipped'])}")
    if result["missing"]:
        print(f"  没找到卡片：{'、'.join(result['missing'])}")
    print(f"城市卡「吃什么」一节：{'已插入' if changed else '已存在，跳过'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
