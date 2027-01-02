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
    # Popular Shanghai / Shenzhen ETFs (3-decimal pricing)
    ("588710", "科创半导体设备ETF", "SH", "ETF-科创半导体"),
    ("588000", "科创50ETF", "SH", "ETF-科创宽基"),
    ("588200", "科创芯片ETF", "SH", "ETF-科创芯片"),
    ("588080", "科创板50ETF", "SH", "ETF-科创宽基"),
    ("510300", "沪深300ETF", "SH", "ETF-宽基"),
    ("510050", "上证50ETF", "SH", "ETF-宽基"),
    ("510500", "中证500ETF", "SH", "ETF-宽基"),
    ("512100", "中证1000ETF", "SH", "ETF-宽基"),
    ("512480", "半导体ETF", "SH", "ETF-半导体"),
    ("512880", "证券ETF", "SH", "ETF-证券"),
    ("512010", "医药ETF", "SH", "ETF-医药"),
    ("515030", "新能源车ETF", "SH", "ETF-新能源"),
    ("515880", "通信ETF", "SH", "ETF-通信"),
    ("560010", "中证1000ETF指数", "SH", "ETF-宽基"),
    ("159915", "创业板ETF", "SZ", "ETF-创业板"),
    ("159995", "芯片ETF", "SZ", "ETF-半导体"),
    ("159819", "人工智能ETF", "SZ", "ETF-人工智能"),
    ("159949", "创业板50ETF", "SZ", "ETF-创业板"),
    ("159928", "消费ETF", "SZ", "ETF-大消费"),
]

SEED_MAP: dict[str, tuple[str, str, str]] = {
    sym: (name, mkt, ind) for sym, name, mkt, ind in SEED_STOCKS
}

VALID_CN_PREFIXES = (
    # SH equities
    "600", "601", "603", "605", "688", "689",
    # SH ETFs & LOFs
    "501", "502", "506", "510", "511", "512", "513", "515", "516", "517", "518",
    "560", "561", "562", "563", "588", "589",
    # SZ equities
    "000", "001", "002", "003", "300", "301",
    # SZ ETFs & LOFs
    "159", "150", "160", "161", "162", "163", "164", "165", "166", "167", "168", "169",
    # BJ equities
    "430", "830", "831", "832", "833", "834", "835", "836", "837", "838", "839",
    "870", "871", "872", "873", "920",
)


def is_etf_symbol(symbol: str) -> bool:
    """Return True if a 6-digit code is a Shanghai/Shenzhen exchange-traded fund (ETF/LOF)."""
    s = symbol.strip()
    return len(s) == 6 and s.isdigit() and s.startswith(("50", "51", "56", "58", "15", "16"))


def asset_type_for_symbol(symbol: str) -> str:
    return "etf" if is_etf_symbol(symbol) else "stock"


def price_precision_for_symbol(symbol: str) -> int:
    """ETFs trade at 0.001 RMB ticks (3 decimals); A-share equities trade at 0.01 RMB (2 decimals)."""
    return 3 if is_etf_symbol(symbol) else 2


def is_valid_cn_security_code(symbol: str) -> bool:
    s = symbol.strip()
    return len(s) == 6 and s.isdigit() and s.startswith(VALID_CN_PREFIXES)


def infer_market(symbol: str) -> str:
    """Infer exchange market (SH/SZ/BJ) for A-share equities and ETFs."""
    s = symbol.strip()
    if s.startswith(("4", "8", "92")):
        return "BJ"
    if s.startswith(("5", "6", "9")):
        return "SH"
    return "SZ"


def is_new_stock_name(name: str = "") -> bool:
    """Return True if stock name indicates IPO first-5-day no-price-limit prefix (N/C)."""
    cleaned = (name or "").strip().upper()
    if len(cleaned) >= 2 and cleaned[0] in ("N", "C") and not cleaned.startswith(("ST", "*ST")):
        # Avoid matching ordinary English tickers; A-share N/C prefix is followed by Chinese/letter name
        second = cleaned[1]
        if ord(second) > 127 or second in ("*",):
            return True
    return False


def limit_pct_for_symbol(symbol: str, name: str = "") -> float:
    """Return daily price limit percentage (5, 10, 20, or 30) for an A-share equity or ETF."""
    upper_name = (name or "").upper()
    if "ST" in upper_name:
        return 5.0
    s = symbol.strip()
    if s.startswith(("300", "301", "688", "689", "588", "589")):
        return 20.0
    if is_etf_symbol(s) and any(k in (name or "") for k in ("科创", "创业", "双创")):
        return 20.0
    if s.startswith(("4", "8", "92")):
        return 30.0
    return 10.0


def compute_limit_prices(
    symbol: str,
    pre_close: float,
    name: str = "",
    is_new_stock: bool = False,
) -> tuple[float | None, float | None]:
    """Compute exact exchange limit-up and limit-down prices rounded to symbol tick precision.

    Returns `(None, None)` for IPO first-5-day unlimited stocks or invalid pre_close.
    """
    if pre_close <= 0 or is_new_stock or is_new_stock_name(name):
        return None, None
    prec = price_precision_for_symbol(symbol)
    limit_pct = limit_pct_for_symbol(symbol, name)
    up_price = round(pre_close * (1.0 + limit_pct / 100.0), prec)
    down_price = round(pre_close * (1.0 - limit_pct / 100.0), prec)
    return up_price, down_price


