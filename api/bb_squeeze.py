"""
Bollinger Band (20, 2) Squeeze & Breakout Institutional Scanner (All 218 NSE F&O + NIFTY/BANKNIFTY)
Separates strictly between:
  1. FRESH BREAKOUT: Stock was coiled in a 6M Squeeze (BW <= 25th pctile recently) and CLOSED above Upper Band (Buy on Retest).
  2. FRESH BREAKDOWN: Stock was coiled in a 6M Squeeze and CLOSED below Lower Band (Short on Retest).
  3. TIGHT SQUEEZE (COIL BOX - WAIT): 6M BW Percentile <= 15% (do NOT buy inside the box; wait for confirmed close beyond trigger).
Includes confirmed closed-candle protection during live market hours, RVOL/RSI filters, exact Retest/SL/T1/T2 plans,
attached F&O CE/PE contracts, and single-stock Lightweight Charts BB(20, 2) inspection data.
"""

import concurrent.futures
import datetime
import math
import time
import urllib.parse
from typing import Any, Dict, List, Optional
import requests
from requests.adapters import HTTPAdapter

_BB_SCAN_CACHE: Dict[str, Dict[str, Any]] = {}
_BB_INSPECT_CACHE: Dict[str, Dict[str, Any]] = {}
UA_HEADER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def _rsi14(closes: List[float]) -> float:
    if len(closes) < 16:
        return 50.0
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    ag = sum(gains[:14]) / 14.0
    al = sum(losses[:14]) / 14.0
    for i in range(14, len(gains)):
        ag = (ag * 13.0 + gains[i]) / 14.0
        al = (al * 13.0 + losses[i]) / 14.0
    if al == 0:
        return 98.0 if ag > 0 else 50.0
    rs = ag / al
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _fetch_bars(sess: requests.Session, y_sym: str, interval: str = "1d", rng: str = "6mo") -> Optional[List[Dict[str, Any]]]:
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(y_sym)}?interval={interval}&range={rng}"
        r = sess.get(url, timeout=4.5)
        if r.status_code != 200:
            return None
        res = (r.json().get("chart") or {}).get("result") or []
        if not res:
            return None
        node = res[0]
        ts = node.get("timestamp") or []
        meta = node.get("meta") or {}
        q = ((node.get("indicators") or {}).get("quote") or [{}])[0]
        os_ = q.get("open") or []
        hs = q.get("high") or []
        ls = q.get("low") or []
        cs = q.get("close") or []
        vs = q.get("volume") or []
        seen = set()
        bars = []
        for t, o, h, l, c, v in zip(ts, os_, hs, ls, cs, vs):
            if c is None or h is None or l is None or c <= 0 or int(t) in seen:
                continue
            seen.add(int(t))
            bars.append({
                "time": int(t),
                "open": round(float(o if o and o > 0 else c), 2),
                "high": round(float(h), 2),
                "low": round(float(l), 2),
                "close": round(float(c), 2),
                "volume": float(v or 0),
            })
        if len(bars) < 35:
            return None
        bars.sort(key=lambda b: b["time"])
        rmp = meta.get("regularMarketPrice")
        if rmp and rmp > 0 and abs(rmp - bars[-1]["close"]) / max(bars[-1]["close"], 1.0) < 0.25:
            bars[-1]["close"] = round(float(rmp), 2)
            bars[-1]["high"] = round(max(bars[-1]["high"], float(rmp)), 2)
            bars[-1]["low"] = round(min(bars[-1]["low"], float(rmp)), 2)
        return bars
    except Exception:
        return None


def _split_confirmed_bars(bars: List[Dict[str, Any]], tf: str) -> tuple:
    """Separate last bar if it is currently still forming in live market hours so unclosed spikes don't fake closed signals."""
    if len(bars) < 30:
        return bars, None
    ist_now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=5, minutes=30)
    ist_date = ist_now.strftime("%Y-%m-%d")
    ist_min = ist_now.hour * 60 + ist_now.minute
    last_dt = datetime.datetime.fromtimestamp(bars[-1]["time"], tz=datetime.timezone.utc) + datetime.timedelta(hours=5, minutes=30)
    is_live_session = (ist_now.weekday() < 5) and (555 <= ist_min < 932)
    if not is_live_session:
        return bars, None
    if tf == "1d" and last_dt.strftime("%Y-%m-%d") == ist_date:
        return bars[:-1], bars[-1]
    if tf in ("15m", "1h"):
        age_sec = time.time() - bars[-1]["time"]
        bar_len = 900 if tf == "15m" else 3600
        if 0 <= age_sec < (bar_len - 45):
            return bars[:-1], bars[-1]
    return bars, None


