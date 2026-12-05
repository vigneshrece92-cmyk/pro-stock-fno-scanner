"""
NSE Market Lab Engine (1:1 Pure Python Backend for heysanjeevv/market-lab UI)
Powers:
  1. Smart Money Live Canvas (3 Index Ladder Cards, 17 Sector Breadth Chips, 218 Move-Since-Open Paths, Waterfall & Tiles)
  2. Lightweight Charts SMC + Swing Overlay Engine (BOS/CHoCH markers, OB boxes, FVG zones, PDH/PDL, VWAP, TODAY events)
  3. Granular NSE Sector Alpha Map (1D / 1W / 1M Sector vs Nifty + Click-to-Drilldown)
  4. Swing Lab & 2Y Strategy Backtester (Setup Ready state, BUY/SL/3R boxes, R-multiples, historical trade log)
  5. Plain-Language Company Research Note + SWOT
"""

import concurrent.futures
import datetime
import time
import urllib.parse
from typing import Any, Dict, List, Optional
import requests
from requests.adapters import HTTPAdapter

# =====================================================================
# 1. GRANULAR NSE TRADING SECTOR TAXONOMY
# =====================================================================
INSURANCE_SYMS = {"SBILIFE", "HDFCLIFE", "ICICIPRULI", "ICICIGI", "LICI", "POLICYBZR", "NIACL", "GICRE", "STARHEALTH"}
CAP_MKTS_SYMS = {"BSE", "MCX", "CDSL", "CAMS", "ANGELONE", "KFINTECH", "NUVAMA", "360ONE", "HDFCAMC", "NAM-INDIA", "MOTILALOFS", "IIFL"}
PSU_BANK_SYMS = {"SBIN", "BANKBARODA", "PNB", "CANBK", "UNIONBANK", "INDIANB", "BANKINDIA"}
DEFENCE_SYMS = {"HAL", "BEL", "BDL", "MAZDOCK", "SOLARINDS", "TIINDIA", "BHEL", "BHARATFORG"}
NEW_AGE_SYMS = {"ETERNAL", "ZOMATO", "PAYTM", "NYKAA", "NAUKRI", "SWIGGY", "IRCTC"}
LOGISTICS_SYMS = {"DELHIVERY", "CONCOR", "ADANIPORTS", "GMRAIRPORT", "INDIGO", "JSWINFRA", "GPPL"}
TELECOM_SYMS = {"BHARTIARTL", "IDEA", "INDUSTOWER", "TATACOMM", "HFCL"}
PHARMA_SYMS = {"SUNPHARMA", "CIPLA", "DRREDDY", "DIVISLAB", "LUPIN", "AUROPHARMA", "ZYDUSLIFE", "ALKEM", "TORNTPHARM", "BIOCON", "GLENMARK", "LAURUSLABS", "MANKIND", "SYNGENE", "PPLPHARMA"}
BANK_SYMS = {"HDFCBANK", "ICICIBANK", "AXISBANK", "KOTAKBANK", "INDUSINDBK", "FEDERALBNK", "IDFCFIRSTB", "BANDHANBNK", "AUBANK", "RBLBANK", "YESBANK"}
CEMENT_SYMS = {"ULTRACEMCO", "AMBUJACEM", "SHREECEM", "DALBHARAT", "ACC", "GRASIM"}
REALTY_SYMS = {"DLF", "GODREJPROP", "LODHA", "OBEROIRLTY", "PHOENIXLTD", "PRESTIGE", "NBCC", "HUDCO"}
CHEM_SYMS = {"PIDILITIND", "SRF", "UPL", "PIIND", "TATACHEM", "CHAMBLFERT", "COROMANDEL", "SOLARINDS", "NAVINFLUOR", "DEEPAKNTR"}

BASE_SECTOR_SHORT = {
    "Banking & Financials": "NBFC",
    "Information Technology": "IT",
    "Auto & Ancillary": "AUTO",
    "Metals & Mining": "METAL",
    "Oil, Gas & Energy": "OIL & GAS",
    "Power & Utilities": "POWER",
    "Pharma & Healthcare": "HEALTHCARE",
    "FMCG & Consumer": "FMCG",
    "Defense & PSU": "DEFENCE",
    "Infra & Capital Goods": "CAP GOODS",
    "Telecom & Media": "TELECOM",
    "Real Estate & Materials": "REALTY",
    "Chemicals & Agri": "CHEM",
}


def classify_sm_sector(symbol: str, base_sector: str = "") -> str:
    s = symbol.upper().strip()
    if s in DEFENCE_SYMS:
        return "DEFENCE"
    if s in PSU_BANK_SYMS:
        return "PSU BANK"
    if s in CAP_MKTS_SYMS:
        return "CAP MKTS"
    if s in INSURANCE_SYMS:
        return "INSURANCE"
    if s in NEW_AGE_SYMS:
        return "NEW-AGE"
    if s in LOGISTICS_SYMS:
        return "LOGISTICS"
    if s in TELECOM_SYMS:
        return "TELECOM"
    if s in BANK_SYMS or s.endswith("BANK"):
        return "BANK"
    if s in PHARMA_SYMS:
        return "PHARMA"
    if s in CEMENT_SYMS:
        return "CEMENT"
    if s in REALTY_SYMS:
        return "REALTY"
    if s in CHEM_SYMS:
        return "CHEM"
    return BASE_SECTOR_SHORT.get(base_sector, "OTHERS")


# =====================================================================
# 2. CACHES & YAHOO HTTP ENGINE
# =====================================================================
_MACRO_CACHE = {"ts": 0.0, "data": {}}
_NIFTY_HIST_CACHE = {"ts": 0.0, "data": {}}
_SMC_CACHE: Dict[str, Dict[str, Any]] = {}
_RESEARCH_CACHE: Dict[str, Dict[str, Any]] = {}
_SM_CACHE = {"ts": 0.0, "data": None}
_SPARK_CACHE: Dict[str, Any] = {"ts": 0.0, "paths": {}}

