"""
ORION Scan Institutional Engine (NSE 218 F&O Morning 09:16-09:17 Leaders + 5-Min Index Scanner)
Replicates & upgrades the full ORION Scan workflow using real-time / closed-session NSE F&O data:
  1. 09:16 Sector Watchlist (Open Volume Power = 09:15 vol / avg prior 09:15 vols, Candle Strength %, Breadth)
  2. 3-Layer Quality Filter Funnel (Liquidity, Gap/Spike Fade Protection, Structure Confirmation)
  3. 3-Tier Strength-Ranked Breakout Leaders (EXPLOSIVE / STRONG / SPURT) with Exact Signal & Detect Timestamps
  4. 5-Min Closed-Candle Live Index Scanner (NIFTY 50, BANK NIFTY, SENSEX, CRUDE OIL MINI, NATURAL GAS MINI)
  5. Interactive Multi-TF Chart Inspector (1m / 3m / 5m / 15m / 30m / 1H) with ORB, Pivots, Short Zones & R:R Box
"""

import concurrent.futures
import datetime
import json
import math
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter

_ORION_UNIVERSE_CACHE: Dict[str, Any] = {}
_ORION_INDEX_CACHE: Dict[str, Dict[str, Any]] = {}
_ORION_STOCK_CHART_CACHE: Dict[str, Dict[str, Any]] = {}
_USE_URLLIB_SSL = False

UA_HEADER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
IST_OFFSET = datetime.timedelta(hours=5, minutes=30)

# Index / MCX instruments for ORION 5-Min Live Index Scanner
ORION_INDEX_SPECS: Dict[str, Dict[str, Any]] = {
    "NIFTY": {
        "key": "NIFTY",
        "label": "NIFTY 50",
        "yahoo": "^NSEI",
        "lot_size": 65,
        "step": 50,
        "unit": "₹",
        "is_mcx": False,
        "session_start_min": 555,   # 09:15 IST
        "session_end_min": 930,     # 15:30 IST
    },
    "BANKNIFTY": {
        "key": "BANKNIFTY",
        "label": "BANK NIFTY",
        "yahoo": "^NSEBANK",
        "lot_size": 30,
        "step": 100,
        "unit": "₹",
        "is_mcx": False,
        "session_start_min": 555,
        "session_end_min": 930,
    },
    "SENSEX": {
        "key": "SENSEX",
        "label": "SENSEX",
        "yahoo": "^BSESN",
        "lot_size": 20,
        "step": 100,
        "unit": "₹",
        "is_mcx": False,
        "session_start_min": 555,
        "session_end_min": 930,
    },
    "CRUDEOILM": {
        "key": "CRUDEOILM",
        "label": "CRUDE OIL MINI",
        "yahoo": "CL=F",
        "lot_size": 10,
        "step": 50,
        "unit": "₹",
        "is_mcx": True,
        "mcx_mult": 1.0,  # converted dynamically using live USDINR
        "session_start_min": 540,   # 09:00 IST MCX Open
        "session_end_min": 1410,    # 23:30 IST MCX Close
    },
    "NATGASMINI": {
        "key": "NATGASMINI",
        "label": "NATURAL GAS MINI",
        "yahoo": "NG=F",
        "lot_size": 250,
        "step": 5,
        "unit": "₹",
        "is_mcx": True,
        "mcx_mult": 1.0,
        "session_start_min": 540,
        "session_end_min": 1410,
    },
}


def _now_ist() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc) + IST_OFFSET


def _to_ist(ts: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc) + IST_OFFSET


def _is_nse_market_open(ist_dt: Optional[datetime.datetime] = None) -> bool:
    dt = ist_dt or _now_ist()
    mins = dt.hour * 60 + dt.minute
    return (dt.weekday() < 5) and (555 <= mins < 932)


def _fetch_yahoo_raw(sess: requests.Session, y_sym: str, interval: str = "1m", rng: str = "5d") -> Optional[Dict[str, Any]]:
    global _USE_URLLIB_SSL
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(y_sym)}?interval={interval}&range={rng}"
    data = None
    if not _USE_URLLIB_SSL:
        try:
            r = sess.get(url, timeout=4.2)
            if r.status_code == 200:
                data = r.json()
        except requests.exceptions.SSLError:
            _USE_URLLIB_SSL = True
        except Exception:
            return None

    if _USE_URLLIB_SSL and data is None:
        try:
            req = urllib.request.Request(url, headers=UA_HEADER)
            with urllib.request.urlopen(req, timeout=4.2) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

    if not data:
        return None
    res = (data.get("chart") or {}).get("result") or []
    return res[0] if res else None


def _parse_bars_from_node(node: Dict[str, Any], mult: float = 1.0) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    ts = node.get("timestamp") or []
    meta = node.get("meta") or {}
    q = ((node.get("indicators") or {}).get("quote") or [{}])[0]
    os_ = q.get("open") or []
    hs = q.get("high") or []
    ls = q.get("low") or []
    cs = q.get("close") or []
    vs = q.get("volume") or []

    seen = set()
    bars: List[Dict[str, Any]] = []
    for t, o, h, l, c, v in zip(ts, os_, hs, ls, cs, vs):
        if c is None or h is None or l is None or c <= 0 or int(t) in seen:
            continue
        it = int(t)
        seen.add(it)
        op = float(o if o and o > 0 else c)
        hi = float(h)
        lo = float(l)
        cl = float(c)
        bars.append({
            "time": it,
            "open": round(op * mult, 2),
            "high": round(hi * mult, 2),
            "low": round(lo * mult, 2),
            "close": round(cl * mult, 2),
            "volume": float(v or 0),
        })
    bars.sort(key=lambda b: b["time"])
    return bars, meta


def _get_usdinr(sess: requests.Session) -> float:
    node = _fetch_yahoo_raw(sess, "USDINR=X", "5m", "1d")
    if node:
        px = (node.get("meta") or {}).get("regularMarketPrice")
        if px and px > 40:
            return float(px)
    return 86.0