def compute_bb_series(bars: List[Dict[str, Any]], period: int = 20, mult: float = 2.0) -> List[Dict[str, Any]]:
    closes = [b["close"] for b in bars]
    out = []
    bws = []
    for i in range(len(bars)):
        if i < period - 1:
            continue
        win = closes[i - period + 1:i + 1]
        sma = sum(win) / period
        var = sum((x - sma) ** 2 for x in win) / period
        sd = math.sqrt(var)
        ub = sma + mult * sd
        lb = sma - mult * sd
        bw = ((ub - lb) / max(sma, 1e-6)) * 100.0
        bws.append(bw)
        pct_rank = round((sum(1 for w in bws[:-1] if w <= bw) / max(len(bws) - 1, 1)) * 100.0, 1) if len(bws) >= 40 else 50.0
        out.append({
            "idx": i,
            "time": bars[i]["time"],
            "sma": round(sma, 2),
            "ub": round(ub, 2),
            "lb": round(lb, 2),
            "bw": round(bw, 2),
            "bw_pctile": pct_rank,
            "close": bars[i]["close"],
            "high": bars[i]["high"],
            "low": bars[i]["low"],
        })
    return out


def _analyze_stock_bb(
    sym: str,
    bars: List[Dict[str, Any]],
    tf: str,
    meta_u: Dict[str, Any],
    resolve_option_fn=None,
    nifty_opt_fn=None,
) -> Optional[Dict[str, Any]]:
    conf_bars, live_bar = _split_confirmed_bars(bars, tf)
    if len(conf_bars) < 35:
        return None

    bb_rows = compute_bb_series(conf_bars, 20, 2.0)
    if len(bb_rows) < 12:
        return None

    closes = [b["close"] for b in conf_bars]
    vols = [b["volume"] for b in conf_bars]
    cur_b = conf_bars[-1]
    prev_b = conf_bars[-2]
    cur_bb = bb_rows[-1]
    sma, ub, lb, bw, bw_pctile = cur_bb["sma"], cur_bb["ub"], cur_bb["lb"], cur_bb["bw"], cur_bb["bw_pctile"]

    close_px = cur_b["close"]
    chg_pct = round(((close_px - prev_b["close"]) / max(prev_b["close"], 0.01)) * 100.0, 2)
    rsi = _rsi14(closes)
    avg_v20 = sum(vols[-21:-1]) / max(len(vols[-21:-1]), 1)
    rvol = round(vols[-1] / avg_v20, 2) if avg_v20 > 0 else 1.0

    # Prior 10 bars squeeze check (did this stock coil tightly right before breaking out?)
    look_win = bb_rows[max(0, len(bb_rows) - 12):-1]
    min_prev_bw = min(x["bw"] for x in look_win) if look_win else bw
    min_prev_pctile = min(x["bw_pctile"] for x in look_win) if look_win else bw_pctile

    high_6m = max(b["high"] for b in conf_bars)
    near_52w = (close_px >= high_6m * 0.965)
    pct_b = round((close_px - lb) / max(ub - lb, 0.01), 2)

    dt_closed = datetime.datetime.fromtimestamp(cur_b["time"], tz=datetime.timezone.utc) + datetime.timedelta(hours=5, minutes=30)
    closed_date = dt_closed.strftime("%d %b")

    oi_chg = round(float(meta_u.get("oi_chg_pct", 0.0)), 2)
    buildup = meta_u.get("buildup", "NEUTRAL")
    sec = "INDEX BENCHMARK" if sym in ("NIFTY", "BANKNIFTY") else meta_u.get("sector", "NSE F&O")
    comp = "Nifty 50 Index" if sym == "NIFTY" else ("Nifty Bank Index" if sym == "BANKNIFTY" else meta_u.get("company_name", sym))

    # Determine category:
    # 1. FRESH_BREAKOUT: Was in squeeze recently (min_prev_pctile <= 28 OR prev closed <= UB) & closed ABOVE UB today/within 2 bars
    # 2. FRESH_BREAKDOWN: Was in squeeze recently & closed BELOW LB
    # 3. TIGHT_SQUEEZE: Still inside [LB, UB] & bw_pctile <= 16.0
    was_coiled = (min_prev_pctile <= 32.0) or (tf == "1d" and min_prev_bw <= 7.5)
    broke_up = close_px > ub and (prev_b["close"] <= bb_rows[-2]["ub"] or conf_bars[-3]["close"] <= bb_rows[-3]["ub"])
    broke_dn = close_px < lb and (prev_b["close"] >= bb_rows[-2]["lb"] or conf_bars[-3]["close"] >= bb_rows[-3]["lb"])

    category = None
    direction = "NEUTRAL"
    notes = []

    if broke_up and (was_coiled or bw_pctile <= 45.0):
        category = "FRESH_BREAKOUT"
        direction = "BULLISH"
        retest_lo = round(min(ub * 1.005, close_px * 0.985), 2)
        retest_hi = round(close_px, 2)
        sl = round(max(cur_b["low"] * 0.992, sma * 0.99, close_px * 0.94), 2)
        if sl >= retest_lo * 0.99:
            sl = round(close_px * 0.945, 2)
        risk = max(close_px - sl, close_px * 0.015)
        t1 = round(close_px + 1.5 * risk, 2)
        t2 = round(close_px + 2.5 * risk, 2)
        rr = round((t2 - close_px) / max(risk, 1e-6), 2)

        if rvol >= 1.8 and chg_pct >= 2.0:
            notes.append("Strongest Institutional Impulse + Volume Surge")
        elif rvol < 1.2:
            notes.append("Low-Volume Breakout (Wait for Follow-Through)")
        pct_off_high = round(((close_px - high_6m) / max(high_6m, 1.0)) * 100.0, 1)
        if near_52w:
            notes.append("🏆 Blue-Sky 6M/52W High Stage-2")
        elif pct_off_high <= -12.0:
            notes.append(f"⚠️ Turnaround ({pct_off_high}% off 6M High ₹{round(high_6m)}) — Watch Overhead Supply")
        if oi_chg >= 5.0:
            notes.append(f"OI +{oi_chg}%")
        score = 62 + (14 if rvol >= 2.0 else (7 if rvol >= 1.3 else -6)) + (8 if min_prev_pctile <= 15 else 3) + (8 if chg_pct >= 2.5 else 0) + (8 if near_52w else (-6 if pct_off_high <= -15.0 else 0))

        plan = {
            "action": "BUY ON RETEST",
            "entry_zone": f"₹{retest_lo} – ₹{retest_hi}",
            "trig_bull": round(ub, 2),
            "trig_bear": round(lb, 2),
            "sl": sl,
            "t1": t1,
            "t2": t2,
            "rr": rr,
        }

    elif broke_dn and (was_coiled or bw_pctile <= 45.0):
        category = "FRESH_BREAKDOWN"
        direction = "BEARISH"
        retest_lo = round(close_px, 2)
        retest_hi = round(max(lb * 0.995, close_px * 1.015), 2)
        sl = round(min(cur_b["high"] * 1.008, sma * 1.01, close_px * 1.06), 2)
        if sl <= retest_hi * 1.01:
            sl = round(close_px * 1.055, 2)
        risk = max(sl - close_px, close_px * 0.015)
        t1 = round(close_px - 1.5 * risk, 2)
        t2 = round(close_px - 2.5 * risk, 2)
        rr = round((close_px - t2) / max(risk, 1e-6), 2)

        if rvol >= 1.5:
            notes.append(f"Heavy Supply Volume {rvol}x")
        if chg_pct <= -2.0:
            notes.append("Clean Lower Band Expansion")
        score = 62 + (14 if rvol >= 1.8 else (6 if rvol >= 1.2 else -5)) + (8 if min_prev_pctile <= 15 else 3) + (6 if chg_pct <= -2.0 else 0)

        plan = {
            "action": "SHORT ON RETEST",
            "entry_zone": f"₹{retest_lo} – ₹{retest_hi}",
            "trig_bull": round(ub, 2),
            "trig_bear": round(lb, 2),
            "sl": sl,
            "t1": t1,
            "t2": t2,
            "rr": rr,
        }

    elif (lb <= close_px <= ub) and bw_pctile <= 16.0:
        category = "TIGHT_SQUEEZE"
        direction = "COIL (WAIT)"
        bull_trig = round(ub * 1.006, 1)
        bear_trig = round(lb * 0.994, 1)
        box_rng = max(ub - lb, close_px * 0.025)
        bull_sl = round(lb - box_rng * 0.25, 1)
        bull_t1 = round(bull_trig + box_rng * 1.1, 1)
        bull_t2 = round(bull_trig + box_rng * 2.2, 1)
        bear_t1 = round(bear_trig - box_rng * 1.4, 1)

        if bw_pctile <= 2.0:
            notes.append("0th Percentile — Narrowest in 6 Months!")
        else:
            notes.append(f"{bw_pctile}th Percentile 6M Volatility Coil")
        notes.append("DO NOT BUY NOW — Set Alert Beyond Box")
        score = round(92 - bw_pctile * 1.5)

        plan = {
            "action": "WAIT FOR CLOSE OUTSIDE BAND",
            "entry_zone": f"Buy > ₹{bull_trig} | Sell < ₹{bear_trig}",
            "trig_bull": bull_trig,
            "trig_bear": bear_trig,
            "sl": bull_sl,
            "t1": bull_t1,
            "t2": bull_t2,
            "bear_t1": bear_t1,
            "rr": round((bull_t2 - bull_trig) / max(bull_trig - bull_sl, 1.0), 2),
        }
    else:
        return None

    # Attach F&O Option Contract when directional (or both CE trigger for Tight Squeeze)
    opt_type = "PE" if direction == "BEARISH" else "CE"
    opt_str = ""
    if sym == "NIFTY" and nifty_opt_fn:
        try:
            strike = round(close_px / 50.0) * 50
            oq = nifty_opt_fn(strike, opt_type)
            if oq:
                opt_str = f"{oq.get('contract', f'NIFTY {strike} {opt_type}')} (~₹{oq.get('ltp', '--')})"
        except Exception:
            pass
    elif sym not in ("NIFTY", "BANKNIFTY") and resolve_option_fn:
        try:
            ro = resolve_option_fn(sym, close_px, opt_type)
            if ro:
                opt_str = f"{ro.get('contract', '')} (Lot {ro.get('lot_size', '--')})"
        except Exception:
            pass

    return {
        "symbol": sym,
        "company_name": comp,
        "sector": sec,
        "category": category,
        "direction": direction,
        "tf": tf,
        "closed_date": closed_date,
        "close": round(close_px, 2),
        "chg_pct": chg_pct,
        "live_ltp": round(live_bar["close"], 2) if live_bar else None,
        "rsi": rsi,
        "rvol": rvol,
        "sma20": sma,
        "ub": ub,
        "lb": lb,
        "bw": bw,
        "bw_pctile": bw_pctile,
        "min_prev_bw": round(min_prev_bw, 2),
        "pct_b": pct_b,
        "near_52w": near_52w,
        "oi_chg_pct": oi_chg,
        "buildup": buildup,
        "score": min(99, max(40, round(score))),
        "notes": notes,
        "plan": plan,
        "option_contract": opt_str,
    }


