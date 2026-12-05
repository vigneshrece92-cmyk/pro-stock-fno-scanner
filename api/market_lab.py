"""
NSE Market Lab Engine (Vercel-Safe Pure Python Port of heysanjeevv/market-lab)
Integrates 4 educational analytical modules cleanly without disturbing existing scanner feeds:
  1. Smart Money Flow & Waterfall (Move-since-open, Sector chips, Angel/Spark tape)
  2. Smart-Money Concepts (SMC) Chart Engine (BOS, CHoCH, Order Blocks, FVGs, Liquidity Sweeps, VWAP)
  3. Granular NSE Sector Alpha Map (1D / 1W / 1M Sector vs Nifty + Click-to-Drilldown)
  4. Swing Lab (23-Strategy Radar + On-Demand 2Y Trade Backtester) & Plain-Language Company Research Note + SWOT
"""

import datetime
import json
import math
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple
import requests

# =====================================================================
# 1. GRANULAR NSE TRADING SECTOR TAXONOMY (from market-lab sm/feed.py)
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
# 2. MACRO & YAHOO FETCHERS (PURE PYTHON, NO NUMPY/PANDAS NEEDED)
# =====================================================================
_MACRO_CACHE = {"ts": 0.0, "data": {}}
_NIFTY_HIST_CACHE = {"ts": 0.0, "data": {}}
_SMC_CACHE: Dict[str, Dict[str, Any]] = {}
_RESEARCH_CACHE: Dict[str, Dict[str, Any]] = {}
_SM_CACHE = {"ts": 0.0, "data": None}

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
                "t": int(t),
                "o": float(o_val),
                "h": float(h),
                "l": float(l),
                "c": float(c),
                "v": float(v or 0),
            })
        if not bars:
            return None
        rmp = meta.get("regularMarketPrice")
        if rmp and rmp > 0 and abs(rmp - bars[-1]["c"]) / max(bars[-1]["c"], 1.0) < 0.25:
            bars[-1]["c"] = float(rmp)
            bars[-1]["h"] = max(bars[-1]["h"], float(rmp))
            bars[-1]["l"] = min(bars[-1]["l"], float(rmp))
        return {"meta": meta, "bars": bars}
    except Exception:
        return None