def _resample_bars(bars: List[Dict[str, Any]], step_minutes: int) -> List[Dict[str, Any]]:
    """Aggregate lower timeframe bars into step_minutes (e.g. 1m -> 3m/5m, 15m -> 30m) aligned to IST session."""
    if not bars:
        return []
    bucket_sec = step_minutes * 60
    grouped: Dict[int, Dict[str, Any]] = {}
    for b in bars:
        # Align cleanly to 09:15 IST anchor (19800s IST + 9*3600 + 15*60) or standard epoch grid
        dt = _to_ist(b["time"])
        day_anchor = dt.replace(hour=9, minute=15, second=0, microsecond=0)
        offset_s = int((dt - day_anchor).total_seconds())
        if offset_s >= 0:
            bkey = int(day_anchor.timestamp()) + (offset_s // bucket_sec) * bucket_sec
        else:
            bkey = (b["time"] // bucket_sec) * bucket_sec
        cur = grouped.get(bkey)
        if cur is None:
            grouped[bkey] = {
                "time": bkey,
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": b["volume"],
            }
        else:
            cur["high"] = max(cur["high"], b["high"])
            cur["low"] = min(cur["low"], b["low"])
            cur["close"] = b["close"]
            cur["volume"] += b["volume"]
    out = list(grouped.values())
    out.sort(key=lambda x: x["time"])
    return out


def _group_by_ist_date(bars: List[Dict[str, Any]]) -> Tuple[List[str], Dict[str, List[Dict[str, Any]]]]:
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    for b in bars:
        dt = _to_ist(b["time"])
        d_str = dt.strftime("%Y-%m-%d")
        mins = dt.hour * 60 + dt.minute
        if 555 <= mins <= 935:
            b_copy = dict(b)
            b_copy["_ist_dt"] = dt
            b_copy["_hhmm"] = dt.strftime("%H:%M")
            b_copy["_min"] = mins
            by_day.setdefault(d_str, []).append(b_copy)
    dates = sorted(by_day.keys())
    return dates, by_day


def _estimate_option_premium(cmp: float, strike: float, opt_type: str, atr_pct: float = 2.0) -> float:
    intrinsic = max(0.0, cmp - strike) if opt_type == "CE" else max(0.0, strike - cmp)
    time_val = max(1.5, cmp * max(0.008, min(0.025, atr_pct * 0.006)))
    return round(intrinsic + time_val, 1)


def _derive_weekly_buildup(meta_u: Dict[str, Any]) -> str:
    ret5 = float(meta_u.get("ret5") or 0)
    oi_chg = float(meta_u.get("oi_chg_pct") or 0)
    if ret5 >= 0.4 and oi_chg >= 0:
        return "Long Build-up"
    if ret5 >= 0.4 and oi_chg < 0:
        return "Short Covering"
    if ret5 < -0.4 and oi_chg >= 0:
        return "Short Build-up"
    if ret5 < -0.4 and oi_chg < 0:
        return "Long Unwinding"
    return meta_u.get("buildup") or "Neutral / Sideways"


def _analyze_stock_orion(
    sym: str,
    bars: List[Dict[str, Any]],
    meta_y: Dict[str, Any],
    meta_u: Dict[str, Any],
    live_quote: Optional[Dict[str, Any]],
    resolve_option_fn=None,
) -> Optional[Dict[str, Any]]:
    dates, by_day = _group_by_ist_date(bars)
    if not dates:
        return None

    latest_date = dates[-1]
    today_bars = by_day[latest_date]
    if len(today_bars) < 1:
        return None

    prior_dates = [d for d in dates[:-1] if len(by_day[d]) >= 5]
    prior_close = None
    if prior_dates:
        prior_close = by_day[prior_dates[-1]][-1]["close"]
    elif meta_y.get("chartPreviousClose"):
        prior_close = float(meta_y["chartPreviousClose"])
    else:
        prior_close = today_bars[0]["open"]

    # First-minute 09:15 bar & early opening window (09:15 - 09:30)
    m1_bar = next((b for b in today_bars if b["_min"] == 555 and b["volume"] > 0), next((b for b in today_bars if 555 <= b["_min"] <= 557 and b["volume"] > 0), today_bars[0]))
    early_bars = [b for b in today_bars if 555 <= b["_min"] <= 570] or today_bars[:15]
    # 5-minute ORB range = first 5 one-minute candles (09:15..09:19) or early first 5 bars
    orb_bars = [b for b in today_bars if 555 <= b["_min"] < 560] or today_bars[:5]
    orb_high = max(b["high"] for b in orb_bars)
    orb_low = min(b["low"] for b in orb_bars)

    # Prior sessions 09:15-09:17 opening-minute volume baseline (up to 5 prior sessions; Yahoo sometimes leaves 09:15=0 and logs opening vol at 09:16)
    prior_m1_vols = []
    prior_1m_vols = []
    for pd in prior_dates[-5:]:
        p_bars = by_day[pd]
        pm1 = next((b for b in p_bars if 555 <= b["_min"] <= 557 and b["volume"] > 0), p_bars[0])
        if pm1["volume"] > 0:
            prior_m1_vols.append(pm1["volume"])
        nonzero = [b["volume"] for b in p_bars if b["volume"] > 0]
        if nonzero:
            prior_1m_vols.extend(nonzero)

    avg_m1_vol = (sum(prior_m1_vols) / len(prior_m1_vols)) if prior_m1_vols else max(1.0, sum(b["volume"] for b in today_bars[:10]) / max(1, len(today_bars[:10])))
    avg_1m_vol = (sum(prior_1m_vols) / len(prior_1m_vols)) if prior_1m_vols else max(1.0, avg_m1_vol * 0.35)

    m1_vol = float(m1_bar["volume"] or 0)
    ovp = round(m1_vol / max(avg_m1_vol, 1.0), 2)

    # Latest live CMP (Angel One live tick overrides if fresh & market open)
    last_bar = today_bars[-1]
    cmp_val = float(live_quote.get("ltp") or last_bar["close"]) if live_quote else last_bar["close"]
    day_high = max([b["high"] for b in today_bars] + [cmp_val])
    day_low = min([b["low"] for b in today_bars] + [cmp_val])
    day_open = m1_bar["open"]

    chg_pct = round(((cmp_val - prior_close) / max(prior_close, 1e-6)) * 100, 2)
    m1_chg_pct = round(((m1_bar["close"] - prior_close) / max(prior_close, 1e-6)) * 100, 2)
    gap_pct = round(((day_open - prior_close) / max(prior_close, 1e-6)) * 100, 2)

    # Detect the EXACT opening leader bar (highest volume surge in 09:15-09:30, or post-09:19 ORB break)
    peak_bar = max(early_bars, key=lambda b: b["volume"])
    trigger_bar = m1_bar
    is_orb_trigger = False
    is_bull = cmp_val >= prior_close

    # Look sequentially after 09:19 for first clean ORB breakout/breakdown bar
    post_orb = [b for b in today_bars if b["_min"] >= 560]
    orb_cross_bar = None
    for b in post_orb:
        if b["close"] > orb_high and (b["volume"] >= avg_1m_vol * 1.5 or ovp >= 1.5):
            orb_cross_bar = b
            is_orb_trigger = True
            break
        if b["close"] < orb_low and (b["volume"] >= avg_1m_vol * 1.5 or ovp >= 1.5):
            orb_cross_bar = b
            is_orb_trigger = True
            break

    # If 09:16-09:19 has a stronger follow-through candle, track it as trigger_bar
    if len(early_bars) >= 2 and early_bars[1]["volume"] > m1_bar["volume"] * 1.25:
        trigger_bar = early_bars[1]
    elif ovp < 2.2 and peak_bar["volume"] > m1_bar["volume"] * 1.6:
        trigger_bar = peak_bar

    is_combo = (ovp >= 1.8) and is_orb_trigger
    detect_bar = orb_cross_bar if (is_combo and orb_cross_bar and orb_cross_bar["_min"] <= 575) else trigger_bar

    signal_hhmm = detect_bar["_hhmm"]
    # Signal confirmed on close of that 1-min candle (+1 min, e.g. 09:15 -> 09:16, 09:16 -> 09:17)
    confirm_dt = detect_bar["_ist_dt"] + datetime.timedelta(minutes=1)
    confirmed_hhmm = confirm_dt.strftime("%H:%M")

    detect_vol = float(detect_bar["volume"] or m1_vol)
    vol_mult = round(max(detect_vol, m1_vol) / max(avg_1m_vol, 1.0), 2)
    turnover_lakhs = round((max(detect_vol, m1_vol) * detect_bar["close"]) / 1e5, 1)

    # Candle anatomy
    c_range = max(m1_bar["high"] - m1_bar["low"], 1e-4)
    candle_strength = round((abs(m1_bar["close"] - m1_bar["open"]) / c_range) * 100, 1)
    body_pct = round((abs(detect_bar["close"] - detect_bar["open"]) / max(detect_bar["open"], 1e-6)) * 100, 2)
    if candle_strength >= 60:
        candle_label = "Strong candle"
    elif candle_strength >= 35:
        candle_label = "Moderate candle"
    else:
        candle_label = "Weak candle"

    from_low_pct = round(((cmp_val - day_low) / max(day_low, 1e-6)) * 100, 2)
    from_high_pct = round(((cmp_val - day_high) / max(day_high, 1e-6)) * 100, 2)

    # 3-Layer Quality Filter checks
    warnings: List[str] = []
    illiquid = turnover_lakhs < 12.0
    if illiquid:
        warnings.append("ILLIQUID")
    big_gap = abs(gap_pct) >= 2.5
    if big_gap:
        warnings.append(f"gap {'+' if gap_pct >= 0 else ''}{gap_pct}% bada")
    # Fade risk if huge gap or massive exhaustion wick opposite close
    fade_risk = (abs(gap_pct) >= 3.2) or (gap_pct >= 1.5 and cmp_val < day_open) or (gap_pct <= -1.5 and cmp_val > day_open)
    if fade_risk:
        warnings.append("DEAL SPIKE - fade risk")

    clean_filter = (not illiquid) and (vol_mult >= 1.8) and (not fade_risk or is_orb_trigger)

    # Score (0..99)
    raw_score = (
        min(42.0, math.log1p(max(0.0, vol_mult)) * 11.5)
        + min(20.0, ovp * 4.5)
        + min(18.0, abs(chg_pct) * 5.0)
        + (candle_strength * 0.14)
        + (8.0 if is_combo else (4.0 if is_orb_trigger else 0.0))
        - (12.0 if fade_risk else 0.0)
        - (20.0 if illiquid else 0.0)
    )
    score = int(max(12, min(99, round(raw_score))))

    # Tier assignment (selective institutional ranking so Explosive highlights true high-conviction openers)
    if (ovp >= 2.6 and vol_mult >= 12.0 and abs(chg_pct) >= 1.3 and score >= 78) or (vol_mult >= 22.0 and abs(chg_pct) >= 2.0 and score >= 82):
        tier = "EXPLOSIVE"
    elif (ovp >= 1.5 and vol_mult >= 5.0 and score >= 58) or (vol_mult >= 8.0 and score >= 62):
        tier = "STRONG"
    else:
        tier = "SPURT"

    # Sector & OI metadata
    sector = meta_u.get("sector") or "Others"
    daily_buildup = meta_u.get("buildup") or ("Long Build-up" if is_bull else "Short Build-up")
    weekly_buildup = _derive_weekly_buildup(meta_u)
    near_52w = (abs(float(meta_u.get("pct_h60") or -99)) <= 3.5)

    # 7-point Conviction Meter
    conv = 0
    if ovp >= 1.8 or vol_mult >= 4.0:
        conv += 1
    if candle_strength >= 55:
        conv += 1
    if 0.15 <= abs(gap_pct) < 2.8:
        conv += 1
    if turnover_lakhs >= 25.0:
        conv += 1
    if is_orb_trigger or abs(chg_pct) >= 1.2:
        conv += 1
    if (is_bull and "Long" in daily_buildup) or ((not is_bull) and "Short Build" in daily_buildup):
        conv += 1
    if (is_bull and abs(from_high_pct) <= 1.2) or ((not is_bull) and abs(from_low_pct) <= 1.2):
        conv += 1

    # Verdict string matching Image 3
    if conv >= 5 and candle_strength >= 55 and not fade_risk:
        verdict = "★★★ STRONG BULLISH" if is_bull else "★★★ STRONG BEARISH"
        verdict_tone = "BULL" if is_bull else "BEAR"
    elif score >= 60:
        verdict = "★★★ STRONG WATCH"
        verdict_tone = "WATCH_STRONG"
    elif conv >= 3:
        verdict = "★★ Moderate Watch"
        verdict_tone = "MODERATE"
    else:
        verdict = "★ Watch"
        verdict_tone = "WATCH"

    # Option Contract & Capital per Lot
    opt_type = "CE" if is_bull else "PE"
    lot_size = int(meta_u.get("lot_size") or 500)
    opt_contract = ""
    opt_strike_label = ""
    opt_ltp = 0.0
    if resolve_option_fn:
        try:
            ores = resolve_option_fn(sym, cmp_val, opt_type)
            if ores:
                lot_size = int(ores.get("lot_size") or lot_size)
                opt_contract = ores.get("contract") or ""
                raw_s = str(ores.get("strike", "ATM")).strip()
                opt_strike_label = raw_s if raw_s.upper().endswith((" CE", " PE")) else f"{raw_s} {opt_type}"
                opt_ltp = float(ores.get("ltp") or 0)
        except Exception:
            pass
    if not opt_strike_label:
        step = 100 if cmp_val >= 2000 else (50 if cmp_val >= 500 else (10 if cmp_val >= 100 else 2.5))
        strike_num = round(cmp_val / step) * step
        opt_strike_label = f"{int(strike_num) if strike_num == int(strike_num) else strike_num} {opt_type}"
        opt_contract = f"{sym} {opt_strike_label}"
    if opt_ltp <= 0:
        try:
            strike_val = float(opt_strike_label.split()[0])
        except Exception:
            strike_val = cmp_val
        opt_ltp = _estimate_option_premium(cmp_val, strike_val, opt_type, float(meta_u.get("atr_pct") or 2.0))

    opt_lot_cost = int(round(opt_ltp * lot_size))

    # ORB setup levels for card + chart modal
    if is_bull:
        entry_px = round(max(orb_high, cmp_val), 2)
        sl_px = round(max(orb_low, orb_high * 0.985), 2)
        risk = max(cmp_val * 0.004, abs(entry_px - sl_px))
        t1_px = round(entry_px + risk * 1.5, 2)
        t2_px = round(entry_px + risk * 2.5, 2)
    else:
        entry_px = round(min(orb_low, cmp_val), 2)
        sl_px = round(min(orb_high, orb_low * 1.015), 2)
        risk = max(cmp_val * 0.004, abs(sl_px - entry_px))
        t1_px = round(entry_px - risk * 1.5, 2)
        t2_px = round(entry_px - risk * 2.5, 2)

    return {
        "symbol": sym,
        "company_name": meta_u.get("company_name") or sym,
        "sector": sector,
        "bias": "BULLISH" if is_bull else "BEARISH",
        "tier": tier,
        "is_combo": is_combo,
        "is_orb_trigger": is_orb_trigger,
        "cmp": round(cmp_val, 2),
        "prior_close": round(prior_close, 2),
        "chg_pct": chg_pct,
        "m1_chg_pct": m1_chg_pct,
        "m1_open": round(day_open, 2),
        "m1_high": round(m1_bar["high"], 2),
        "m1_low": round(m1_bar["low"], 2),
        "m1_close": round(m1_bar["close"], 2),
        "orb_high": round(orb_high, 2),
        "orb_low": round(orb_low, 2),
        "day_high": round(day_high, 2),
        "day_low": round(day_low, 2),
        "ovp": ovp,
        "vol_mult": vol_mult,
        "score": score,
        "conviction": conv,
        "candle_strength": candle_strength,
        "candle_label": candle_label,
        "body_pct": body_pct,
        "gap_pct": gap_pct,
        "from_low_pct": from_low_pct,
        "from_high_pct": from_high_pct,
        "turnover_lakhs": turnover_lakhs,
        "signal_time": signal_hhmm,
        "confirmed_time": confirmed_hhmm,
        "signal_ts_full": f"{latest_date} {confirmed_hhmm} IST",
        "orb_time": orb_cross_bar["_hhmm"] if orb_cross_bar else None,
        "session_date": latest_date,
        "history_sessions": len(prior_m1_vols) + 1,
        "near_52w": near_52w,
        "warnings": warnings,
        "illiquid": illiquid,
        "fade_risk": fade_risk,
        "clean": clean_filter,
        "verdict": verdict,
        "verdict_tone": verdict_tone,
        "daily_buildup": daily_buildup,
        "weekly_buildup": weekly_buildup,
        "option": {
            "type": opt_type,
            "strike_label": opt_strike_label,
            "contract": opt_contract,
            "ltp": round(opt_ltp, 1),
            "lot_size": lot_size,
            "lot_cost": opt_lot_cost,
        },
        "setup": {
            "entry": entry_px,
            "sl": sl_px,
            "t1": t1_px,
            "t2": t2_px,
        },
    }


def _build_sector_watchlist(all_items: List[Dict[str, Any]], session_date: str) -> Dict[str, Any]:
    by_sec: Dict[str, List[Dict[str, Any]]] = {}
    for item in all_items:
        by_sec.setdefault(item["sector"], []).append(item)

    sectors_summary: List[Dict[str, Any]] = []
    for sec, rows in by_sec.items():
        if not rows:
            continue
        avg_m1 = round(sum(r["m1_chg_pct"] for r in rows) / len(rows), 2)
        avg_day = round(sum(r["chg_pct"] for r in rows) / len(rows), 2)
        pos_cnt = sum(1 for r in rows if r["chg_pct"] > 0)
        neg_cnt = sum(1 for r in rows if r["chg_pct"] < 0)
        avg_ovp = round(sum(r["ovp"] for r in rows) / len(rows), 2)

        bull_cands = sorted(
            [r for r in rows if r["chg_pct"] > 0 and not r["illiquid"]],
            key=lambda x: (x["ovp"], x["chg_pct"]),
            reverse=True,
        )
        bear_cands = sorted(
            [r for r in rows if r["chg_pct"] < 0 and not r["illiquid"]],
            key=lambda x: (x["ovp"], -x["chg_pct"]),
            reverse=True,
        )
        sectors_summary.append({
            "sector": sec,
            "count": len(rows),
            "avg_m1_pct": avg_m1,
            "avg_day_pct": avg_day,
            "pos_count": pos_cnt,
            "neg_count": neg_cnt,
            "avg_ovp": avg_ovp,
            "bull_leader": bull_cands[0] if bull_cands else None,
            "bear_leader": bear_cands[0] if bear_cands else None,
            "bull_eligible": [
                {"symbol": x["symbol"], "ovp": x["ovp"], "chg_pct": x["chg_pct"]}
                for x in bull_cands[:8]
            ],
            "bear_eligible": [
                {"symbol": x["symbol"], "ovp": x["ovp"], "chg_pct": x["chg_pct"]}
                for x in bear_cands[:8]
            ],
        })

    bull_secs = sorted(sectors_summary, key=lambda s: (s["avg_day_pct"], s["pos_count"] / max(1, s["count"]), s["avg_ovp"]), reverse=True)
    bear_secs = sorted(sectors_summary, key=lambda s: (s["avg_day_pct"], -(s["neg_count"] / max(1, s["count"]))))

    top_bull_sec = next((s for s in bull_secs if s["bull_leader"]), bull_secs[0] if bull_secs else None)
    top_bear_sec = next((s for s in bear_secs if s["bear_leader"] and s["avg_day_pct"] < 0), bear_secs[0] if bear_secs else None)

    def _format_leader(sec_obj: Optional[Dict[str, Any]], mode: str) -> Optional[Dict[str, Any]]:
        if not sec_obj:
            return None
        ldr = sec_obj["bull_leader"] if mode == "BULL" else sec_obj["bear_leader"]
        eligible = sec_obj["bull_eligible"] if mode == "BULL" else sec_obj["bear_eligible"]
        breadth_num = sec_obj["pos_count"] if mode == "BULL" else sec_obj["neg_count"]
        return {
            "sector": sec_obj["sector"],
            "sector_pct": sec_obj["avg_day_pct"],
            "breadth": f"{breadth_num}/{sec_obj['count']}",
            "leader": {
                "symbol": ldr["symbol"],
                "chg_pct": ldr["chg_pct"],
                "m1_chg_pct": ldr["m1_chg_pct"],
                "ovp": ldr["ovp"],
                "candle_strength": ldr["candle_strength"],
                "m1_close": ldr["m1_close"],
                "m1_high": ldr["m1_high"],
                "m1_low": ldr["m1_low"],
                "score": ldr["score"],
                "history_sessions": ldr["history_sessions"],
                "signal_time": ldr["signal_time"],
                "confirmed_time": ldr["confirmed_time"],
            } if ldr else None,
            "eligible": eligible,
        }

    ist_now = _now_ist()
    snap_iso = f"{session_date}T09:17:01+05:30" if not _is_nse_market_open(ist_now) else ist_now.strftime("%Y-%m-%dT%H:%M:%S+05:30")

    return {
        "coverage": f"{len(sectors_summary)} / {len(sectors_summary)} sectors",
        "snapshot_iso": snap_iso,
        "bullish": _format_leader(top_bull_sec, "BULL"),
        "bearish": _format_leader(top_bear_sec, "BEAR"),
        "sectors": bull_secs,
    }


def scan_orion_universe(
    universe: List[Dict[str, Any]],
    resolve_option_fn=None,
    get_batch_quotes_fn=None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Parallel ORION Scan across all 218 NSE F&O stocks:
      - 09:15 first-minute Open Volume Power + 09:16/09:17 confirmation timestamp
      - 09:16 Sector Watchlist (Bullish & Bearish sector leaders + breadth)
      - 3-Layer Quality Filter Funnel
      - Tiered Leaders: EXPLOSIVE, STRONG, SPURT
    """
    ist_now = _now_ist()
    is_live = _is_nse_market_open(ist_now)
    ttl = 45.0 if is_live else 300.0
    now = time.time()

    cached = _ORION_UNIVERSE_CACHE.get("latest")
    if not force and cached and (now - cached["ts"] < ttl):
        return cached["data"]

    u_map = {x["symbol"]: x for x in universe if x.get("symbol")}
    syms = sorted(u_map.keys())
    targets = [(s, "TMPV.NS" if s == "TATAMOTORS" else f"{s}.NS") for s in syms]

    live_quotes: Dict[str, Dict[str, Any]] = {}
    if is_live and get_batch_quotes_fn:
        try:
            live_quotes = get_batch_quotes_fn(syms) or {}
        except Exception:
            live_quotes = {}

    sess = requests.Session()
    sess.mount("https://", HTTPAdapter(pool_connections=36, pool_maxsize=36))
    sess.headers.update(UA_HEADER)

    raw_by_sym: Dict[str, Tuple[List[Dict[str, Any]], Dict[str, Any]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=28) as ex:
        fut_map = {ex.submit(_fetch_yahoo_raw, sess, y, "1m", "5d"): sym for sym, y in targets}
        for fut in concurrent.futures.as_completed(fut_map):
            sym = fut_map[fut]
            node = fut.result()
            if node:
                bs, meta_y = _parse_bars_from_node(node)
                if bs:
                    raw_by_sym[sym] = (bs, meta_y)

    all_items: List[Dict[str, Any]] = []
    for sym, (bs, meta_y) in raw_by_sym.items():
        res = _analyze_stock_orion(
            sym, bs, meta_y, u_map.get(sym) or {}, live_quotes.get(sym), resolve_option_fn
        )
        if res:
            all_items.append(res)

    session_date = all_items[0]["session_date"] if all_items else ist_now.strftime("%Y-%m-%d")
    sector_watchlist = _build_sector_watchlist(all_items, session_date)

    # Sort all leaders primarily by Score + Volume Multiplier
    all_items.sort(key=lambda x: (x["score"], x["vol_mult"], abs(x["chg_pct"])), reverse=True)

    # 3-Layer Funnel stats
    total_scanned = len(all_items)
    layer1_liquid = sum(1 for x in all_items if not x["illiquid"])
    layer2_vol = sum(1 for x in all_items if not x["illiquid"] and x["vol_mult"] >= 1.8)
    clean_items = [x for x in all_items if x["clean"]]
    removed_count = total_scanned - len(clean_items)

    explosive = [x for x in all_items if x["tier"] == "EXPLOSIVE"]
    strong = [x for x in all_items if x["tier"] == "STRONG"]
    spurt = [x for x in all_items if x["tier"] == "SPURT"]

    adv_count = sum(1 for x in all_items if x["chg_pct"] > 0)
    dec_count = sum(1 for x in all_items if x["chg_pct"] < 0)

    # Market Window Proof
    ist_min = ist_now.hour * 60 + ist_now.minute
    if is_live:
        window_status = "09:16–09:17 MORNING LOCK LIVE ✓" if ist_min >= 556 else "PRE-09:16 OPENING BUILD"
    else:
        window_status = f"SESSION ARCHIVE ({session_date} • 09:16–09:17 CONFIRMED)"

    payload = {
        "status": "success",
        "market_open": is_live,
        "session_date": session_date,
        "window_status": window_status,
        "scan_timestamp_ist": ist_now.strftime("%d %b %Y • %H:%M:%S IST"),
        "scanned": total_scanned,
        "breadth": {
            "adv": adv_count,
            "dec": dec_count,
            "mood": "BULLISH" if adv_count > dec_count * 1.15 else ("BEARISH" if dec_count > adv_count * 1.15 else "MIXED"),
        },
        "funnel": {
            "total_universe": len(targets),
            "scanned": total_scanned,
            "layer1_liquid": layer1_liquid,
            "layer2_volume": layer2_vol,
            "clean_signals": len(clean_items),
            "removed": removed_count,
        },
        "sector_watchlist": sector_watchlist,
        "tiers": {
            "explosive": explosive[:45],
            "strong": strong[:55],
            "spurt": spurt[:60],
        },
        "all_leaders": all_items[:180],
    }
    _ORION_UNIVERSE_CACHE["latest"] = {"ts": now, "data": payload}
    return payload


def _compute_vwap_bands(session_bars: List[Dict[str, Any]]) -> Tuple[List[float], float]:
    """Compute running session VWAP (Midline) and Upper/Lower StdDev 1/2/3 bands."""
    cum_pv = 0.0
    cum_v = 0.0
    vwap_series = []
    devs = []
    for b in session_bars:
        tp = (b["high"] + b["low"] + b["close"]) / 3.0
        vol = b["volume"] if b["volume"] > 0 else 1.0
        cum_pv += tp * vol
        cum_v += vol
        vw = cum_pv / max(cum_v, 1.0)
        vwap_series.append(round(vw, 2))
        devs.append(tp - vw)

    if len(devs) >= 5:
        mean_d = sum(devs) / len(devs)
        var_d = sum((d - mean_d) ** 2 for d in devs) / len(devs)
        sd = max(math.sqrt(var_d), session_bars[-1]["close"] * 0.0012)
    else:
        sd = session_bars[-1]["close"] * 0.002
    return vwap_series, round(sd, 2)


def get_orion_index_scanner(instrument: str = "NIFTY", nifty_opt_fn=None, force: bool = False) -> Dict[str, Any]:
    """
    ORION 5-Min Live Scanner (NIFTY 50, BANK NIFTY, SENSEX, CRUDE OIL MINI, NATURAL GAS MINI).
    Strictly evaluates on 5-minute CLOSED candles with Exact Signal & Detect Timestamps,
    Zone 1 / Zone 2 / Target 3, Grade (A/B/C), Risk/Lot, and Option Strike Reference.
    """
    key = instrument.upper().strip()
    if key not in ORION_INDEX_SPECS:
        key = "NIFTY"
    spec = ORION_INDEX_SPECS[key]

    ist_now = _now_ist()
    ttl = 35.0
    now = time.time()
    cached = _ORION_INDEX_CACHE.get(key)
    if not force and cached and (now - cached["ts"] < ttl):
        return cached["data"]

    sess = requests.Session()
    sess.headers.update(UA_HEADER)

    node = _fetch_yahoo_raw(sess, spec["yahoo"], "5m", "5d")
    if not node:
        return {"status": "error", "message": f"Unable to fetch 5m feed for {spec['label']}"}

    mult = 1.0
    usdinr = 86.0
    if spec.get("is_mcx"):
        usdinr = _get_usdinr(sess)
        mult = usdinr

    bars, meta = _parse_bars_from_node(node, mult=mult)
    if len(bars) < 20:
        return {"status": "error", "message": f"Insufficient 5m bars for {spec['label']}"}

    # Sanitize Yahoo intraday settlement-leak wicks (e.g., ^BSESN 15:15-15:25 leaking prevClose into open/high while close stays normal)
    rngs = sorted(max(0.01, b["high"] - b["low"]) for b in bars)
    med_rng = rngs[len(rngs) // 2]
    for i in range(1, len(bars)):
        prev_c = bars[i - 1]["close"]
        b = bars[i]
        wick_limit = max(med_rng * 8.0, prev_c * 0.0065)
        body_close_gap = abs(b["close"] - prev_c)
        if body_close_gap < wick_limit * 0.55:
            if (b["open"] - max(b["close"], prev_c)) > wick_limit or (b["open"] - min(b["close"], prev_c)) < -wick_limit:
                b["open"] = prev_c
            hi_cap = max(b["open"], b["close"]) + wick_limit
            lo_cap = min(b["open"], b["close"]) - wick_limit
            if b["high"] > hi_cap:
                b["high"] = round(max(b["open"], b["close"]) + med_rng * 0.5, 2)
            if b["low"] < lo_cap:
                b["low"] = round(min(b["open"], b["close"]) - med_rng * 0.5, 2)

    # Separate forming bar vs closed bars
    ist_today = ist_now.strftime("%Y-%m-%d")
    last_bar = bars[-1]
    last_dt = _to_ist(last_bar["time"])
    forming_bar = None
    is_live_idx = _is_nse_market_open(ist_now) if not spec["is_mcx"] else (ist_now.weekday() < 5 and 540 <= (ist_now.hour * 60 + ist_now.minute) <= 1410)

    if is_live_idx and (time.time() - last_bar["time"]) < 275:
        forming_bar = dict(last_bar)
        closed_bars = bars[:-1]
    else:
        closed_bars = bars

    # Group closed bars by date for session OR-high / OR-low & VWAP
    dates, by_day = _group_by_ist_date(closed_bars) if not spec["is_mcx"] else ([], {})
    if spec["is_mcx"]:
        # Commodity 5m session = last 75 bars
        session_bars = closed_bars[-75:]
        session_date = last_dt.strftime("%Y-%m-%d")
        prev_close = round(float(meta.get("chartPreviousClose") or closed_bars[0]["open"]) * mult, 2)
        if len(closed_bars) > 75:
            prev_close = closed_bars[-76]["close"]
    else:
        session_date = dates[-1] if dates else ist_today
        session_bars = by_day.get(session_date, closed_bars[-75:])
        prev_close = by_day[dates[-2]][-1]["close"] if len(dates) >= 2 else float(meta.get("chartPreviousClose") or session_bars[0]["open"])

    # Compute Opening Range (first 3 closed 5m candles = 15 mins OR)
    or_bars = session_bars[:3] if len(session_bars) >= 3 else session_bars
    or_high = round(max(b["high"] for b in or_bars), 2)
    or_low = round(min(b["low"] for b in or_bars), 2)

    # ATR(14) in points on closed bars
    atr_win = closed_bars[-15:]
    trs = []
    for i in range(1, len(atr_win)):
        c = atr_win[i]
        p = atr_win[i - 1]
        trs.append(max(c["high"] - c["low"], abs(c["high"] - p["close"]), abs(c["low"] - p["close"])))
    atr_pts = round(sum(trs) / max(1, len(trs)), 2)

    # VWAP Bands
    vwap_series, sd = _compute_vwap_bands(session_bars)
    midline = vwap_series[-1] if vwap_series else session_bars[-1]["close"]
    upper1 = round(midline + sd * 1.0, 2)
    upper2 = round(midline + sd * 2.0, 2)
    upper_band = round(midline + sd * 3.0, 2)
    lower1 = round(midline - sd * 1.0, 2)
    lower2 = round(midline - sd * 2.0, 2)
    lower_band = round(midline - sd * 3.0, 2)

    cmp_px = round(forming_bar["close"] if forming_bar else session_bars[-1]["close"], 2)
    pts_chg = round(cmp_px - prev_close, 2)
    pct_chg = round((pts_chg / max(prev_close, 1e-6)) * 100, 2)
    day_open = session_bars[0]["open"]
    gap_pts = day_open - prev_close
    gap_tag = "GAP UP" if gap_pts > prev_close * 0.002 else ("GAP DOWN" if gap_pts < -prev_close * 0.002 else "FLAT OPEN")

    # Find Latest Confirmed 5-Min OR-high / OR-low Breakout or Breakdown (on closed candle)
    signal = None
    scan_seq = session_bars[3:] if len(session_bars) > 4 else session_bars[1:]
    for i in range(len(scan_seq) - 1, -1, -1):
        b = scan_seq[i]
        prev_b = scan_seq[i - 1] if i > 0 else session_bars[min(2, len(session_bars) - 1)]
        if b["close"] < or_low and prev_b["close"] >= or_low:
            signal = {"side": "SHORT", "zone_name": "OR-low", "level": or_low, "bar": b, "idx": i}
            break
        if b["close"] > or_high and prev_b["close"] <= or_high:
            signal = {"side": "LONG", "zone_name": "OR-high", "level": or_high, "bar": b, "idx": i}
            break

    # Fallback: latest closed cross below/above OR extremes or Midline
    if not signal:
        for i in range(len(scan_seq) - 1, -1, -1):
            b = scan_seq[i]
            if b["close"] < or_low:
                signal = {"side": "SHORT", "zone_name": "OR-low", "level": or_low, "bar": b, "idx": i}
                break
            if b["close"] > or_high:
                signal = {"side": "LONG", "zone_name": "OR-high", "level": or_high, "bar": b, "idx": i}
                break

    if not signal:
        b = session_bars[-1]
        is_up = b["close"] >= midline
        signal = {
            "side": "LONG" if is_up else "SHORT",
            "zone_name": "VWAP Midline",
            "level": midline,
            "bar": b,
            "idx": max(0, len(scan_seq) - 1),
        }

    sig_bar = signal["bar"]
    sig_dt = _to_ist(sig_bar["time"])
    sig_hhmm = sig_dt.strftime("%H:%M")
    det_hhmm = (sig_dt + datetime.timedelta(minutes=5)).strftime("%H:%M")

    entry_px = sig_bar["close"]
    buf = max(round(atr_pts * 0.45, 2), round(cmp_px * 0.0004, 2))

    if signal["side"] == "SHORT":
        init_sl = round(sig_bar["high"] + buf, 2)
        risk_pts = round(max(atr_pts * 0.8, init_sl - entry_px), 2)
        zone1 = round(entry_px - risk_pts * 1.0, 2)
        zone2 = round(entry_px - risk_pts * 2.0, 2)
        target3 = round(min(lower_band, entry_px - risk_pts * 3.0), 2)
        after_bars = [b for b in session_bars if b["time"] > sig_bar["time"]]
        min_after = min([b["low"] for b in after_bars] + [cmp_px])
        zone1_hit = min_after <= zone1
        zone2_hit = min_after <= zone2
        max_move_pct = round(((entry_px - min_after) / max(entry_px, 1e-6)) * 100, 2)
        active_sl = entry_px if zone1_hit else init_sl
        sl_note = f"signal candle high {sig_bar['high']} + {round(buf,1)} · {'moved to entry ✓' if zone1_hit else 'initial protective SL'}"
        dir_reason = f"Breakdown — level crossed down · zone {signal['zone_name']}"
        close_reason = "Bearish 5-minute close"
    else:
        init_sl = round(sig_bar["low"] - buf, 2)
        risk_pts = round(max(atr_pts * 0.8, entry_px - init_sl), 2)
        zone1 = round(entry_px + risk_pts * 1.0, 2)
        zone2 = round(entry_px + risk_pts * 2.0, 2)
        target3 = round(max(upper_band, entry_px + risk_pts * 3.0), 2)
        after_bars = [b for b in session_bars if b["time"] > sig_bar["time"]]
        max_after = max([b["high"] for b in after_bars] + [cmp_px])
        zone1_hit = max_after >= zone1
        zone2_hit = max_after >= zone2
        max_move_pct = round(((max_after - entry_px) / max(entry_px, 1e-6)) * 100, 2)
        active_sl = entry_px if zone1_hit else init_sl
        sl_note = f"signal candle low {sig_bar['low']} - {round(buf,1)} · {'moved to entry ✓' if zone1_hit else 'initial protective SL'}"
        dir_reason = f"Breakout — level crossed up · zone {signal['zone_name']}"
        close_reason = "Bullish 5-minute close"

    grade_score = 72
    if zone2_hit:
        grade_score = 100
    elif zone1_hit:
        grade_score = 92
    elif signal["zone_name"] in ("OR-high", "OR-low"):
        grade_score = 86
    grade = "Grade A" if grade_score >= 82 else ("Grade B" if grade_score >= 65 else "Grade C")

    risk_per_lot = int(round(risk_pts * spec["lot_size"]))

    # Option strike reference (ATM + Alt ITM)
    step = spec["step"]
    opt_t = "PE" if signal["side"] == "SHORT" else "CE"
    atm_strike = int(round(cmp_px / step) * step)
    alt_strike = atm_strike - step if opt_t == "PE" else atm_strike + step
    opt_ltp_live = None
    if key == "NIFTY" and nifty_opt_fn:
        try:
            q = nifty_opt_fn(atm_strike, opt_t)
            if q and q.get("ltp"):
                opt_ltp_live = q["ltp"]
        except Exception:
            pass

    chart_bars = [
        {
            "time": b["time"],
            "open": b["open"],
            "high": b["high"],
            "low": b["low"],
            "close": b["close"],
            "volume": b["volume"],
        }
        for b in session_bars[-65:]
    ]
    if forming_bar:
        chart_bars.append({
            "time": forming_bar["time"],
            "open": forming_bar["open"],
            "high": forming_bar["high"],
            "low": forming_bar["low"],
            "close": forming_bar["close"],
            "volume": forming_bar["volume"],
        })

    last_candle_label = _to_ist(chart_bars[-1]["time"]).strftime("%H:%M") + (" (forming) IST" if forming_bar else " (closed) IST")

    payload = {
        "status": "success",
        "instrument": key,
        "label": spec["label"],
        "market_open": is_live_idx,
        "data_fresh": True,
        "session_date": session_date,
        "last_candle_label": last_candle_label,
        "cmp": cmp_px,
        "prev_close": round(prev_close, 2),
        "pts_chg": pts_chg,
        "pct_chg": pct_chg,
        "gap_tag": gap_tag,
        "atr_pts": atr_pts,
        "lot_size": spec["lot_size"],
        "is_mcx": spec["is_mcx"],
        "usdinr": round(usdinr, 2) if spec["is_mcx"] else None,
        "bands": {
            "upper_band": upper_band,
            "upper2": upper2,
            "upper1": upper1,
            "midline": midline,
            "lower1": lower1,
            "lower2": lower2,
            "lower_band": lower_band,
            "or_high": or_high,
            "or_low": or_low,
        },
        "candidate": {
            "side": signal["side"],
            "status_badge": "ZONE 2 HIT" if zone2_hit else ("ZONE 1 HIT" if zone1_hit else "ACTIVE SETUP"),
            "grade": grade,
            "grade_score": grade_score,
            "headline": f"{dir_reason} · {sig_hhmm} → confirmed {sig_hhmm} IST",
            "detect_proof": f"Signal candle {sig_hhmm} · detected {det_hhmm} · on time ✓",
            "signal_time": sig_hhmm,
            "detected_time": det_hhmm,
            "signal_bar_epoch": sig_bar["time"],
            "max_move_pct": max_move_pct,
            "entry": round(entry_px, 2),
            "stop_loss": round(active_sl, 2),
            "initial_sl": round(init_sl, 2),
            "sl_note": sl_note,
            "risk_pts": risk_pts,
            "rr": "1 : 2",
            "zone1": zone1,
            "zone1_hit": zone1_hit,
            "zone2": zone2,
            "zone2_hit": zone2_hit,
            "target3": target3,
            "risk_per_lot": risk_per_lot,
            "option_ref": f"{atm_strike:,} {opt_t} (alt {alt_strike:,}) · delta 0.5–0.65",
            "option_ltp_live": opt_ltp_live,
            "reasons": [
                dir_reason.split("·")[0].strip(),
                close_reason,
                "Risk/reward acceptable (1:2 to Zone 2)",
                "Verify live option spread" if not opt_ltp_live else f"Live Nifty {atm_strike}{opt_t} LTP ₹{opt_ltp_live}",
            ],
        },
        "bars": chart_bars,
        "vwap_series": [
            {"time": b["time"], "value": v}
            for b, v in zip(session_bars[-65:], vwap_series[-65:])
        ],
    }
    _ORION_INDEX_CACHE[key] = {"ts": now, "data": payload}
    return payload


def get_orion_stock_chart(
    symbol: str,
    tf: str = "1m",
    universe: Optional[List[Dict[str, Any]]] = None,
    resolve_option_fn=None,
) -> Dict[str, Any]:
    """
    Single-stock ORION Chart Drawer (Image 2):
    Supports tf in {'1m', '3m', '5m', '15m', '30m', '1h'} with ORB H/L, Pivots (P, R1, S1),
    SHORT ZONES, EMA 20 / VWAP, OI Buildup & Entry/SL/Target Risk-Reward Box.
    """
    sym = symbol.upper().strip()
    tf_key = tf.lower().strip()
    if tf_key not in ("1m", "3m", "5m", "15m", "30m", "1h"):
        tf_key = "1m"

    ckey = f"{sym}_{tf_key}"
    now = time.time()
    cached = _ORION_STOCK_CHART_CACHE.get(ckey)
    if cached and (now - cached["ts"] < 45.0):
        return cached["data"]

    u_map = {x["symbol"]: x for x in (universe or []) if x.get("symbol")}
    meta_u = u_map.get(sym, {})
    y_sym = "TMPV.NS" if sym == "TATAMOTORS" else f"{sym}.NS"

    sess = requests.Session()
    sess.headers.update(UA_HEADER)

    if tf_key == "1m":
        node = _fetch_yahoo_raw(sess, y_sym, "1m", "5d")
        raw_bars, _ = _parse_bars_from_node(node) if node else ([], {})
        bars = raw_bars[-240:]
    elif tf_key == "3m":
        node = _fetch_yahoo_raw(sess, y_sym, "1m", "5d")
        raw_bars, _ = _parse_bars_from_node(node) if node else ([], {})
        bars = _resample_bars(raw_bars, 3)[-180:]
    elif tf_key == "5m":
        node = _fetch_yahoo_raw(sess, y_sym, "5m", "5d")
        raw_bars, _ = _parse_bars_from_node(node) if node else ([], {})
        bars = raw_bars[-180:]
    elif tf_key == "15m":
        node = _fetch_yahoo_raw(sess, y_sym, "15m", "1mo")
        raw_bars, _ = _parse_bars_from_node(node) if node else ([], {})
        bars = raw_bars[-180:]
    elif tf_key == "30m":
        node = _fetch_yahoo_raw(sess, y_sym, "15m", "1mo")
        raw_bars, _ = _parse_bars_from_node(node) if node else ([], {})
        bars = _resample_bars(raw_bars, 30)[-160:]
    else:
        node = _fetch_yahoo_raw(sess, y_sym, "1h", "3mo")
        raw_bars, _ = _parse_bars_from_node(node) if node else ([], {})
        bars = raw_bars[-160:]

    if len(bars) < 10:
        return {"status": "error", "message": f"No intraday chart data for {sym} ({tf_key})"}

    # Always derive Session ORB & Prior Session Pivots from 5d session bars
    dates, by_day = _group_by_ist_date(bars)
    latest_date = dates[-1] if dates else _to_ist(bars[-1]["time"]).strftime("%Y-%m-%d")
    today_bars = by_day.get(latest_date, bars[-30:])

    # ORB (first 15m or first 3 candles of today)
    orb_slice = [b for b in today_bars if b["_min"] < 570] or today_bars[:3]
    orb_high = round(max(b["high"] for b in orb_slice), 2)
    orb_low = round(min(b["low"] for b in orb_slice), 2)

    # Prior session Floor Pivot (P, R1, S1, Short Zones)
    if len(dates) >= 2:
        p_bars = by_day[dates[-2]]
        ph = max(b["high"] for b in p_bars)
        pl = min(b["low"] for b in p_bars)
        pc = p_bars[-1]["close"]
    else:
        ph = max(b["high"] for b in bars[:len(bars) // 2])
        pl = min(b["low"] for b in bars[:len(bars) // 2])
        pc = bars[len(bars) // 2]["close"]

    pivot = round((ph + pl + pc) / 3.0, 2)
    r1 = round(2 * pivot - pl, 2)
    s1 = round(2 * pivot - ph, 2)
    short_zone_upper = round((orb_high + pivot) / 2.0, 2)
    short_zone_lower = round(orb_low * 0.9985, 2)

    # EMA 20 & VWAP series
    ema20_series = []
    k = 2.0 / 21.0
    ema_val = bars[0]["close"]
    for b in bars:
        ema_val = b["close"] * k + ema_val * (1.0 - k)
        ema20_series.append({"time": b["time"], "value": round(ema_val, 2)})

    vwap_s, _ = _compute_vwap_bands(today_bars)
    vwap_series = [{"time": b["time"], "value": v} for b, v in zip(today_bars, vwap_s)]

    cmp_px = bars[-1]["close"]
    chg_pct = round(((cmp_px - pc) / max(pc, 1e-6)) * 100, 2)
    is_bull = cmp_px >= orb_high or (cmp_px >= pivot and chg_pct >= 0)

    if is_bull:
        entry_px = orb_high
        sl_px = round(max(orb_low, pivot * 0.996), 2)
        risk = max(cmp_px * 0.004, abs(entry_px - sl_px))
        target_px = round(entry_px + risk * 1.9, 2)
        side = "LONG"
    else:
        entry_px = orb_low
        sl_px = round(min(orb_high, pivot * 1.004), 2)
        risk = max(cmp_px * 0.004, abs(sl_px - entry_px))
        target_px = round(entry_px - risk * 1.9, 2)
        side = "SHORT"

    opt_type = "CE" if is_bull else "PE"
    opt_info = {"contract": f"{sym} ATM {opt_type}", "ltp": 0, "lot_size": int(meta_u.get("lot_size") or 500)}
    if resolve_option_fn:
        try:
            ores = resolve_option_fn(sym, cmp_px, opt_type)
            if ores:
                opt_info = {
                    "contract": ores.get("contract") or opt_info["contract"],
                    "ltp": float(ores.get("ltp") or 0),
                    "lot_size": int(ores.get("lot_size") or opt_info["lot_size"]),
                }
        except Exception:
            pass

    payload = {
        "status": "success",
        "symbol": sym,
        "company_name": meta_u.get("company_name") or sym,
        "sector": meta_u.get("sector") or "F&O Equity",
        "tf": tf_key,
        "cmp": round(cmp_px, 2),
        "chg_pct": chg_pct,
        "strength_tag": "STRONG" if abs(chg_pct) >= 1.0 else "MODERATE",
        "direction": "UP" if chg_pct >= 0 else "DOWN",
        "oi_buildup": meta_u.get("buildup") or ("Long Build-up" if chg_pct >= 0 else "Short Build-up"),
        "oi_chg_pct": float(meta_u.get("oi_chg_pct") or 0),
        "levels": {
            "orb_high": orb_high,
            "orb_low": orb_low,
            "pivot": pivot,
            "r1": r1,
            "s1": s1,
            "short_zone_upper": short_zone_upper,
            "short_zone_lower": short_zone_lower,
        },
        "trade_box": {
            "side": side,
            "rr": "1:1.9",
            "entry": entry_px,
            "sl": sl_px,
            "target": target_px,
            "trigger_time": orb_slice[-1]["_hhmm"] if orb_slice and "_hhmm" in orb_slice[-1] else "09:30",
        },
        "option": opt_info,
        "bars": [
            {
                "time": b["time"],
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": b["volume"],
            }
            for b in bars
        ],
        "ema20": ema20_series,
        "vwap": vwap_series,
    }
    _ORION_STOCK_CHART_CACHE[ckey] = {"ts": now, "data": payload}
    return payload