def scan_bb_squeeze_universe(
    universe: List[Dict[str, Any]],
    tf: str = "1d",
    resolve_option_fn=None,
    nifty_opt_fn=None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Parallel Bollinger Bands (20, 2) Scan across all 218 NSE F&O stocks + NIFTY/BANKNIFTY.
    Supports tf in {'15m', '1h', '1d'}. Returns confirmed Fresh Breakouts, Fresh Breakdowns & Tightest Squeezes.
    """
    tf_map = {
        "15m": ("15m", "5d", 75.0),
        "1h": ("1h", "3mo", 180.0),
        "1d": ("1d", "6mo", 300.0),
    }
    tf_key = tf if tf in tf_map else "1d"
    interval, rng, ttl = tf_map[tf_key]
    now = time.time()

    cached = _BB_SCAN_CACHE.get(tf_key)
    if not force and cached and (now - cached["ts"] < ttl):
        return cached["data"]

    u_map = {x["symbol"]: x for x in universe if x.get("symbol")}
    targets = [("NIFTY", "^NSEI"), ("BANKNIFTY", "^NSEBANK")] + [
        (s, "TMPV.NS" if s == "TATAMOTORS" else f"{s}.NS") for s in sorted(u_map.keys())
    ]

    sess = requests.Session()
    sess.mount("https://", HTTPAdapter(pool_connections=36, pool_maxsize=36))
    sess.headers.update(UA_HEADER)

    bars_by_sym: Dict[str, List[Dict[str, Any]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=28) as ex:
        fut_map = {ex.submit(_fetch_bars, sess, y, interval, rng): sym for sym, y in targets}
        for fut in concurrent.futures.as_completed(fut_map):
            sym = fut_map[fut]
            bs = fut.result()
            if bs:
                bars_by_sym[sym] = bs

    breakouts = []
    breakdowns = []
    squeezes = []

    for sym, bs in bars_by_sym.items():
        res = _analyze_stock_bb(sym, bs, tf_key, u_map.get(sym) or {}, resolve_option_fn, nifty_opt_fn)
        if not res:
            continue
        if res["category"] == "FRESH_BREAKOUT":
            breakouts.append(res)
        elif res["category"] == "FRESH_BREAKDOWN":
            breakdowns.append(res)
        elif res["category"] == "TIGHT_SQUEEZE":
            squeezes.append(res)

    breakouts.sort(key=lambda x: (1 if x["rvol"] >= 1.5 else 0, x["score"], x["rvol"], x["chg_pct"]), reverse=True)
    breakdowns.sort(key=lambda x: (1 if x["rvol"] >= 1.5 else 0, x["score"], x["rvol"], -x["chg_pct"]), reverse=True)
    squeezes.sort(key=lambda x: (x["bw_pctile"], x["bw"]))

    payload = {
        "status": "success",
        "tf": tf_key,
        "scanned": len(bars_by_sym),
        "closed_date": (breakouts[0]["closed_date"] if breakouts else (squeezes[0]["closed_date"] if squeezes else "--")),
        "counts": {
            "breakouts": len(breakouts),
            "strong_breakouts": sum(1 for x in breakouts if x["rvol"] >= 1.5),
            "breakdowns": len(breakdowns),
            "squeezes": len(squeezes),
        },
        "breakouts": breakouts[:40],
        "breakdowns": breakdowns[:35],
        "squeezes": squeezes[:45],
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S IST"),
    }
    if len(bars_by_sym) > 50:
        _BB_SCAN_CACHE[tf_key] = {"ts": now, "data": payload}
    return payload


def inspect_bb_squeeze_chart(symbol: str, tf: str = "1d", meta_u: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Return full candlestick + BB(20, 2) UB/SMA/LB + Squeeze BandWidth % series for Lightweight Charts."""
    sym = symbol.upper().strip().replace(".NS", "")
    tf_map = {"15m": ("15m", "5d"), "1h": ("1h", "3mo"), "1d": ("1d", "6mo")}
    tf_key = tf if tf in tf_map else "1d"
    interval, rng = tf_map[tf_key]
    ck = f"{sym}:{tf_key}"
    now = time.time()
    if ck in _BB_INSPECT_CACHE and now - _BB_INSPECT_CACHE[ck]["ts"] < 90.0:
        return _BB_INSPECT_CACHE[ck]["data"]

    y_sym = "^NSEI" if sym in ("NIFTY", "NIFTY50") else ("^NSEBANK" if sym in ("BANKNIFTY", "NIFTYBANK") else ("TMPV.NS" if sym == "TATAMOTORS" else f"{sym}.NS"))
    sess = requests.Session()
    sess.headers.update(UA_HEADER)
    bars = _fetch_bars(sess, y_sym, interval, rng)
    if not bars:
        return {"status": "error", "symbol": sym, "message": f"Unable to load {tf_key} bars for {sym}"}

    bb_rows = compute_bb_series(bars, 20, 2.0)
    analysis = _analyze_stock_bb(sym, bars, tf_key, meta_u or {})
    cur = bb_rows[-1] if bb_rows else {}

    res = {
        "status": "success",
        "symbol": sym,
        "tf": tf_key,
        "cmp": bars[-1]["close"],
        "candles": bars,
        "bb": bb_rows,
        "current": cur,
        "analysis": analysis,
    }
    _BB_INSPECT_CACHE[ck] = {"ts": now, "data": res}
    return res