def _get_nifty_benchmarks() -> Dict[str, float]:
    now = time.time()
    if _NIFTY_HIST_CACHE["data"] and now - _NIFTY_HIST_CACHE["ts"] < 300.0:
        return _NIFTY_HIST_CACHE["data"]
    ch = _yahoo_chart("^NSEI", interval="1d", rng="3mo", timeout=5)
    out = {"ret_1d": 0.0, "ret_5d": 0.0, "ret_20d": 0.0, "price": 25893.25}
    if ch and len(ch["bars"]) >= 22:
        bs = ch["bars"]
        c_now = bs[-1]["c"]
        out["price"] = round(c_now, 2)
        out["ret_1d"] = round(((c_now - bs[-2]["c"]) / bs[-2]["c"]) * 100.0, 2)
        out["ret_5d"] = round(((c_now - bs[-6]["c"]) / bs[-6]["c"]) * 100.0, 2)
        out["ret_20d"] = round(((c_now - bs[-21]["c"]) / bs[-21]["c"]) * 100.0, 2)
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
            c_now = bs[-1]["c"]
            c_3m = bs[max(0, len(bs) - 64)]["c"]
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
# 3. SMART MONEY WATERFALL & LIVE SECTOR CHIPS
# =====================================================================
def build_smart_money_payload(
    universe: List[Dict[str, Any]],
    angel_client=None,
    nifty_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    now = time.time()
    if _SM_CACHE["data"] and now - _SM_CACHE["ts"] < 15.0:
        return _SM_CACHE["data"]

    live_quotes: Dict[str, Dict[str, Any]] = {}
    feed_source = "Universe EOD / 3M OHLCV"
    if angel_client and not angel_client.is_rate_limited():
        try:
            eq_toks = [str(x["eq_token"]) for x in universe if x.get("eq_token")]
            eq_toks = list(dict.fromkeys(eq_toks))
            for i in range(0, len(eq_toks), 50):
                q = angel_client.get_batch_quotes({"NSE": eq_toks[i:i + 50]})
                if q:
                    live_quotes.update(q)
                else:
                    break
            if live_quotes:
                feed_source = "Angel One Live (SmartAPI Full Quote)"
        except Exception:
            pass

    tiles = []
    sec_buckets: Dict[str, List[Dict[str, Any]]] = {}
    adv, dec = 0, 0

    for item in universe:
        sym = item["symbol"]
        tok = str(item.get("eq_token", ""))
        sm_sec = classify_sm_sector(sym, item.get("sector", ""))
        cmp = float(item.get("cmp", 0))
        chg_pct = float(item.get("chg_pct", 0.0))
        open_p = cmp / (1.0 + chg_pct / 100.0) if chg_pct != -100 else cmp
        high_p = cmp
        low_p = cmp
        prev_c = open_p
        trade_val_cr = 0.0

        lq = live_quotes.get(tok) if tok else None
        if lq and lq.get("ltp", 0) > 0:
            cmp = round(float(lq["ltp"]), 2)
            open_p = round(float(lq.get("open") or cmp), 2)
            high_p = round(float(lq.get("high") or cmp), 2)
            low_p = round(float(lq.get("low") or cmp), 2)
            prev_c = round(float(lq.get("close") or open_p), 2)
            if lq.get("pct_change") is not None:
                chg_pct = round(float(lq["pct_change"]), 2)
            elif prev_c > 0:
                chg_pct = round(((cmp - prev_c) / prev_c) * 100.0, 2)
            vol = float(lq.get("volume") or 0)
            if vol > 0:
                trade_val_cr = round((cmp * vol) / 1e7, 1)

        open_move = round(((cmp - open_p) / max(open_p, 0.01)) * 100.0, 2) if open_p > 0 else chg_pct
        rng_span = max(high_p - low_p, 0.01)
        range_pos = round(((cmp - low_p) / rng_span) * 100.0, 1) if high_p > low_p else 50.0

        if chg_pct >= 0:
            adv += 1
        else:
            dec += 1

        tile = {
            "symbol": sym,
            "company_name": item.get("company_name", sym),
            "sm_sector": sm_sec,
            "base_sector": item.get("sector", "Other F&O"),
            "cmp": cmp,
            "open": round(open_p, 2),
            "high": round(high_p, 2),
            "low": round(low_p, 2),
            "chg_pct": chg_pct,
            "open_move_pct": open_move,
            "range_pos": range_pos,
            "rvol": round(float(item.get("rvol", 1.0)), 2),
            "rsi": round(float(item.get("rsi", 50.0)), 1),
            "rs_5d": round(float(item.get("rs_5d", 0.0)), 2),
            "ema20_dist": round(float(item.get("ema20_dist", 0.0)), 2),
            "buildup": item.get("buildup", "NEUTRAL"),
            "oi_chg_pct": round(float(item.get("oi_chg_pct", 0.0)), 2),
            "value_cr": trade_val_cr,
        }
        tiles.append(tile)
        sec_buckets.setdefault(sm_sec, []).append(tile)

    waterfall_bull = sorted(tiles, key=lambda x: (x["open_move_pct"], x["chg_pct"], x["rvol"]), reverse=True)[:18]
    waterfall_bear = sorted(tiles, key=lambda x: (x["open_move_pct"], x["chg_pct"], -x["rvol"]))[:18]

    sector_chips = []
    for sname, members in sec_buckets.items():
        n = len(members)
        avg_open = round(sum(x["open_move_pct"] for x in members) / max(n, 1), 2)
        avg_chg = round(sum(x["chg_pct"] for x in members) / max(n, 1), 2)
        up_cnt = sum(1 for x in members if x["chg_pct"] >= 0)
        leader = max(members, key=lambda x: x["open_move_pct"])
        sector_chips.append({
            "sector": sname,
            "count": n,
            "avg_open_move": avg_open,
            "avg_chg": avg_chg,
            "up_count": up_cnt,
            "up_pct": round((up_cnt / max(n, 1)) * 100),
            "leader": leader["symbol"],
            "leader_move": leader["open_move_pct"],
        })
    sector_chips.sort(key=lambda x: (x["avg_open_move"], x["avg_chg"]), reverse=True)

    payload = {
        "feed_source": feed_source,
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S IST"),
        "breadth": {"advances": adv, "declines": dec, "total": len(tiles)},
        "nifty": {
            "price": (nifty_ctx or {}).get("price", 25893.25),
            "pct_change": (nifty_ctx or {}).get("pct_change", 0.0),
            "vix": (nifty_ctx or {}).get("vix", 14.5),
            "pcr": (nifty_ctx or {}).get("pcr", 0.90),
        },
        "sector_chips": sector_chips,
        "waterfall_bull": waterfall_bull,
        "waterfall_bear": waterfall_bear,
        "tiles": sorted(tiles, key=lambda x: abs(x["open_move_pct"]), reverse=True),
    }
    _SM_CACHE["ts"] = now
    _SM_CACHE["data"] = payload
    return payload


# =====================================================================
# 4. SMART-MONEY CONCEPTS (SMC) STRUCTURE & CHART ENGINE
# =====================================================================
def _ema_series(vals: List[float], period: int) -> List[float]:
    if not vals:
        return []
    k = 2.0 / (period + 1)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return [round(x, 2) for x in out]


def analyze_smc_chart(symbol: str = "NIFTY", tf: str = "15m") -> Dict[str, Any]:
    sym = symbol.upper().strip().replace(".NS", "")
    tf_map = {
        "5m": ("5m", "5d", 2),
        "15m": ("15m", "5d", 2),
        "1h": ("1h", "1mo", 3),
        "1d": ("1d", "6mo", 3),
    }
    interval, rng, swing_n = tf_map.get(tf, ("15m", "5d", 2))
    cache_key = f"{sym}:{interval}"
    now = time.time()
    ttl = 45.0 if interval in ("5m", "15m") else 180.0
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

    bars = ch["bars"][-140:]
    n = len(bars)
    ist_offset = 19800  # +05:30

    def _fmt_t(ts_sec: int) -> str:
        dt = datetime.datetime.fromtimestamp(ts_sec, tz=datetime.timezone.utc) + datetime.timedelta(seconds=ist_offset)
        return dt.strftime("%d %b") if interval == "1d" else dt.strftime("%d %b %H:%M")

    # Fractal swings & HH/LH/HL/LL labels
    swings = []
    last_h, last_l = None, None
    for i in range(swing_n, n - swing_n):
        hi_win = max(bars[k]["h"] for k in range(i - swing_n, i + swing_n + 1))
        lo_win = min(bars[k]["l"] for k in range(i - swing_n, i + swing_n + 1))
        if bars[i]["h"] == hi_win:
            lbl = "H" if last_h is None else ("HH" if bars[i]["h"] > last_h else "LH")
            last_h = bars[i]["h"]
            swings.append({"i": i, "conf": i + swing_n, "kind": "H", "label": lbl, "price": round(bars[i]["h"], 2), "t": bars[i]["t"]})
        if bars[i]["l"] == lo_win:
            lbl = "L" if last_l is None else ("HL" if bars[i]["l"] > last_l else "LL")
            last_l = bars[i]["l"]
            swings.append({"i": i, "conf": i + swing_n, "kind": "L", "label": lbl, "price": round(bars[i]["l"], 2), "t": bars[i]["t"]})

    # BOS / CHoCH walk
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
        c = bars[i]["c"]
        if cur_hi is not None and c > cur_hi["price"] and used_hi != cur_hi["i"]:
            ev_type = "CHoCH" if trend < 0 else "BOS"
            events.append({"i": i, "t": bars[i]["t"], "time_str": _fmt_t(bars[i]["t"]), "type": ev_type, "dir": "bull", "level": cur_hi["price"]})
            trend = 1
            used_hi = cur_hi["i"]
        elif cur_lo is not None and c < cur_lo["price"] and used_lo != cur_lo["i"]:
            ev_type = "CHoCH" if trend > 0 else "BOS"
            events.append({"i": i, "t": bars[i]["t"], "time_str": _fmt_t(bars[i]["t"]), "type": ev_type, "dir": "bear", "level": cur_lo["price"]})
            trend = -1
            used_lo = cur_lo["i"]

    last_px = round(bars[-1]["c"], 2)

    # Active Order Blocks (unbroken opposite-color candle prior to BOS/CHoCH impulse)
    obs = []
    for ev in events:
        k = ev["i"]
        s = 1 if ev["dir"] == "bull" else -1
        ob_idx = None
        for m in range(k - 1, max(k - 15, 0), -1):
            is_opp = (bars[m]["c"] < bars[m]["o"]) if s > 0 else (bars[m]["c"] > bars[m]["o"])
            if is_opp:
                ob_idx = m
                break
        if ob_idx is None:
            continue
        lo_ob, hi_ob = bars[ob_idx]["l"], bars[ob_idx]["h"]
        tested = any((bars[m]["l"] <= hi_ob if s > 0 else bars[m]["h"] >= lo_ob) for m in range(k + 1, n))
        broken = any((bars[m]["c"] < lo_ob if s > 0 else bars[m]["c"] > hi_ob) for m in range(k + 1, n))
        if not broken:
            mid = (lo_ob + hi_ob) / 2.0
            obs.append({
                "dir": "BULLISH OB" if s > 0 else "BEARISH OB",
                "lo": round(lo_ob, 2),
                "hi": round(hi_ob, 2),
                "dist_pct": round(((mid - last_px) / max(last_px, 0.01)) * 100.0, 2),
                "tested": tested,
                "from_event": ev["type"],
                "time_str": _fmt_t(bars[ob_idx]["t"]),
            })
    obs.sort(key=lambda z: abs(z["dist_pct"]))

    # Active Fair Value Gaps (unfilled 3-candle gaps)
    fvgs = []
    for i in range(2, n):
        if bars[i]["l"] > bars[i - 2]["h"]:
            lo_g, hi_g, s = bars[i - 2]["h"], bars[i]["l"], 1
        elif bars[i]["h"] < bars[i - 2]["l"]:
            lo_g, hi_g, s = bars[i]["h"], bars[i - 2]["l"], -1
        else:
            continue
        touched = any((bars[m]["l"] <= hi_g if s > 0 else bars[m]["h"] >= lo_g) for m in range(i + 1, n))
        filled = any((bars[m]["l"] <= lo_g if s > 0 else bars[m]["h"] >= hi_g) for m in range(i + 1, n))
        if not filled and (hi_g - lo_g) / max(last_px, 1.0) > 0.0012:
            mid = (lo_g + hi_g) / 2.0
            fvgs.append({
                "dir": "BULLISH FVG" if s > 0 else "BEARISH FVG",
                "lo": round(lo_g, 2),
                "hi": round(hi_g, 2),
                "status": "Touched" if touched else "Untouched",
                "dist_pct": round(((mid - last_px) / max(last_px, 0.01)) * 100.0, 2),
                "time_str": _fmt_t(bars[i]["t"]),
            })
    fvgs.sort(key=lambda z: abs(z["dist_pct"]))

    # Liquidity Levels & Sweeps (PDH / PDL / PDC / Session VWAP)
    day_map: Dict[str, List[Dict[str, Any]]] = {}
    for b in bars:
        dt = datetime.datetime.fromtimestamp(b["t"], tz=datetime.timezone.utc) + datetime.timedelta(seconds=ist_offset)
        day_map.setdefault(dt.strftime("%Y-%m-%d"), []).append(b)
    days = sorted(day_map.keys())
    today_bars = day_map[days[-1]] if days else bars
    prev_bars = day_map[days[-2]] if len(days) >= 2 else (bars[:-1] or bars)

    pdh = round(max(b["h"] for b in prev_bars), 2)
    pdl = round(min(b["l"] for b in prev_bars), 2)
    pdc = round(prev_bars[-1]["c"], 2)
    today_h = round(max(b["h"] for b in today_bars), 2)
    today_l = round(min(b["l"] for b in today_bars), 2)

    sweeps = []
    if today_h > pdh:
        if last_px < pdh:
            sweeps.append(f"Bearish PDH Liquidity Sweep (Pierced ₹{pdh}, reversed back under)")
        else:
            sweeps.append(f"PDH Breakout Accepted Above ₹{pdh}")
    if today_l < pdl:
        if last_px > pdl:
            sweeps.append(f"Bullish PDL Stop-Hunt Reclaim (Pierced ₹{pdl}, reclaimed above)")
        else:
            sweeps.append(f"PDL Breakdown Accepted Below ₹{pdl}")

    # VWAP of current session (when volume exists)
    tpv = sum(((b["h"] + b["l"] + b["c"]) / 3.0) * b["v"] for b in today_bars)
    tv = sum(b["v"] for b in today_bars)
    vwap = round(tpv / tv, 2) if tv > 0 else None

    ema20 = _ema_series([b["c"] for b in bars], 20)
    bias_str = "BULLISH STRUCTURE" if trend > 0 else ("BEARISH STRUCTURE" if trend < 0 else "CONSOLIDATING")

    res_payload = {
        "status": "success",
        "symbol": sym,
        "tf": interval,
        "price": last_px,
        "bias": bias_str,
        "vwap": vwap,
        "liquidity": {"pdh": pdh, "pdl": pdl, "pdc": pdc, "today_h": today_h, "today_l": today_l, "sweeps": sweeps},
        "structure": {"last": events[-1] if events else None, "recent_events": list(reversed(events[-8:])), "swings": swings[-12:]},
        "order_blocks": obs[:4],
        "fvgs": fvgs[:4],
        "candles": bars[-90:],
        "ema20": ema20[-90:],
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
# 6. SWING LAB: 23-STRATEGY RADAR & ON-DEMAND 2Y BACKTESTER
# =====================================================================
SWING_STRATEGY_CATALOG = [
    {"id": "vcp", "name": "VCP Tightening Break", "kind": "Trend", "desc": "Close within 8% of high, tight volatility coil < 3.6 ATR, volume breakout"},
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
        h60 = float(x.get("h60", cmp))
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

        # Classify VCP/Breakout State matching lab/swing_live.py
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
            trs.append(b["h"] - b["l"])
        else:
            pc = bars[i - 1]["c"]
            trs.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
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
    """Pulls 2Y daily bars from Yahoo (~0.3s) and runs real signal-by-signal trade backtest."""
    sym = symbol.upper().strip().replace(".NS", "")
    y_sym = "TMPV.NS" if sym == "TATAMOTORS" else f"{sym}.NS"
    ch = _yahoo_chart(y_sym, interval="1d", rng="2y", timeout=6)
    if not ch or len(ch["bars"]) < 120:
        return {"status": "error", "symbol": sym, "message": f"Insufficient 2Y history for {sym}"}

    bars = [b for b in ch["bars"] if b["v"] > 0]
    if len(bars) < 100:
        bars = ch["bars"]
    n = len(bars)
    closes = [b["c"] for b in bars]
    highs = [b["h"] for b in bars]
    lows = [b["l"] for b in bars]
    vols = [b["v"] for b in bars]
    atrs = _atr_series(bars, 14)
    ema20 = _ema_series(closes, 20)
    ema50 = _ema_series(closes, 50)
    rsis = _rsi_series(closes, 14)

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
            sig = uptrend and closes[i] >= 0.88 * hh250 and tight and closes[i] > prev_hh10 and (vols[i] >= 1.15 * vavg20)
        elif strat == "breakout20":
            sig = uptrend and closes[i] > hh20 and closes[i - 1] <= hh20
            stop_px = min(lows[max(0, i - 5):i + 1]) - 0.2 * atrs[i]
        elif strat == "breakout55":
            sig = closes[i] > hh55 and closes[i - 1] <= hh55 and ema20[i] >= ema50[i]
            stop_px = min(lows[max(0, i - 10):i + 1]) - 0.25 * atrs[i]
        elif strat == "pullback20":
            sig = uptrend and lows[i] <= ema20[i] * 1.005 and closes[i] > ema20[i] and closes[i] > bars[i]["o"]
            stop_px = min(lows[max(0, i - 3):i + 1]) - 0.2 * atrs[i]
        elif strat == "nr7":
            r7 = [highs[k] - lows[k] for k in range(i - 6, i + 1)]
            sig = uptrend and (highs[i] - lows[i]) <= min(r7) + 1e-6 and closes[i] >= ema20[i]
            stop_px = lows[i] - 0.2 * atrs[i]
        elif strat == "inside":
            sig = uptrend and highs[i] <= highs[i - 1] and lows[i] >= lows[i - 1] and closes[i] > ema20[i]
            stop_px = lows[i - 1] - 0.15 * atrs[i]
        elif strat == "pocket":
            sig = uptrend and vols[i] >= 1.6 * vavg20 and closes[i] > bars[i]["o"] and closes[i] >= ema20[i]
            stop_px = min(lows[max(0, i - 4):i + 1]) - 0.2 * atrs[i]
        elif strat == "golden":
            sig = closes[i] > ema20[i] > ema50[i] and ema20[i - 1] <= ema50[i - 1]
            stop_px = ema50[i] - 0.3 * atrs[i]
        else:  # rsi_snap / rs_leader fallback
            sig = rsis[i] <= 35.0 and rsis[i - 1] > 35.0 and closes[i] > 0.75 * max(highs[max(0, i - 250):i + 1])
            stop_px = min(lows[max(0, i - 3):i + 1]) - 0.5 * atrs[i]

        if not sig or stop_px <= 0:
            continue

        ie = i + 1
        entry = bars[ie]["o"]
        risk = entry - stop_px
        if risk <= 0 or (risk / max(entry, 1.0)) > 0.22:
            continue

        target = None
        if exit_mode == "rr3_40":
            target = entry + 3.0 * risk
        elif exit_mode == "rr2_20":
            target = entry + 2.0 * risk

        st_run = stop_px
        peak = entry
        exit_j = min(n - 1, ie + max_days - 1)
        exit_px = closes[exit_j]
        status = "OPEN" if exit_j == n - 1 else "CLOSED"

        for j in range(ie, min(n, ie + max_days)):
            peak = max(peak, highs[j])
            if lows[j] <= st_run:
                exit_j = j
                exit_px = bars[j]["o"] if bars[j]["o"] <= st_run else st_run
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
        dt_in = datetime.datetime.fromtimestamp(bars[ie]["t"], tz=datetime.timezone.utc).strftime("%Y-%m-%d")
        dt_out = datetime.datetime.fromtimestamp(bars[exit_j]["t"], tz=datetime.timezone.utc).strftime("%Y-%m-%d")
        trades.append({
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

    closed = [t for t in trades if t["status"] == "CLOSED"]
    win_rate = round((sum(1 for t in closed if t["R"] > 0) / len(closed)) * 100.0, 1) if closed else None
    avg_r = round(sum(t["R"] for t in closed) / len(closed), 2) if closed else None
    tot_r = round(sum(t["R"] for t in closed), 1)
    tot_pct = round(sum(t["pct"] for t in closed), 1)
    avg_days = round(sum(t["days"] for t in closed) / len(closed), 1) if closed else 0

    return {
        "status": "success",
        "symbol": sym,
        "strat": strat,
        "exit_mode": exit_mode,
        "cost_pct": 0.12,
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
# 7. PLAIN-LANGUAGE COMPANY RESEARCH NOTE + SWOT ENGINE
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
    """Best-effort NSE public quote + quarterly earnings (gracefully degrades on cloud IPs)."""
    out: Dict[str, Any] = {"quarters": [], "pe": None, "sector_pe": None, "mcap_cr": None, "high52": None, "low52": None}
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
    "OIL & GAS": [("oil", -1, "Crude volatility compresses marketing margins for OMCs / benefits upstream differently")],
    "METAL": [("metals", 1, "Rising global copper/base metals signal industrial demand"), ("inr", 1, "USD strength supports export realizations")],
    "PHARMA": [("inr", 1, "US generic export revenue gains from stronger USD"), ("us", 1, "USFDA compliance & Specialty demand")],
    "AUTO": [("oil", -1, "Lower fuel cost boosts passenger & commercial vehicle demand"), ("metals", -1, "Steel/aluminum input inflation affects margins")],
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

    # Peers in same granular sector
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

    # Quantitative 4-pillar scoring (0-100)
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

    # Macro driver evaluation
    drivers = []
    for fac_key, eff, why in SECTOR_DRIVERS.get(sm_sec, [("us", 1, "Broad equity market risk appetite"), ("inr", -1, "FII currency flow sensitivity")]):
        reading = mac.get(fac_key)
        push = "NEUTRAL"
        if reading and reading.get("chg3m") is not None and abs(reading["chg3m"]) >= 2.0:
            sign = 1 if reading["chg3m"] > 0 else -1
            push = "TAILWIND" if (sign * eff) > 0 else "HEADWIND"
        drivers.append({"factor": fac_key.upper(), "why": why, "reading": reading, "push": push})

    # Plain-English SWOT generation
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