UA_HEADER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def _yahoo_chart(y_sym: str, interval: str = "1d", rng: str = "3mo", timeout: int = 6) -> Optional[Dict[str, Any]]:
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(y_sym)}?interval={interval}&range={rng}"
        r = requests.get(url, headers=UA_HEADER, timeout=timeout)
        if r.status_code != 200:
            return None
        res = (r.json().get("chart") or {}).get("result") or []
        if not res:
            return None
        node = res[0]
        meta = node.get("meta") or {}
        ts_list = node.get("timestamp") or []
        quote = ((node.get("indicators") or {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        vols = quote.get("volume") or []
        bars = []
        for t, o, h, l, c, v in zip(ts_list, opens, highs, lows, closes, vols):
            if c is None or h is None or l is None or c <= 0:
                continue
            o_val = float(o) if o is not None and o > 0 else float(c)
            bars.append({
                "time": int(t),
                "open": round(o_val, 2),
                "high": round(float(h), 2),
                "low": round(float(l), 2),
                "close": round(float(c), 2),
                "volume": float(v or 0),
            })
        if not bars:
            return None
        rmp = meta.get("regularMarketPrice")
        if rmp and rmp > 0 and abs(rmp - bars[-1]["close"]) / max(bars[-1]["close"], 1.0) < 0.25:
            bars[-1]["close"] = round(float(rmp), 2)
            bars[-1]["high"] = round(max(bars[-1]["high"], float(rmp)), 2)
            bars[-1]["low"] = round(min(bars[-1]["low"], float(rmp)), 2)
        return {"meta": meta, "bars": bars}
    except Exception:
        return None


def _fetch_spark_batch_all(universe_syms: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fetch 5-minute intraday open-to-now spark paths across 218 F&O stocks + 3 Indices (~0.7s parallel)."""
    now = time.time()
    if _SPARK_CACHE["paths"] and now - _SPARK_CACHE["ts"] < 45.0:
        return _SPARK_CACHE["paths"]

    all_y = ["^NSEI", "^NSEBANK", "^BSESN"] + [("TMPV.NS" if s == "TATAMOTORS" else f"{s}.NS") for s in universe_syms]
    chunks = [all_y[i:i + 20] for i in range(0, len(all_y), 20)]
    sess = requests.Session()
    sess.mount("https://", HTTPAdapter(pool_connections=12, pool_maxsize=12))
    sess.headers.update(UA_HEADER)

    out: Dict[str, Dict[str, Any]] = {}

    def fetch_chunk(batch: List[str]):
        joined = ",".join(urllib.parse.quote(x) for x in batch)
        for host in ("query2.finance.yahoo.com", "query1.finance.yahoo.com"):
            try:
                url = f"https://{host}/v7/finance/spark?symbols={joined}&range=1d&interval=5m"
                r = sess.get(url, timeout=5)
                if r.status_code != 200:
                    continue
                res_map = {}
                results = (r.json().get("spark") or {}).get("result") or []
                for item in results:
                    y = item.get("symbol", "")
                    resp = (item.get("response") or [None])[0]
                    if not resp or not resp.get("timestamp"):
                        continue
                    ts = resp["timestamp"]
                    meta = resp.get("meta") or {}
                    q = ((resp.get("indicators") or {}).get("quote") or [{}])[0]
                    cs = q.get("close") or []
                    hs = q.get("high") or []
                    ls = q.get("low") or []
                    os_ = q.get("open") or []
                    pts = []
                    bars = []
                    for idx_i, (t, c) in enumerate(zip(ts, cs)):
                        if c is None or c <= 0:
                            continue
                        o = os_[idx_i] if idx_i < len(os_) and os_[idx_i] else c
                        h = hs[idx_i] if idx_i < len(hs) and hs[idx_i] else c
                        l = ls[idx_i] if idx_i < len(ls) and ls[idx_i] else c
                        pts.append((int(t), float(c)))
                        bars.append([round(float(o), 2), round(float(h), 2), round(float(l), 2), round(float(c), 2)])
                    if len(pts) < 2:
                        continue
                    open_px = bars[0][0] or pts[0][1]
                    t0 = pts[0][0]
                    path = []
                    for t, c in pts:
                        m_open = max(0, round((t - t0) / 60.0))
                        pct_o = round(((c - open_px) / max(open_px, 0.01)) * 100.0, 2)
                        path.append([m_open, pct_o])
                    if len(path) > 32:
                        step = max(1, len(path) // 28)
                        sampled = path[::step]
                        if sampled[-1] != path[-1]:
                            sampled.append(path[-1])
                        path = sampled
                    prev_c = float(meta.get("chartPreviousClose") or open_px)
                    ltp = float(meta.get("regularMarketPrice") or pts[-1][1])
                    sym_clean = "NIFTY" if y == "^NSEI" else ("BANKNIFTY" if y == "^NSEBANK" else ("SENSEX" if y == "^BSESN" else ("TATAMOTORS" if y == "TMPV.NS" else y.replace(".NS", ""))))
                    res_map[sym_clean] = {
                        "ltp": round(ltp, 2),
                        "prev": round(prev_c, 2),
                        "open": round(open_px, 2),
                        "pct": round(((ltp - prev_c) / max(prev_c, 0.01)) * 100.0, 2),
                        "from_open": round(((ltp - open_px) / max(open_px, 0.01)) * 100.0, 2),
                        "path": path,
                        "bars": bars[-32:],
                    }
                if res_map:
                    return res_map
            except Exception:
                continue
        return {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        for fut in concurrent.futures.as_completed([ex.submit(fetch_chunk, ch) for ch in chunks]):
            out.update(fut.result() or {})

    if out:
        _SPARK_CACHE["ts"] = now
        _SPARK_CACHE["paths"] = out
    return out


def _get_nifty_benchmarks() -> Dict[str, float]:
    now = time.time()
    if _NIFTY_HIST_CACHE["data"] and now - _NIFTY_HIST_CACHE["ts"] < 300.0:
        return _NIFTY_HIST_CACHE["data"]
    ch = _yahoo_chart("^NSEI", interval="1d", rng="3mo", timeout=5)
    out = {"ret_1d": 0.0, "ret_5d": 0.0, "ret_20d": 0.0, "price": 25893.25}
    if ch and len(ch["bars"]) >= 22:
        bs = ch["bars"]
        c_now = bs[-1]["close"]
        out["price"] = round(c_now, 2)
        out["ret_1d"] = round(((c_now - bs[-2]["close"]) / bs[-2]["close"]) * 100.0, 2)
        out["ret_5d"] = round(((c_now - bs[-6]["close"]) / bs[-6]["close"]) * 100.0, 2)
        out["ret_20d"] = round(((c_now - bs[-21]["close"]) / bs[-21]["close"]) * 100.0, 2)
    _NIFTY_HIST_CACHE["ts"] = now
    _NIFTY_HIST_CACHE["data"] = out
    return out


def _get_macro_drivers() -> Dict[str, Dict[str, Any]]:
    now = time.time()
    if _MACRO_CACHE["data"] and now - _MACRO_CACHE["ts"] < 3600.0:
        return _MACRO_CACHE["data"]
    syms = {
        "oil": ("Brent Crude (BZ=F)", "BZ=F"),
        "inr": ("USD / INR", "USDINR=X"),
        "metals": ("Copper Futures", "HG=F"),
        "us": ("S&P 500 (US Risk)", "^GSPC"),
    }
    out = {}
    for k, (label, y) in syms.items():
        ch = _yahoo_chart(y, interval="1d", rng="6mo", timeout=4)
        if ch and ch["bars"]:
            bs = ch["bars"]
            c_now = bs[-1]["close"]
            c_3m = bs[max(0, len(bs) - 64)]["close"]
            out[k] = {
                "name": label,
                "now": round(c_now, 2),
                "chg3m": round(((c_now / max(c_3m, 0.01)) - 1.0) * 100.0, 1),
            }
    if out:
        _MACRO_CACHE["ts"] = now
        _MACRO_CACHE["data"] = out
    return _MACRO_CACHE["data"]


# =====================================================================
# 3. SMART MONEY WATERFALL, SPAGHETTI PATHS, INDEX CARDS & SECTOR CHIPS
# =====================================================================
def build_smart_money_payload(
    universe: List[Dict[str, Any]],
    angel_client=None,
    nifty_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    now = time.time()
    if _SM_CACHE["data"] and now - _SM_CACHE["ts"] < 15.0:
        return _SM_CACHE["data"]

    syms = [x["symbol"] for x in universe if x.get("symbol")]
    sparks = _fetch_spark_batch_all(syms)

    live_quotes: Dict[str, Dict[str, Any]] = {}
    feed_source = "Spark 5m Intraday + 218 F&O"
    if angel_client and not angel_client.is_rate_limited():
        try:
            eq_toks = list(dict.fromkeys(str(x["eq_token"]) for x in universe if x.get("eq_token")))
            for i in range(0, len(eq_toks), 50):
                q = angel_client.get_batch_quotes({"NSE": eq_toks[i:i + 50]})
                if q:
                    live_quotes.update(q)
                else:
                    break
            if live_quotes:
                feed_source = "Angel One Live + Spark 5m Paths"
        except Exception:
            pass

    stocks = []
    sec_buckets: Dict[str, List[Dict[str, Any]]] = {}

    for item in universe:
        sym = item["symbol"]
        tok = str(item.get("eq_token", ""))
        sm_sec = classify_sm_sector(sym, item.get("sector", ""))
        sp = sparks.get(sym) or {}
        lq = live_quotes.get(tok) if tok else None

        cmp = float(item.get("cmp", 0))
        chg_pct = float(item.get("chg_pct", 0.0))
        from_open = float(sp.get("from_open", chg_pct))
        path = sp.get("path") or [[0, 0.0], [180, round(from_open * 0.5, 2)], [375, from_open]]
        bars = sp.get("bars") or [[cmp, cmp, cmp, cmp]] * 12

        if lq and lq.get("ltp", 0) > 0:
            cmp = round(float(lq["ltp"]), 2)
            open_p = float(lq.get("open") or cmp)
            prev_c = float(lq.get("close") or open_p)
            if lq.get("pct_change") is not None:
                chg_pct = round(float(lq["pct_change"]), 2)
            elif prev_c > 0:
                chg_pct = round(((cmp - prev_c) / prev_c) * 100.0, 2)
            if open_p > 0:
                from_open = round(((cmp - open_p) / open_p) * 100.0, 2)
                if path:
                    path = list(path) + [[max(path[-1][0] + 5, 375), from_open]]
        elif sp.get("ltp"):
            cmp = sp["ltp"]
            chg_pct = sp["pct"]

        atr_pct = max(float(item.get("atr_pct", 2.0)), 1.0)
        disp = round(from_open / (atr_pct * 0.65), 2)
        side = "bull" if from_open >= 0 else "bear"

        # Quick light SMC summary for Top 3 cards (h20/l20/ema20 distance proxies + direction)
        h20 = float(item.get("h20", cmp))
        l20 = float(item.get("l20", cmp))
        ema20 = float(item.get("ema20", cmp))
        st_type = "BOS" if (cmp > h20 * 0.995 or cmp < l20 * 1.005) else "CHoCH"
        st_dir = "bull" if cmp >= ema20 else "bear"
        ob_dist = round(((ema20 - cmp) / max(cmp, 0.01)) * 100.0, 2)
        fvg_dist = round((((h20 if side == "bull" else l20) - cmp) / max(cmp, 0.01)) * 100.0, 2)

        row = {
            "symbol": sym,
            "company_name": item.get("company_name", sym),
            "sector": sm_sec,
            "cmp": cmp,
            "pct": chg_pct,
            "from_open": from_open,
            "disp": disp,
            "side": side,
            "rvol": round(float(item.get("rvol", 1.0)), 2),
            "rsi": round(float(item.get("rsi", 50.0)), 1),
            "buildup": item.get("buildup", "NEUTRAL"),
            "path": path,
            "bars": bars,
            "read": {
                "struct": {"type": st_type, "dir": st_dir, "time": "Live"},
                "ob": {"dist_pct": ob_dist},
                "fvg": {"dist_pct": fvg_dist},
                "liq": {"swept": ["PDH"] if cmp > h20 else (["PDL"] if cmp < l20 else [])},
            },
        }
        stocks.append(row)
        sec_buckets.setdefault(sm_sec, []).append(row)

    bulls = sorted([s for s in stocks if s["side"] == "bull"], key=lambda x: (x["disp"], x["from_open"]), reverse=True)
    bears = sorted([s for s in stocks if s["side"] == "bear"], key=lambda x: (x["disp"], x["from_open"]))
    for i, b in enumerate(bulls, 1):
        b["rank"] = i
    for i, b in enumerate(bears, 1):
        b["rank"] = i

    sector_chips = []
    for sname, members in sec_buckets.items():
        n = len(members)
        avg_disp = round(sum(x["disp"] for x in members) / max(n, 1), 2)
        avg_open = round(sum(x["from_open"] for x in members) / max(n, 1), 2)
        up_cnt = sum(1 for x in members if x["side"] == "bull")
        dn_cnt = n - up_cnt
        sector_chips.append({
            "sector": sname,
            "count": n,
            "disp": avg_disp,
            "pct": avg_open,
            "up": up_cnt,
            "down": dn_cnt,
        })
    sector_chips.sort(key=lambda x: (x["pct"], x["disp"]), reverse=True)

    # 3 Index Ladder Cards (NIFTY, BANKNIFTY, SENSEX)
    indices = {}
    exp_str = (nifty_ctx or {}).get("expiry", "")
    for idx_k, def_px in [("NIFTY", (nifty_ctx or {}).get("price", 25893.25)), ("BANKNIFTY", 58420.0), ("SENSEX", 85100.0)]:
        sp = sparks.get(idx_k) or {}
        px = sp.get("ltp") or def_px
        pct = sp.get("pct") or ((nifty_ctx or {}).get("pct_change", 0.0) if idx_k == "NIFTY" else 0.0)
        bars_i = sp.get("bars") or [[px, px, px, px]] * 24
        path_i = sp.get("path") or [[0, 0.0], [180, round(pct * 0.5, 2)], [375, pct]]
        # Light inline BOS tag from bars
        mid_b = bars_i[max(0, len(bars_i) // 2)][3] if bars_i else px
        b_dir = "bull" if px >= mid_b else "bear"
        indices[idx_k] = {
            "ltp": round(float(px), 2),
            "pct": round(float(pct), 2),
            "from_open": sp.get("from_open", round(float(pct), 2)),
            "bars": bars_i,
            "path": path_i,
            "expiry": exp_str if idx_k == "NIFTY" else "",
            "read": {
                "struct": {"type": "BOS" if abs(pct) >= 0.35 else "CHoCH", "dir": b_dir},
                "ob": {"dist_pct": round(((mid_b - px) / max(px, 1.0)) * 100.0, 2)},
                "liq": {"swept": ["PDH"] if pct > 0.6 else (["PDL"] if pct < -0.6 else [])},
            },
        }

    payload = {
        "feed_source": feed_source,
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S IST"),
        "indices": indices,
        "sectors": sector_chips,
        "bull": [x["symbol"] for x in bulls],
        "bear": [x["symbol"] for x in bears],
        "stocks": bulls + bears,
    }
    _SM_CACHE["ts"] = now
    _SM_CACHE["data"] = payload
    return payload


# =====================================================================
# 4. SMART-MONEY CONCEPTS (SMC) STRUCTURE & LIGHTWEIGHT CHARTS ENGINE
# =====================================================================
def _ema_series(vals: List[float], period: int) -> List[float]:
    if not vals:
        return []
    k = 2.0 / (period + 1)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return [round(x, 2) for x in out]


def analyze_smc_chart(symbol: str = "NIFTY", tf: str = "1d") -> Dict[str, Any]:
    sym = symbol.upper().strip().replace(".NS", "")
    tf_map = {
        "1m": ("1m", "1d", 2),
        "5m": ("5m", "5d", 2),
        "15m": ("15m", "5d", 2),
        "60m": ("1h", "1mo", 3),
        "1h": ("1h", "1mo", 3),
        "1d": ("1d", "1y", 3),
    }
    interval, rng, swing_n = tf_map.get(tf, ("1d", "1y", 3))
    cache_key = f"{sym}:{interval}"
    now = time.time()
    ttl = 30.0 if interval in ("1m", "5m", "15m") else 180.0
    if cache_key in _SMC_CACHE and now - _SMC_CACHE[cache_key]["ts"] < ttl:
        return _SMC_CACHE[cache_key]["data"]

    if sym in ("NIFTY", "NIFTY50", "NIFTY 50"):
        y_sym = "^NSEI"
    elif sym in ("BANKNIFTY", "NIFTYBANK"):
        y_sym = "^NSEBANK"
    elif sym in ("SENSEX",):
        y_sym = "^BSESN"
    elif sym == "TATAMOTORS":
        y_sym = "TMPV.NS"
    else:
        y_sym = f"{sym}.NS"

    ch = _yahoo_chart(y_sym, interval=interval, rng=rng, timeout=6)
    if not ch or len(ch["bars"]) < 18:
        return {"status": "error", "symbol": sym, "message": f"Insufficient candle data for {sym} ({interval})"}

    # Deduplicate & sort strictly ascending by time (required by Lightweight Charts)
    seen_t = set()
    bars = []
    for b in sorted(ch["bars"], key=lambda z: z["time"]):
        if b["time"] not in seen_t:
            seen_t.add(b["time"])
            bars.append(b)
    bars = bars[-240:]
    n = len(bars)
    ist_offset = 19800

    def _hm(ts_sec: int) -> str:
        dt = datetime.datetime.fromtimestamp(ts_sec, tz=datetime.timezone.utc) + datetime.timedelta(seconds=ist_offset)
        return dt.strftime("%d %b") if interval == "1d" else dt.strftime("%H:%M")

    # Fractal Swings
    swings = []
    last_h = last_l = None
    for i in range(swing_n, n - swing_n):
        hi_w = max(bars[k]["high"] for k in range(i - swing_n, i + swing_n + 1))
        lo_w = min(bars[k]["low"] for k in range(i - swing_n, i + swing_n + 1))
        if bars[i]["high"] == hi_w:
            lbl = "H" if last_h is None else ("HH" if bars[i]["high"] > last_h else "LH")
            last_h = bars[i]["high"]
            swings.append({"i": i, "conf": i + swing_n, "kind": "H", "label": lbl, "price": bars[i]["high"], "time": bars[i]["time"]})
        if bars[i]["low"] == lo_w:
            lbl = "L" if last_l is None else ("HL" if bars[i]["low"] > last_l else "LL")
            last_l = bars[i]["low"]
            swings.append({"i": i, "conf": i + swing_n, "kind": "L", "label": lbl, "price": bars[i]["low"], "time": bars[i]["time"]})

    # Structure Events (BOS / CHoCH)
    sw_sorted = sorted(swings, key=lambda s: s["conf"])
    j = 0
    cur_hi = cur_lo = None
    used_hi = used_lo = None
    trend = 0
    events = []
    for i in range(n):
        while j < len(sw_sorted) and sw_sorted[j]["conf"] <= i:
            r = sw_sorted[j]
            if r["kind"] == "H":
                cur_hi = r
            else:
                cur_lo = r
            j += 1
        c = bars[i]["close"]
        if cur_hi is not None and c > cur_hi["price"] and used_hi != cur_hi["i"]:
            events.append({"i": i, "time": bars[i]["time"], "hm": _hm(bars[i]["time"]), "type": "CHoCH" if trend < 0 else "BOS", "dir": "bull", "level": round(cur_hi["price"], 2)})
            trend, used_hi = 1, cur_hi["i"]
        elif cur_lo is not None and c < cur_lo["price"] and used_lo != cur_lo["i"]:
            events.append({"i": i, "time": bars[i]["time"], "hm": _hm(bars[i]["time"]), "type": "CHoCH" if trend > 0 else "BOS", "dir": "bear", "level": round(cur_lo["price"], 2)})
            trend, used_lo = -1, cur_lo["i"]

    last_px = bars[-1]["close"]
    prev_close = bars[-2]["close"] if n >= 2 else last_px

    # Order Blocks
    obs = []
    for ev in events:
        k = ev["i"]
        s = 1 if ev["dir"] == "bull" else -1
        ob_idx = None
        for m in range(k - 1, max(k - 15, 0), -1):
            is_opp = (bars[m]["close"] < bars[m]["open"]) if s > 0 else (bars[m]["close"] > bars[m]["open"])
            if is_opp:
                ob_idx = m
                break
        if ob_idx is None:
            continue
        lo_ob, hi_ob = bars[ob_idx]["low"], bars[ob_idx]["high"]
        tested = any((bars[m]["low"] <= hi_ob if s > 0 else bars[m]["high"] >= lo_ob) for m in range(k + 1, n))
        broken = any((bars[m]["close"] < lo_ob if s > 0 else bars[m]["close"] > hi_ob) for m in range(k + 1, n))
        if not broken:
            mid = (lo_ob + hi_ob) / 2.0
            obs.append({
                "dir": s,
                "lo": round(lo_ob, 2),
                "hi": round(hi_ob, 2),
                "time": bars[ob_idx]["time"],
                "tested": tested,
                "from_event": ev["type"],
                "dist_pct": round(((mid - last_px) / max(last_px, 0.01)) * 100.0, 2),
            })
    obs.sort(key=lambda z: abs(z["dist_pct"]))

    # Fair Value Gaps
    fvgs = []
    for i in range(2, n):
        if bars[i]["low"] > bars[i - 2]["high"]:
            lo_g, hi_g, s = bars[i - 2]["high"], bars[i]["low"], 1
        elif bars[i]["high"] < bars[i - 2]["low"]:
            lo_g, hi_g, s = bars[i]["high"], bars[i - 2]["low"], -1
        else:
            continue
        touched = any((bars[m]["low"] <= hi_g if s > 0 else bars[m]["high"] >= lo_g) for m in range(i + 1, n))
        filled = any((bars[m]["low"] <= lo_g if s > 0 else bars[m]["high"] >= hi_g) for m in range(i + 1, n))
        if not filled and (hi_g - lo_g) / max(last_px, 1.0) > 0.0012:
            mid = (lo_g + hi_g) / 2.0
            fvgs.append({
                "dir": s,
                "lo": round(lo_g, 2),
                "hi": round(hi_g, 2),
                "time": bars[i]["time"],
                "status": "touched, not filled" if touched else "untouched",
                "dist_pct": round(((mid - last_px) / max(last_px, 0.01)) * 100.0, 2),
            })
    fvgs.sort(key=lambda z: abs(z["dist_pct"]))

    # Day sessions, VWAP, Liquidity & TODAY timeline strip
    day_map: Dict[str, List[Dict[str, Any]]] = {}
    vwap_series = []
    cum_tpv = 0.0
    cum_v = 0.0
    cur_d = None
    for b in bars:
        dt = datetime.datetime.fromtimestamp(b["time"], tz=datetime.timezone.utc) + datetime.timedelta(seconds=ist_offset)
        ds = dt.strftime("%Y-%m-%d")
        day_map.setdefault(ds, []).append(b)
        if ds != cur_d:
            cur_d = ds
            cum_tpv = 0.0
            cum_v = 0.0
        cum_tpv += ((b["high"] + b["low"] + b["close"]) / 3.0) * b["volume"]
        cum_v += b["volume"]
        if cum_v > 0:
            vwap_series.append({"time": b["time"], "value": round(cum_tpv / cum_v, 2)})

    days = sorted(day_map.keys())
    today_bars = day_map[days[-1]] if days else bars
    prev_bars = day_map[days[-2]] if len(days) >= 2 else (bars[:-1] or bars)
    pdh = round(max(b["high"] for b in prev_bars), 2)
    pdl = round(min(b["low"] for b in prev_bars), 2)
    pdc = round(prev_bars[-1]["close"], 2)
    or_hi = round(today_bars[0]["high"], 2) if today_bars else None
    or_lo = round(today_bars[0]["low"], 2) if today_bars else None

    swept = []
    today_h = max(b["high"] for b in today_bars)
    today_l = min(b["low"] for b in today_bars)
    if today_h > pdh:
        swept.append("PDH")
    if today_l < pdl:
        swept.append("PDL")

    # Timeline strip matching docs/swing-chart.png bottom bar
    today_timeline = []
    if today_bars and pdc > 0:
        gap = round(((today_bars[0]["open"] - pdc) / pdc) * 100.0, 1)
        t0_hm = _hm(today_bars[0]["time"])
        if abs(gap) >= 0.1:
            today_timeline.append(f"{t0_hm} Gap {'up' if gap > 0 else 'down'} {gap:+.1f}%")
            if (gap > 0 and today_l <= pdc) or (gap < 0 and today_h >= pdc):
                today_timeline.append(f"{t0_hm} Gap filled")
    today_t0 = today_bars[0]["time"] if today_bars else 0
    for ev in events:
        if ev["time"] >= today_t0:
            today_timeline.append(f"{ev['hm']} {ev['type']} {ev['dir']}")
    for s_tag in swept:
        today_timeline.append(f"{_hm(today_bars[-1]['time'])} {s_tag} swept")
    if not today_timeline:
        for ev in events[-4:]:
            today_timeline.append(f"{ev['hm']} {ev['type']} {ev['dir']} ₹{ev['level']}")

    up_vol = sum(b["volume"] for b in today_bars if b["close"] >= b["open"])
    tot_vol = sum(b["volume"] for b in today_bars)
    buyers_pct = round((up_vol / tot_vol) * 100.0, 1) if tot_vol > 0 else None

    res_payload = {
        "status": "success",
        "symbol": sym,
        "tf": interval,
        "ltp": last_px,
        "prev": prev_close,
        "candles": bars,
        "read": {
            "price": last_px,
            "bias": "BULLISH" if trend > 0 else ("BEARISH" if trend < 0 else "NEUTRAL"),
            "buyers_pct": buyers_pct,
            "vwap": vwap_series[-1]["value"] if vwap_series else None,
            "structure": {
                "last": events[-1] if events else None,
                "breaks_today": sum(1 for e in events if e["time"] >= today_t0),
            },
            "order_blocks": obs[:4],
            "fvgs": fvgs[:4],
            "liquidity": {"pdh": pdh, "pdl": pdl, "pdc": pdc, "or_hi": or_hi, "or_lo": or_lo, "swept": swept},
            "events": today_timeline[:8],
            "chart": {
                "obs": obs[:5],
                "fvgs": fvgs[:6],
                "events": [{"time": e["time"], "type": e["type"], "dir": e["dir"], "level": e["level"]} for e in events[-28:]],
                "vwap": vwap_series,
            },
        },
    }
    _SMC_CACHE[cache_key] = {"ts": now, "data": res_payload}
    return res_payload


# =====================================================================
# 5. GRANULAR SECTOR ALPHA MAP (1D / 1W / 1M VS NIFTY)
# =====================================================================
def build_sector_map_payload(universe: List[Dict[str, Any]], nifty_ctx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    nb = _get_nifty_benchmarks()
    n_1d = round(float((nifty_ctx or {}).get("pct_change", nb["ret_1d"])), 2)
    n_5d = nb["ret_5d"]
    n_20d = nb["ret_20d"]

    sec_map: Dict[str, List[Dict[str, Any]]] = {}
    for item in universe:
        sm_sec = classify_sm_sector(item["symbol"], item.get("sector", ""))
        sec_map.setdefault(sm_sec, []).append(item)

    sectors = []
    for sec, members in sec_map.items():
        cnt = len(members)
        r1 = round(sum(float(x.get("chg_pct", 0)) for x in members) / max(cnt, 1), 2)
        r5 = round(sum(float(x.get("ret5", 0)) for x in members) / max(cnt, 1), 2)
        r20 = round(sum(float(x.get("ret20", 0)) for x in members) / max(cnt, 1), 2)
        a1 = round(r1 - n_1d, 2)
        a5 = round(r5 - n_5d, 2)
        a20 = round(r20 - n_20d, 2)
        bulls = sum(1 for x in members if float(x.get("cmp", 0)) >= float(x.get("ema20", 0)))
        bull_pct = round((bulls / max(cnt, 1)) * 100)
        avg_rsi = round(sum(float(x.get("rsi", 50)) for x in members) / max(cnt, 1), 1)
        top_g = max(members, key=lambda x: float(x.get("ret5", 0)))
        top_l = min(members, key=lambda x: float(x.get("ret5", 0)))

        stock_rows = [
            {
                "symbol": m["symbol"],
                "company_name": m.get("company_name", m["symbol"]),
                "cmp": m.get("cmp", 0),
                "ret_1d": round(float(m.get("chg_pct", 0)), 2),
                "ret_1w": round(float(m.get("ret5", 0)), 2),
                "ret_1m": round(float(m.get("ret20", 0)), 2),
                "rs_5d": round(float(m.get("rs_5d", 0)), 2),
                "rs_20d": round(float(m.get("rs_20d", 0)), 2),
                "rsi": round(float(m.get("rsi", 50)), 1),
                "rvol": round(float(m.get("rvol", 1.0)), 2),
                "buildup": m.get("buildup", "NEUTRAL"),
            }
            for m in sorted(members, key=lambda x: float(x.get("ret5", 0)), reverse=True)
        ]

        sectors.append({
            "sector": sec,
            "count": cnt,
            "ret_1d": r1,
            "ret_1w": r5,
            "ret_1m": r20,
            "alpha_1d": a1,
            "alpha_1w": a5,
            "alpha_1m": a20,
            "bull_pct": bull_pct,
            "avg_rsi": avg_rsi,
            "leader": top_g["symbol"],
            "leader_ret5": top_g.get("ret5", 0),
            "laggard": top_l["symbol"],
            "laggard_ret5": top_l.get("ret5", 0),
            "stocks": stock_rows,
        })

    sectors.sort(key=lambda x: x["alpha_1w"], reverse=True)
    return {
        "nifty": {"price": nb["price"], "ret_1d": n_1d, "ret_1w": n_5d, "ret_1m": n_20d},
        "sectors": sectors,
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S IST"),
    }


# =====================================================================
# 6. SWING LAB: RADAR & 2Y INTERACTIVE TRADE SIMULATOR
# =====================================================================
SWING_STRATEGY_CATALOG = [
    {"id": "vcp", "name": "VCP Tightening Break", "kind": "Trend", "desc": "Close within 8-12% of high, tight volatility coil < 3.6 ATR, volume breakout"},
    {"id": "breakout20", "name": "20D Donchian Breakout", "kind": "Trend", "desc": "Fresh close above 20-day high on rising relative volume"},
    {"id": "breakout55", "name": "55D Turtle Breakout", "kind": "Trend", "desc": "Multi-month 55/60-day range expansion in Golden EMA trend"},
    {"id": "nr7", "name": "NR7 Volatility Coil", "kind": "Coil", "desc": "Narrowest daily range of last 7 sessions ready to expand"},
    {"id": "inside", "name": "Inside Bar Expansion", "kind": "Coil", "desc": "Compression inside-day bar coiling below swing resistance"},
    {"id": "pullback20", "name": "20 EMA Dip Sniper", "kind": "Pullback", "desc": "Uptrending leader pulling back into -1.5%..+2.0% of 20 EMA"},
    {"id": "golden", "name": "Golden EMA Stage-2", "kind": "Trend", "desc": "Price > 20 EMA > 50 EMA with positive RS vs Nifty"},
    {"id": "rs_leader", "name": "Relative Strength Alpha", "kind": "Momentum", "desc": "Top 20D/5D alpha outperformance against Nifty 50"},
    {"id": "pocket", "name": "Pocket Pivot Volume", "kind": "Momentum", "desc": "Institutional accumulation volume >= 1.5x 20D average on up day"},
    {"id": "rsi_snap", "name": "RSI Oversold Mean-Revert", "kind": "Revert", "desc": "RSI(14) recovering from oversold zone in liquid F&O names"},
]


def build_swing_lab_payload(universe: List[Dict[str, Any]], strat_id: str = "ALL") -> Dict[str, Any]:
    triggered = []
    forming = []
    radar = []

    for x in universe:
        cmp = float(x.get("cmp", 0))
        h20 = float(x.get("h20", cmp))
        l20 = float(x.get("l20", cmp))
        ema20 = float(x.get("ema20", cmp))
        ema50 = float(x.get("ema50", cmp))
        rsi = float(x.get("rsi", 50))
        rvol = float(x.get("rvol", 1.0))
        atr_pct = float(x.get("atr_pct", 2.0))
        nr7 = bool(x.get("nr7", False))
        inside = bool(x.get("inside_bar", False))
        sq = float(x.get("squeeze_ratio", 1.0))
        pct_h20 = float(x.get("pct_h20", 0))
        pct_h60 = float(x.get("pct_h60", -99))
        ema_dist = float(x.get("ema20_dist", 0))
        rs5 = float(x.get("rs_5d", 0))
        rs20 = float(x.get("rs_20d", 0))
        chg = float(x.get("chg_pct", 0))

        uptrend = cmp > ema20 and ema20 >= ema50 * 0.995
        matched = []
        if uptrend and pct_h60 >= -6.0 and (sq <= 0.85 or nr7 or inside):
            matched.append("vcp")
        if pct_h20 >= 0.0 and rvol >= 1.0 and uptrend:
            matched.append("breakout20")
        if pct_h60 >= -1.0 and uptrend:
            matched.append("breakout55")
        if nr7:
            matched.append("nr7")
        if inside:
            matched.append("inside")
        if cmp > ema50 and (-1.5 <= ema_dist <= 2.2) and rsi >= 48:
            matched.append("pullback20")
        if cmp > ema20 > ema50 and rs20 > 0:
            matched.append("golden")
        if rs20 >= 6.0 or rs5 >= 2.5:
            matched.append("rs_leader")
        if rvol >= 1.5 and chg > 0.5:
            matched.append("pocket")
        if rsi <= 36.0 and pct_h60 >= -25.0:
            matched.append("rsi_snap")

        if strat_id != "ALL" and strat_id not in matched:
            continue
        if not matched:
            continue

        if (pct_h20 >= 0 and rvol >= 1.1 and uptrend) or ("pocket" in matched and pct_h20 >= -0.5):
            state = "TRIGGERED"
            trigger_px = round(cmp, 2)
        elif uptrend and (pct_h60 >= -8.0 or nr7 or inside or "pullback20" in matched):
            state = "FORMING"
            trigger_px = round(h20 + 0.05, 2) if pct_h20 < 0 else round(cmp * 1.002, 2)
        else:
            state = "WATCH"
            trigger_px = round(h20, 2)

        atr_abs = max(cmp * (atr_pct / 100.0), cmp * 0.012)
        stop_px = round(max(l20, trigger_px - 2.2 * atr_abs, ema20 * 0.98), 2)
        if stop_px >= trigger_px * 0.99:
            stop_px = round(trigger_px * 0.955, 2)
        risk = max(trigger_px - stop_px, trigger_px * 0.015)
        target_3r = round(trigger_px + 3.0 * risk, 2)
        risk_pct = round((risk / trigger_px) * 100.0, 2)
        dist_pct = round(((trigger_px - cmp) / max(cmp, 0.01)) * 100.0, 2)

        rec = {
            "symbol": x["symbol"],
            "sm_sector": classify_sm_sector(x["symbol"], x.get("sector", "")),
            "cmp": cmp,
            "state": state,
            "trigger": trigger_px,
            "stop": stop_px,
            "target_3r": target_3r,
            "risk_pct": risk_pct,
            "dist_pct": dist_pct,
            "rvol": rvol,
            "rsi": rsi,
            "rs_20d": rs20,
            "atr_pct": atr_pct,
            "matched_strats": matched[:4],
            "strat_count": len(matched),
        }
        if state == "TRIGGERED":
            triggered.append(rec)
        elif state == "FORMING":
            forming.append(rec)
        radar.append(rec)

    triggered.sort(key=lambda z: (z["strat_count"], z["rs_20d"], z["rvol"]), reverse=True)
    forming.sort(key=lambda z: (abs(z["dist_pct"]), -z["strat_count"], -z["rs_20d"]))
    radar.sort(key=lambda z: (0 if z["state"] == "TRIGGERED" else 1 if z["state"] == "FORMING" else 2, -z["strat_count"], -z["rs_20d"]))

    return {
        "strategies": SWING_STRATEGY_CATALOG,
        "counts": {"triggered": len(triggered), "forming": len(forming), "total_matches": len(radar)},
        "triggered": triggered[:30],
        "forming": forming[:35],
        "radar": radar[:80],
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S IST"),
    }


def _atr_series(bars: List[Dict[str, Any]], period: int = 14) -> List[float]:
    trs = []
    for i, b in enumerate(bars):
        if i == 0:
            trs.append(b["high"] - b["low"])
        else:
            pc = bars[i - 1]["close"]
            trs.append(max(b["high"] - b["low"], abs(b["high"] - pc), abs(b["low"] - pc)))
    atrs = []
    cur = sum(trs[:period]) / max(min(len(trs), period), 1)
    for i, tr in enumerate(trs):
        if i < period:
            cur = sum(trs[:i + 1]) / (i + 1)
        else:
            cur = (cur * (period - 1) + tr) / period
        atrs.append(cur)
    return atrs


def _rsi_series(closes: List[float], period: int = 14) -> List[float]:
    rsis = [50.0] * len(closes)
    if len(closes) <= period:
        return rsis
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
        rsis[i + 1] = 100.0 if al == 0 else round(100.0 - (100.0 / (1.0 + ag / al)), 1)
    return rsis


def run_symbol_swing_backtest(symbol: str, strat: str = "vcp", exit_mode: str = "rr3_40") -> Dict[str, Any]:
    sym = symbol.upper().strip().replace(".NS", "")
    y_sym = "^NSEI" if sym == "NIFTY" else ("^NSEBANK" if sym == "BANKNIFTY" else ("TMPV.NS" if sym == "TATAMOTORS" else f"{sym}.NS"))
    ch = _yahoo_chart(y_sym, interval="1d", rng="2y", timeout=6)
    if not ch or len(ch["bars"]) < 100:
        return {"status": "error", "symbol": sym, "message": f"Insufficient 2Y history for {sym}"}

    bars = [b for b in ch["bars"] if b["volume"] > 0]
    if len(bars) < 90:
        bars = ch["bars"]
    n = len(bars)
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    vols = [b["volume"] for b in bars]
    atrs = _atr_series(bars, 14)
    ema20 = _ema_series(closes, 20)
    ema50 = _ema_series(closes, 50)
    ema200 = _ema_series(closes, 200)
    rsis = _rsi_series(closes, 14)

    nifty_ch = _yahoo_chart("^NSEI", interval="1d", rng="1y", timeout=4)
    mkt_up = True
    if nifty_ch and len(nifty_ch["bars"]) >= 50:
        nc = [b["close"] for b in nifty_ch["bars"]]
        n_ema = _ema_series(nc, 200)
        mkt_up = nc[-1] >= n_ema[-1]

    cost = 0.0012
    max_days = {"rr3_40": 40, "rr2_20": 20, "trail3": 90, "ema20": 90, "time10": 10}.get(exit_mode, 40)
    trades = []
    busy_until = -1

    for i in range(55, n - 1):
        if i <= busy_until:
            continue
        vavg20 = sum(vols[max(0, i - 20):i]) / max(min(20, i), 1)
        hh20 = max(highs[max(0, i - 20):i])
        hh55 = max(highs[max(0, i - 55):i])
        hh10 = max(highs[max(0, i - 9):i + 1])
        ll10 = min(lows[max(0, i - 9):i + 1])
        uptrend = closes[i] > ema50[i] and ema20[i] > ema50[i] * 0.99

        sig = False
        stop_px = ll10 - 0.3 * atrs[i]
        if strat == "vcp":
            hh250 = max(highs[max(0, i - 250):i + 1])
            tight = (hh10 - ll10) < 3.6 * atrs[i]
            prev_hh10 = max(highs[max(0, i - 10):i])
            sig = uptrend and closes[i] >= 0.88 * hh250 and tight and closes[i] > prev_hh10 and (vols[i] >= 1.15 * vavg20 if vavg20 > 0 else True)
        elif strat == "breakout20":
            sig = uptrend and closes[i] > hh20 and closes[i - 1] <= hh20
            stop_px = min(lows[max(0, i - 5):i + 1]) - 0.2 * atrs[i]
        elif strat == "breakout55":
            sig = closes[i] > hh55 and closes[i - 1] <= hh55 and ema20[i] >= ema50[i]
            stop_px = min(lows[max(0, i - 10):i + 1]) - 0.25 * atrs[i]
        elif strat == "pullback20":
            sig = uptrend and lows[i] <= ema20[i] * 1.005 and closes[i] > ema20[i] and closes[i] > bars[i]["open"]
            stop_px = min(lows[max(0, i - 3):i + 1]) - 0.2 * atrs[i]
        elif strat == "nr7":
            r7 = [highs[k] - lows[k] for k in range(i - 6, i + 1)]
            sig = uptrend and (highs[i] - lows[i]) <= min(r7) + 1e-6 and closes[i] >= ema20[i]
            stop_px = lows[i] - 0.2 * atrs[i]
        elif strat == "inside":
            sig = uptrend and highs[i] <= highs[i - 1] and lows[i] >= lows[i - 1] and closes[i] > ema20[i]
            stop_px = lows[i - 1] - 0.15 * atrs[i]
        elif strat == "pocket":
            sig = uptrend and (vavg20 == 0 or vols[i] >= 1.6 * vavg20) and closes[i] > bars[i]["open"] and closes[i] >= ema20[i]
            stop_px = min(lows[max(0, i - 4):i + 1]) - 0.2 * atrs[i]
        elif strat == "golden":
            sig = closes[i] > ema20[i] > ema50[i] and ema20[i - 1] <= ema50[i - 1]
            stop_px = ema50[i] - 0.3 * atrs[i]
        else:
            sig = rsis[i] <= 35.0 and rsis[i - 1] > 35.0 and closes[i] > 0.75 * max(highs[max(0, i - 250):i + 1])
            stop_px = min(lows[max(0, i - 3):i + 1]) - 0.5 * atrs[i]

        if not sig or stop_px <= 0:
            continue

        ie = i + 1
        entry = bars[ie]["open"]
        risk = entry - stop_px
        if risk <= 0 or (risk / max(entry, 1.0)) > 0.22:
            continue

        target = entry + 3.0 * risk if exit_mode == "rr3_40" else (entry + 2.0 * risk if exit_mode == "rr2_20" else None)
        st_run = stop_px
        peak = entry
        exit_j = min(n - 1, ie + max_days - 1)
        exit_px = closes[exit_j]
        status = "OPEN" if exit_j == n - 1 else "CLOSED"

        for j in range(ie, min(n, ie + max_days)):
            peak = max(peak, highs[j])
            if lows[j] <= st_run:
                exit_j = j
                exit_px = bars[j]["open"] if bars[j]["open"] <= st_run else st_run
                status = "CLOSED"
                break
            if target is not None and highs[j] >= target:
                exit_j = j
                exit_px = target
                status = "CLOSED"
                break
            if exit_mode == "trail3":
                st_run = max(st_run, peak - 3.0 * atrs[j])
            elif exit_mode == "ema20" and j > ie and closes[j] < ema20[j]:
                exit_j = j
                exit_px = closes[j]
                status = "CLOSED"
                break

        busy_until = exit_j
        gross = (exit_px - entry) / entry
        net = gross - cost
        r_mult = round((net * entry) / risk, 2)
        dt_in = datetime.datetime.fromtimestamp(bars[ie]["time"], tz=datetime.timezone.utc).strftime("%d %b %y")
        dt_out = datetime.datetime.fromtimestamp(bars[exit_j]["time"], tz=datetime.timezone.utc).strftime("%d %b %y")
        trades.append({
            "side": 1,
            "t_in": bars[ie]["time"],
            "t_out": bars[exit_j]["time"],
            "in_date": dt_in,
            "out_date": dt_out,
            "p_in": round(entry, 2),
            "stop": round(stop_px, 2),
            "target": round(target, 2) if target else None,
            "p_out": round(exit_px, 2),
            "R": r_mult,
            "pct": round(net * 100.0, 2),
            "days": int(exit_j - ie + 1),
            "status": status,
        })

    # Compute current Setup State for last bar (matching setup_state() in lab/swing_live.py)
    last_c = closes[-1]
    hh10_now = max(highs[-10:])
    ll10_now = min(lows[-10:])
    hh250_now = max(highs[-250:])
    tight_now = (hh10_now - ll10_now) < 3.6 * atrs[-1]
    near_high = last_c >= 0.90 * hh250_now
    trend_now = (last_c > ema200[-1]) and (ema50[-1] > ema200[-1] * 0.98) and (ema20[-1] >= ema50[-1] * 0.98)
    from_high = round(((last_c / max(hh250_now, 1.0)) - 1.0) * 100.0, 1)

    setup_state: Dict[str, Any] = {
        "state": "NONE",
        "trend": trend_now,
        "near_high": near_high,
        "tight": tight_now,
        "from_high": from_high,
        "mkt_up": mkt_up,
    }
    if trades and trades[-1]["status"] == "OPEN":
        t_open = trades[-1]
        setup_state.update({
            "state": "OPEN",
            "p_in": t_open["p_in"],
            "stop": t_open["stop"],
            "target": t_open["target"] or round(t_open["p_in"] + 3 * (t_open["p_in"] - t_open["stop"]), 2),
        })
    elif trend_now and (near_high or tight_now):
        trig = round(hh10_now + 0.05, 2)
        stp = round(ll10_now - 0.3 * atrs[-1], 2)
        r_now = max(trig - stp, trig * 0.015)
        tgt = round(trig + 3.0 * r_now, 2)
        setup_state.update({
            "state": "FORMING",
            "trigger": trig,
            "stop": stp,
            "target": tgt,
            "dist_pct": round(((trig / max(last_c, 1.0)) - 1.0) * 100.0, 2),
        })

    closed = [t for t in trades if t["status"] == "CLOSED"]
    win_rate = round((sum(1 for t in closed if t["R"] > 0) / len(closed)) * 100.0, 1) if closed else None
    avg_r = round(sum(t["R"] for t in closed) / len(closed), 2) if closed else None
    tot_r = round(sum(t["R"] for t in closed), 1)
    tot_pct = round(sum(t["pct"] for t in closed), 1)
    avg_days = round(sum(t["days"] for t in closed) / len(closed), 1) if closed else 0

    return {
        "status": "success",
        "sym": sym,
        "strat": strat,
        "exit_mode": exit_mode,
        "cost_pct": 0.12,
        "state": setup_state,
        "summary": {
            "trades": len(closed),
            "open_count": sum(1 for t in trades if t["status"] == "OPEN"),
            "win_rate": win_rate,
            "avg_r": avg_r,
            "total_r": tot_r,
            "total_pct": tot_pct,
            "avg_days": avg_days,
        },
        "trades": list(reversed(trades[-25:])),
    }


# =====================================================================
# 7. PLAIN-LANGUAGE COMPANY RESEARCH NOTE + SWOT
# =====================================================================
def _fetch_wiki_summary(name: str) -> Optional[Dict[str, str]]:
    if not name:
        return None
    short = name.replace("Limited", "").replace("Ltd.", "").replace("Ltd", "").strip()
    try:
        s_url = "https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=3&srsearch=" + urllib.parse.quote(f"{short} company India")
        r = requests.get(s_url, headers=UA_HEADER, timeout=4)
        if r.status_code != 200:
            return None
        hits = (r.json().get("query") or {}).get("search") or []
        words = [w for w in short.lower().split() if len(w) > 2][:3]
        for h in hits:
            title = h.get("title", "")
            if words and not any(w in title.lower() for w in words):
                continue
            sum_url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"))
            p = requests.get(sum_url, headers=UA_HEADER, timeout=4)
            if p.status_code == 200:
                pj = p.json()
                ext = pj.get("extract") or ""
                if ext:
                    sents = ext.split(". ")
                    return {
                        "title": title,
                        "text": ". ".join(sents[:3]) + ("." if len(sents) >= 3 and not sents[2].endswith(".") else ""),
                        "url": ((pj.get("content_urls") or {}).get("desktop") or {}).get("page", ""),
                    }
    except Exception:
        return None
    return None


def _fetch_nse_fundamentals(sym: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {"quarters": [], "pe": None, "sector_pe": None, "high52": None, "low52": None}
    try:
        sess = requests.Session()
        sess.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://www.nseindia.com/get-quotes/equity?symbol={sym}",
        })
        sess.get("https://www.nseindia.com", timeout=3)
        q_res = sess.get(f"https://www.nseindia.com/api/quote-equity?symbol={urllib.parse.quote(sym)}", timeout=4)
        if q_res.status_code == 200:
            qd = q_res.json()
            meta = qd.get("metadata") or {}
            pi = qd.get("priceInfo") or {}
            wh = (pi.get("weekHighLow") or {})
            out["pe"] = meta.get("pdSymbolPe")
            out["sector_pe"] = meta.get("pdSectorPe")
            out["high52"] = wh.get("max")
            out["low52"] = wh.get("min")
        f_res = sess.get(
            f"https://www.nseindia.com/api/NextApi/apiClient/GetQuoteApi?functionName=getIntegratedFilingData&symbol={urllib.parse.quote(sym)}",
            timeout=4,
        )
        if f_res.status_code == 200 and isinstance(f_res.json(), list):
            qs = []
            for row in f_res.json()[:8]:
                q_lbl = row.get("gfrQuaterEnded")
                inc = row.get("gfrTotalIncome")
                pat = row.get("gfrNetProLoss")
                if q_lbl and (inc is not None or pat is not None):
                    try:
                        inc_cr = round(float(str(inc).replace(",", "")) / 100.0, 1) if inc else None
                        pat_cr = round(float(str(pat).replace(",", "")) / 100.0, 1) if pat else None
                        qs.append({"label": q_lbl, "income_cr": inc_cr, "profit_cr": pat_cr})
                    except Exception:
                        pass
            out["quarters"] = qs[:6]
    except Exception:
        pass
    return out


SECTOR_DRIVERS = {
    "BANK": [("inr", -1, "Rupee stability supports FII bank flows"), ("us", 1, "Global risk-on lifts large private banks")],
    "PSU BANK": [("us", 1, "Domestic credit cycle & bond yields drive treasury gains")],
    "NBFC": [("oil", -1, "Lower energy inflation eases RBI rate trajectory"), ("us", 1, "Global liquidity lowers wholesale funding stress")],
    "IT": [("us", 1, "US Enterprise & BFSI tech spend drives deal wins"), ("inr", 1, "Weaker Rupee expands offshore EBIT margins")],
    "OIL & GAS": [("oil", -1, "Crude volatility compresses marketing margins for OMCs")],
    "METAL": [("metals", 1, "Rising global copper/base metals signal industrial demand"), ("inr", 1, "USD strength supports export realizations")],
    "PHARMA": [("inr", 1, "US generic export revenue gains from stronger USD"), ("us", 1, "USFDA compliance & Specialty demand")],
    "AUTO": [("oil", -1, "Lower fuel cost boosts vehicle demand"), ("metals", -1, "Steel/aluminum input inflation affects margins")],
    "DEFENCE": [("us", 1, "Domestic capex & sovereign defence order books decouple earnings")],
}


def build_research_note_payload(symbol: str, universe: List[Dict[str, Any]], fresh: bool = False) -> Dict[str, Any]:
    sym = symbol.upper().strip().replace(".NS", "")
    now = time.time()
    if not fresh and sym in _RESEARCH_CACHE and now - _RESEARCH_CACHE[sym]["ts"] < 1800.0:
        return _RESEARCH_CACHE[sym]["data"]

    stock = next((x for x in universe if x["symbol"] == sym), None)
    if not stock:
        return {"status": "error", "message": f"{sym} not found in 218 F&O universe"}

    sm_sec = classify_sm_sector(sym, stock.get("sector", ""))
    wiki = _fetch_wiki_summary(stock.get("company_name", sym))
    nse_f = _fetch_nse_fundamentals(sym)
    mac = _get_macro_drivers()

    peers = [
        {
            "symbol": p["symbol"],
            "cmp": p["cmp"],
            "chg_pct": p.get("chg_pct", 0),
            "ret5": p.get("ret5", 0),
            "ret20": p.get("ret20", 0),
            "rsi": p.get("rsi", 50),
            "rvol": p.get("rvol", 1.0),
        }
        for p in universe
        if classify_sm_sector(p["symbol"], p.get("sector", "")) == sm_sec and p["symbol"] != sym
    ]
    peers.sort(key=lambda x: x["ret20"], reverse=True)

    sec_all = [p for p in universe if classify_sm_sector(p["symbol"], p.get("sector", "")) == sm_sec]
    sec_ret20 = round(sum(float(p.get("ret20", 0)) for p in sec_all) / max(len(sec_all), 1), 2)
    nb = _get_nifty_benchmarks()
    sec_rel = round(sec_ret20 - nb["ret_20d"], 2)

    cmp = float(stock.get("cmp", 0))
    ema20 = float(stock.get("ema20", cmp))
    ema50 = float(stock.get("ema50", cmp))
    h60 = float(stock.get("h60", cmp))
    rsi = float(stock.get("rsi", 50))
    rvol = float(stock.get("rvol", 1.0))
    rs20 = float(stock.get("rs_20d", 0.0))
    ret20 = float(stock.get("ret20", 0.0))
    atr_pct = float(stock.get("atr_pct", 2.0))

    trend_score = 9.0 if (cmp > ema20 > ema50) else (6.5 if cmp > ema50 else 3.5)
    mom_score = min(10.0, max(1.0, 5.0 + rs20 * 0.35 + (rvol - 1.0) * 1.2))
    sec_score = min(10.0, max(1.0, 5.5 + sec_rel * 0.3))
    risk_score = min(10.0, max(2.0, 9.0 - max(atr_pct - 1.5, 0) * 1.4))
    total_score = round((trend_score * 0.35 + mom_score * 0.30 + sec_score * 0.20 + risk_score * 0.15) * 10)
    grade = "A" if total_score >= 78 else ("B" if total_score >= 62 else ("C" if total_score >= 46 else "D"))

    drivers = []
    for fac_key, eff, why in SECTOR_DRIVERS.get(sm_sec, [("us", 1, "Broad equity market risk appetite"), ("inr", -1, "FII currency flow sensitivity")]):
        reading = mac.get(fac_key)
        push = "NEUTRAL"
        if reading and reading.get("chg3m") is not None and abs(reading["chg3m"]) >= 2.0:
            sign = 1 if reading["chg3m"] > 0 else -1
            push = "TAILWIND" if (sign * eff) > 0 else "HEADWIND"
        drivers.append({"factor": fac_key.upper(), "why": why, "reading": reading, "push": push})

    strengths, weaknesses, opportunities, threats = [], [], [], []
    if cmp > ema20 > ema50:
        strengths.append(f"Primary Stage-2 Uptrend: Trading above both 20 EMA (₹{ema20}) and 50 EMA (₹{ema50}).")
    if rs20 >= 4.0:
        strengths.append(f"Strong Relative Strength: Outperformed Nifty 50 by +{rs20}% over the last 20 sessions.")
    if rvol >= 1.5:
        strengths.append(f"Institutional Participation: Relative volume surged {rvol}x above its 20-day average.")
    if float(stock.get("pct_h60", -99)) >= -3.0:
        strengths.append(f"Trading near 60-Day High (₹{h60}), showing tight overhead supply absorption.")

    if cmp < ema20:
        weaknesses.append(f"Short-Term Weakness: Price slipped below its 20 EMA anchor (₹{ema20}).")
    if rsi < 42:
        weaknesses.append(f"Weak Momentum Breadth: RSI at {rsi} reflects distribution pressure.")
    if rs20 <= -5.0:
        weaknesses.append(f"Lagging Nifty 50 by {rs20}% over the past 20 trading sessions.")
    if atr_pct >= 3.6:
        weaknesses.append(f"Elevated Daily Swings ({atr_pct}% ATR), requiring wider stop-loss buffers.")

    if sec_rel >= 2.0:
        opportunities.append(f"Sector Rotation Tailwind: {sm_sec} outperformed Nifty by +{sec_rel}% over 1 month.")
    if stock.get("nr7") or stock.get("inside_bar"):
        opportunities.append("NR7 / Inside Bar Volatility Compression signals an imminent directional expansion.")
    if stock.get("buildup") in ("LONG_BUILD", "SHORT_COVER"):
        opportunities.append(f"Derivatives Positioning shows {stock['buildup'].replace('_', ' ').title()} activity.")

    for d in drivers:
        if d["push"] == "TAILWIND":
            opportunities.append(f"Macro Tailwind ({d['factor']}): {d['why']}.")
        elif d["push"] == "HEADWIND":
            threats.append(f"Macro Headwind ({d['factor']}): {d['why']}.")
    if sec_rel <= -2.5:
        threats.append(f"Sector Drag: {sm_sec} has lagged Nifty by {abs(sec_rel)}% over 20 sessions.")
    if rsi >= 75:
        threats.append(f"Short-Term Overbought Zone (RSI {rsi}) increases mean-reversion risk near resistance.")

    plain_summary = [
        f"{stock.get('company_name', sym)} ({sym}) operates in NSE's {sm_sec} segment (F&O Lot Size: {stock.get('lot_size', '--')}).",
        f"Currently trading at ₹{cmp} ({stock.get('chg_pct', 0):+}% today), positioned {'above' if cmp >= ema20 else 'below'} its 20 EMA (₹{ema20}) with RSI {rsi} and 20D Relative Strength of {rs20:+}% vs Nifty.",
    ]
    if sec_rel != 0:
        plain_summary.append(
            f"Over the last 20 sessions, the {sm_sec} basket has {'beaten' if sec_rel > 0 else 'lagged'} Nifty 50 by {abs(sec_rel):.1f} percentage points."
        )

    payload = {
        "status": "success",
        "symbol": sym,
        "company_name": stock.get("company_name", sym),
        "sm_sector": sm_sec,
        "cmp": cmp,
        "chg_pct": stock.get("chg_pct", 0),
        "summary": plain_summary,
        "wiki": wiki,
        "nse": nse_f,
        "technicals": {
            "ema20": ema20, "ema50": ema50, "h20": stock.get("h20"), "l20": stock.get("l20"),
            "h60": h60, "rsi": rsi, "rvol": rvol, "atr_pct": atr_pct,
            "rs_5d": stock.get("rs_5d"), "rs_20d": rs20, "ret5": stock.get("ret5"), "ret20": ret20,
            "buildup": stock.get("buildup"),
        },
        "scores": {
            "Trend & Price Structure": round(trend_score, 1),
            "Relative Alpha & Volume": round(mom_score, 1),
            "Sector Breadth Tailwind": round(sec_score, 1),
            "Volatility Stability": round(risk_score, 1),
        },
        "total": total_score,
        "grade": grade,
        "macro_drivers": drivers,
        "sector_rel_20d": sec_rel,
        "peers": peers[:8],
        "swot": {
            "Strengths": strengths or ["Neutral price structure currently consolidating."],
            "Weaknesses": weaknesses or ["No major technical breakdown visible on daily bars."],
            "Opportunities": opportunities or ["Watch for fresh volume expansion above 20D pivot."],
            "Threats": threats or ["Broad market volatility remains primary risk."],
        },
    }
    _RESEARCH_CACHE[sym] = {"ts": now, "data": payload}
    return payload