def evaluate_limit_flags(
    symbol: str,
    open_p: float,
    high_p: float,
    low_p: float,
    close_p: float,
    pre_close: float,
    name: str = "",
    is_new_stock: bool = False,
) -> dict[str, bool]:
    """Evaluate limit-up, limit-down, broken-board, and one-word-board flags accurately."""
    up_price, down_price = compute_limit_prices(symbol, pre_close, name=name, is_new_stock=is_new_stock)
    if up_price is None or down_price is None:
        return {
            "is_limit_up": False,
            "is_limit_down": False,
            "is_broken_board": False,
            "is_one_word_board": False,
        }
    prec = price_precision_for_symbol(symbol)
    eps = 0.0005 if prec == 3 else 0.005
    is_lu = close_p >= up_price - eps
    is_ld = close_p <= down_price + eps
    is_broken = (high_p >= up_price - eps) and (not is_lu)
    is_one_word = is_lu and abs(open_p - close_p) <= eps and abs(high_p - low_p) <= eps
    return {
        "is_limit_up": is_lu,
        "is_limit_down": is_ld,
        "is_broken_board": is_broken,
        "is_one_word_board": is_one_word,
    }


def enrich_stock_info(info: dict) -> dict:
    sym = str(info["symbol"]).strip()
    name = str(info.get("name") or sym).strip()
    mkt = str(info.get("market") or infer_market(sym)).strip()
    return {
        "symbol": sym,
        "name": name,
        "market": mkt,
        "industry": str(info.get("industry") or ""),
        "asset_type": asset_type_for_symbol(sym),
        "price_precision": price_precision_for_symbol(sym),
        "limit_pct": limit_pct_for_symbol(sym, name),
    }


_SEEDED_BIND_KEYS: dict[int, int] = {}


def ensure_stock_directory_seeded(db: Session) -> int:
    """Seed stock_directory with curated A-share stocks & ETFs without overwriting live names."""
    bind = db.get_bind()
    bind_id = id(bind)
    cached_count = _SEEDED_BIND_KEYS.get(bind_id)
    if cached_count is not None:
        return cached_count

    count = db.scalar(select(func.count()).select_from(StockDirectory)) or 0
    has_etf_seed = db.get(StockDirectory, "588710") is not None
    if count >= len(SEED_STOCKS) and has_etf_seed:
        if len(_SEEDED_BIND_KEYS) > 32:
            _SEEDED_BIND_KEYS.clear()
        _SEEDED_BIND_KEYS[bind_id] = count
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
        do_nothing=True,
    )
    db.commit()
    final_count = db.scalar(select(func.count()).select_from(StockDirectory)) or len(rows)
    if len(_SEEDED_BIND_KEYS) > 32:
        _SEEDED_BIND_KEYS.clear()
    _SEEDED_BIND_KEYS[bind_id] = final_count
    return final_count


def upsert_stock_directory_entry(
    db: Session,
    symbol: str,
    name: str,
    market: str | None = None,
    industry: str = "",
) -> dict:
    """Persist a live-resolved stock/ETF name into stock_directory and backfill placeholder watchlist names."""
    from app.db.models import Watchlist

    sym = symbol.strip()
    clean_name = (name or "").strip()
    mkt = (market or infer_market(sym)).strip().upper()
    if not clean_name or clean_name == sym:
        return enrich_stock_info({"symbol": sym, "name": sym, "market": mkt, "industry": industry})

    now = now_shanghai()
    existing = db.get(StockDirectory, sym)
    eff_industry = industry or (existing.industry if existing else ("ETF基金" if is_etf_symbol(sym) else ""))
    upsert_rows(
        db,
        StockDirectory,
        [
            {
                "symbol": sym,
                "name": clean_name[:64],
                "market": mkt[:8],
                "industry": eff_industry[:64],
                "updated_at": now,
            }
        ],
        index_elements=["symbol"],
        update_columns=["name", "market", "industry", "updated_at"],
    )
    # Also fix any Watchlist row that previously saved raw code as placeholder name or wrong market
    wl = db.scalar(select(Watchlist).where(Watchlist.symbol == sym))
    if wl and (wl.name == sym or wl.market != mkt):
        wl.name = clean_name[:64]
        wl.market = mkt[:8]
        wl.updated_at = now
    db.commit()
    return enrich_stock_info({"symbol": sym, "name": clean_name, "market": mkt, "industry": eff_industry})


def lookup_stock(db: Session, symbol: str) -> dict | None:
    sym = symbol.strip()
    row = db.get(StockDirectory, sym)
    if row:
        return enrich_stock_info(
            {
                "symbol": row.symbol,
                "name": row.name,
                "market": row.market,
                "industry": row.industry,
            }
        )
    if sym in SEED_MAP:
        name, mkt, ind = SEED_MAP[sym]
        return enrich_stock_info({"symbol": sym, "name": name, "market": mkt, "industry": ind})
    return None


def lookup_by_name(db: Session, name: str) -> dict | None:
    cleaned = name.strip()
    if not cleaned:
        return None
    row = db.scalar(select(StockDirectory).where(StockDirectory.name == cleaned))
    if row:
        return enrich_stock_info(
            {
                "symbol": row.symbol,
                "name": row.name,
                "market": row.market,
                "industry": row.industry,
            }
        )
    for sym, nm, mkt, ind in SEED_STOCKS:
        if nm == cleaned:
            return enrich_stock_info({"symbol": sym, "name": nm, "market": mkt, "industry": ind})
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
        enrich_stock_info(
            {
                "symbol": r.symbol,
                "name": r.name,
                "market": r.market,
                "industry": r.industry,
            }
        )
        for r in rows
    ]
