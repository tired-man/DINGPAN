"""A-share stock directory (symbol -> name/market/industry) and board rules."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.models import StockDirectory
from app.db.upsert import upsert_rows
from app.timezone import now_shanghai

# Built-in curated seed of active A-share stocks so offline/Mock mode and
# watchlist sync cross-validation work immediately without external network.
SEED_STOCKS: list[tuple[str, str, str, str]] = [
    ("000001", "平安银行", "SZ", "银行"),
    ("000002", "万科A", "SZ", "房地产"),
    ("000063", "中兴通讯", "SZ", "通信设备"),
    ("000333", "美的集团", "SZ", "白色家电"),
    ("000338", "潍柴动力", "SZ", "汽车零部件"),
    ("000568", "泸州老窖", "SZ", "白酒"),
    ("000625", "长安汽车", "SZ", "汽车整车"),
    ("000651", "格力电器", "SZ", "白色家电"),
    ("000725", "京东方A", "SZ", "光学光电子"),
    ("000858", "五粮液", "SZ", "白酒"),
    ("000977", "浪潮信息", "SZ", "算力服务器"),
    ("002049", "紫光国微", "SZ", "半导体"),
    ("002156", "通富微电", "SZ", "半导体封测"),
    ("002230", "科大讯飞", "SZ", "人工智能"),
    ("002236", "大华股份", "SZ", "计算机设备"),
    ("002261", "拓维信息", "SZ", "鸿蒙算力"),
    ("002371", "北方华创", "SZ", "半导体设备"),
    ("002415", "海康威视", "SZ", "安防视觉"),
    ("002460", "赣锋锂业", "SZ", "能源金属"),
    ("002475", "立讯精密", "SZ", "消费电子"),
    ("002555", "三七互娱", "SZ", "游戏传媒"),
    ("002594", "比亚迪", "SZ", "新能源汽车"),
    ("002714", "牧原股份", "SZ", "养殖业"),
    ("300015", "爱尔眼科", "SZ", "医疗服务"),
    ("300033", "同花顺", "SZ", "金融科技"),
    ("300059", "东方财富", "SZ", "互联网券商"),
    ("300124", "汇川技术", "SZ", "工业自动化"),
    ("300274", "阳光电源", "SZ", "光伏储能"),
    ("300308", "中际旭创", "SZ", "光模块CPO"),
    ("300394", "天孚通信", "SZ", "光模块CPO"),
    ("300418", "昆仑万维", "SZ", "人工智能"),
    ("300476", "胜宏科技", "SZ", "PCB算力"),
    ("300502", "新易盛", "SZ", "光模块CPO"),
    ("300750", "宁德时代", "SZ", "动力电池"),
    ("300760", "迈瑞医疗", "SZ", "医疗器械"),
    ("600000", "浦发银行", "SH", "银行"),
    ("600019", "宝钢股份", "SH", "钢铁"),
    ("600028", "中国石化", "SH", "石油石化"),
    ("600030", "中信证券", "SH", "证券"),
    ("600031", "三一重工", "SH", "工程机械"),
    ("600036", "招商银行", "SH", "银行"),
    ("600048", "保利发展", "SH", "房地产"),
    ("600050", "中国联通", "SH", "通信运营"),
    ("600104", "上汽集团", "SH", "汽车整车"),
    ("600276", "恒瑞医药", "SH", "创新药"),
    ("600309", "万华化学", "SH", "化工"),
    ("600418", "江淮汽车", "SH", "汽车整车"),
    ("600438", "通威股份", "SH", "光伏"),
    ("600519", "贵州茅台", "SH", "白酒"),
    ("600585", "海螺水泥", "SH", "水泥建材"),
    ("600690", "海尔智家", "SH", "白色家电"),
    ("600809", "山西汾酒", "SH", "白酒"),
    ("600887", "伊利股份", "SH", "乳品消费"),
    ("600900", "长江电力", "SH", "水电公用"),
    ("600941", "中国移动", "SH", "通信运营"),
    ("601012", "隆基绿能", "SH", "光伏"),
    ("601088", "中国神华", "SH", "煤炭"),
    ("601127", "赛力斯", "SH", "新能源汽车"),
    ("601138", "工业富联", "SH", "算力硬件"),
    ("601288", "农业银行", "SH", "银行"),
    ("601318", "中国平安", "SH", "保险"),
    ("601398", "工商银行", "SH", "银行"),
    ("601601", "中国太保", "SH", "保险"),
    ("601668", "中国建筑", "SH", "建筑装饰"),
    ("601688", "华泰证券", "SH", "证券"),
    ("601857", "中国石油", "SH", "石油石化"),
    ("601888", "中国中免", "SH", "免税消费"),
    ("601899", "紫金矿业", "SH", "有色金属"),
    ("601919", "中远海控", "SH", "航运港口"),
    ("603019", "中科曙光", "SH", "算力服务器"),
    ("603259", "药明康德", "SH", "CXO医药"),
    ("603288", "海天味业", "SH", "调味品"),
    ("603501", "韦尔股份", "SH", "半导体芯片"),
    ("603986", "兆易创新", "SH", "存储芯片"),
    ("688041", "海光信息", "SH", "国产CPU/GPU"),
    ("688111", "金山办公", "SH", "AI办公软件"),
    ("688256", "寒武纪", "SH", "AI算力芯片"),
    ("688981", "中芯国际", "SH", "晶圆代工"),
    ("835185", "贝特瑞", "BJ", "锂电材料"),
    ("430047", "诺思兰德", "BJ", "生物医药"),
]

SEED_MAP: dict[str, tuple[str, str, str]] = {
    sym: (name, mkt, ind) for sym, name, mkt, ind in SEED_STOCKS
}


def infer_market(symbol: str) -> str:
    s = symbol.strip()
    if s.startswith(("6", "9")):
        return "SH"
    if s.startswith(("4", "8", "92")):
        return "BJ"
    return "SZ"


def limit_pct_for_symbol(symbol: str, name: str = "") -> float:
    """Return daily price limit percentage (5, 10, 20, or 30) for an A-share stock."""
    upper_name = (name or "").upper()
    if "ST" in upper_name:
        return 5.0
    s = symbol.strip()
    if s.startswith(("300", "301", "688", "689")):
        return 20.0
    if s.startswith(("4", "8", "92")):
        return 30.0
    return 10.0


def ensure_stock_directory_seeded(db: Session) -> int:
    """Seed stock_directory with curated A-share stocks if empty."""
    count = db.scalar(select(func.count()).select_from(StockDirectory)) or 0
    if count >= len(SEED_STOCKS):
        return count
    now = now_shanghai()
    rows = [
        {
            "symbol": sym,
            "name": name,
            "market": mkt,
            "industry": ind,
            "updated_at": now,
        }
        for sym, name, mkt, ind in SEED_STOCKS
    ]
    upsert_rows(
        db,
        StockDirectory,
        rows,
        index_elements=["symbol"],
        update_columns=["name", "market", "industry", "updated_at"],
    )
    db.commit()
    return db.scalar(select(func.count()).select_from(StockDirectory)) or len(rows)


def lookup_stock(db: Session, symbol: str) -> dict | None:
    sym = symbol.strip()
    row = db.get(StockDirectory, sym)
    if row:
        return {
            "symbol": row.symbol,
            "name": row.name,
            "market": row.market,
            "industry": row.industry,
        }
    if sym in SEED_MAP:
        name, mkt, ind = SEED_MAP[sym]
        return {"symbol": sym, "name": name, "market": mkt, "industry": ind}
    return None


def lookup_by_name(db: Session, name: str) -> dict | None:
    cleaned = name.strip()
    if not cleaned:
        return None
    row = db.scalar(select(StockDirectory).where(StockDirectory.name == cleaned))
    if row:
        return {
            "symbol": row.symbol,
            "name": row.name,
            "market": row.market,
            "industry": row.industry,
        }
    for sym, nm, mkt, ind in SEED_STOCKS:
        if nm == cleaned:
            return {"symbol": sym, "name": nm, "market": mkt, "industry": ind}
    return None


def search_stocks(db: Session, query: str, limit: int = 20) -> list[dict]:
    ensure_stock_directory_seeded(db)
    q = query.strip()
    if not q:
        stmt = select(StockDirectory).order_by(StockDirectory.symbol.asc()).limit(limit)
    else:
        pattern = f"%{q}%"
        stmt = (
            select(StockDirectory)
            .where(
                or_(
                    StockDirectory.symbol.like(pattern),
                    StockDirectory.name.like(pattern),
                    StockDirectory.industry.like(pattern),
                )
            )
            .order_by(StockDirectory.symbol.asc())
            .limit(limit)
        )
    rows = db.scalars(stmt).all()
    return [
        {
            "symbol": r.symbol,
            "name": r.name,
            "market": r.market,
            "industry": r.industry,
        }
        for r in rows
    ]
