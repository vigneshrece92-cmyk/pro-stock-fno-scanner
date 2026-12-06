"""
Institutional Multi-Timeframe Harmonic XABCD Pattern Finder (F&O Stocks + Nifty / BankNifty)
Supports 15m, 1h, 1d (Daily), and 1mo (Monthly Macro) across:
  - Half Bat (Institutional 0.50-0.618 XA Equilibrium Bat / BTMM M&W Shift)
  - Bat (Scott Carney 0.886 XA Classic)
  - Alternate Bat (1.13 XA Liquidity Sweep)
  - Gartley (0.618 AB / 0.786 XA)
  - Butterfly (0.786 AB / 1.272 XA Extension)
  - Crab & Deep Crab (1.618 XA Extreme Extension)
  - Cypher (0.786 XC Retracement)
  - Shark (0.886-1.13 OX Expansion)
  - Classic AB=CD Measured Move

Includes PRZ Confluence Scoring (Harmonic Fib Precision, RSI Divergence, RVOL, EMA Alignment, R:R to T2).
Educational market analytics, not investment advice.
"""

import concurrent.futures
import datetime
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple
import requests
from requests.adapters import HTTPAdapter

_HARMONIC_SCAN_CACHE: Dict[str, Dict[str, Any]] = {}
_HARMONIC_INSPECT_CACHE: Dict[str, Dict[str, Any]] = {}
UA_HEADER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

TF_CONFIG = {
    "15m": {"interval": "15m", "range": "5d", "ttl": 90.0, "label": "15m Intraday F&O"},
    "1h": {"interval": "1h", "range": "3mo", "ttl": 180.0, "label": "1H Swing F&O"},
    "1d": {"interval": "1d", "range": "1y", "ttl": 300.0, "label": "Daily Positional"},
    "1mo": {"interval": "1mo", "range": "10y", "ttl": 900.0, "label": "Monthly Institutional"},
}

PATTERN_META = {
    "Half Bat": {"ab": (0.35, 0.56, 0.50), "bc": (0.35, 0.886, 0.618), "xd": (0.45, 0.64, 0.50), "mode": "ret", "note": "Institutional 0.50-0.618 XA Mid-Bat Equilibrium"},
    "Bat": {"ab": (0.35, 0.56, 0.45), "bc": (0.35, 0.886, 0.618), "xd": (0.83, 0.93, 0.886), "mode": "ret", "note": "Scott Carney 0.886 XA Tight-Stop Reversal"},
    "Alt Bat": {"ab": (0.30, 0.44, 0.382), "bc": (0.35, 0.886, 0.618), "xd": (1.07, 1.19, 1.13), "mode": "ext", "note": "1.13 XA Stop-Hunt Reversal"},
    "Gartley": {"ab": (0.56, 0.68, 0.618), "bc": (0.35, 0.886, 0.618), "xd": (0.74, 0.83, 0.786), "mode": "ret", "note": "Classic 0.618 AB / 0.786 XA Trend Pullback"},
    "Butterfly": {"ab": (0.73, 0.84, 0.786), "bc": (0.35, 0.886, 0.618), "xd": (1.22, 1.44, 1.272), "mode": "ext", "note": "0.786 AB / 1.272 XA Breakout Exhaustion"},
    "Crab": {"ab": (0.35, 0.66, 0.50), "bc": (0.35, 0.886, 0.618), "xd": (1.54, 1.69, 1.618), "mode": "ext", "note": "1.618 XA Deep Climax Reversal"},
    "Deep Crab": {"ab": (0.84, 0.93, 0.886), "bc": (0.35, 0.886, 0.618), "xd": (1.54, 1.69, 1.618), "mode": "ext", "note": "0.886 AB / 1.618 XA Extreme Extension"},
    "Cypher": {"ab": (0.33, 0.66, 0.50), "bc_xc": (1.08, 1.45, 1.272), "cd_xc": (0.74, 0.85, 0.786), "mode": "cypher", "note": "0.786 XC Extension Reversal"},
    "Shark": {"ab": (0.35, 0.85, 0.618), "bc_ab": (1.10, 1.65, 1.272), "cd_ox": (0.84, 1.16, 0.886), "mode": "shark", "note": "1.13-1.618 Impulse / 0.886-1.13 OX Stop-Sweep"},
    "AB=CD": {"ab": (0.382, 0.786, 0.618), "bc": (0.56, 0.82, 0.618), "cd_bc": (1.20, 1.68, 1.272), "mode": "abcd", "note": "Symmetric Measured-Move Reversal"},
}


def _calc_ema(vals: List[float], period: int) -> float:
    if not vals:
        return 0.0
    if len(vals) < period:
        return round(sum(vals) / len(vals), 2)
    k = 2.0 / (period + 1)
    ema = sum(vals[:period]) / period
    for v in vals[period:]:
        ema = v * k + ema * (1.0 - k)
    return round(ema, 2)


def _calc_rsi_series(closes: List[float], period: int = 14) -> List[float]:
    out = [50.0] * len(closes)
    if len(closes) <= period:
        return out
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
        out[i + 1] = 98.0 if al == 0 else round(100.0 - (100.0 / (1.0 + ag / al)), 1)
    return out


def _extract_pivots(bars: List[Dict[str, Any]], depth: int = 4) -> List[Dict[str, Any]]:
    """
    Alternating ZigZag High/Low Pivot Extractor using local window `depth`.
    Ensures strictly alternating peaks and troughs without losing the latest extreme.
    """
    n = len(bars)
    if n < depth * 2 + 5:
        return []

    raw = []
    for i in range(depth, n - depth + 1):
        end_w = min(n, i + depth + 1)
        win_h = max(bars[k]["high"] for k in range(i - depth, end_w))
        win_l = min(bars[k]["low"] for k in range(i - depth, end_w))
        is_h = bars[i]["high"] >= win_h
        is_l = bars[i]["low"] <= win_l
        if is_h and not is_l:
            raw.append({"idx": i, "time": bars[i]["time"], "kind": "H", "price": bars[i]["high"]})
        elif is_l and not is_h:
            raw.append({"idx": i, "time": bars[i]["time"], "kind": "L", "price": bars[i]["low"]})

    if not raw:
        return []

    # Collapse consecutive same-side extremes into true swing alternating chain
    chain: List[Dict[str, Any]] = [raw[0]]
    for pt in raw[1:]:
        last = chain[-1]
        if pt["kind"] == last["kind"]:
            if (pt["kind"] == "H" and pt["price"] > last["price"]) or (pt["kind"] == "L" and pt["price"] < last["price"]):
                chain[-1] = pt
        else:
            chain.append(pt)
    return chain


def _zigzag_pct(bars: List[Dict[str, Any]], min_pct: float = 2.0) -> List[Dict[str, Any]]:
    """Percentage-deviation ZigZag swing detector for crisp institutional swing legs."""
    n = len(bars)
    if n < 15:
        return []
    pivots: List[Dict[str, Any]] = []
    trend = 0  # 1 up, -1 down
    ext_h, ext_h_i = bars[0]["high"], 0
    ext_l, ext_l_i = bars[0]["low"], 0
    thr = min_pct / 100.0

    for i in range(1, n):
        hi, lo = bars[i]["high"], bars[i]["low"]
        if trend == 0:
            if hi >= bars[0]["low"] * (1.0 + thr):
                pivots.append({"idx": ext_l_i, "time": bars[ext_l_i]["time"], "kind": "L", "price": ext_l})
                trend = 1
                ext_h, ext_h_i = hi, i
            elif lo <= bars[0]["high"] * (1.0 - thr):
                pivots.append({"idx": ext_h_i, "time": bars[ext_h_i]["time"], "kind": "H", "price": ext_h})
                trend = -1
                ext_l, ext_l_i = lo, i
            if hi > ext_h:
                ext_h, ext_h_i = hi, i
            if lo < ext_l:
                ext_l, ext_l_i = lo, i
        elif trend == 1:
            if hi > ext_h:
                ext_h, ext_h_i = hi, i
            elif lo <= ext_h * (1.0 - thr):
                pivots.append({"idx": ext_h_i, "time": bars[ext_h_i]["time"], "kind": "H", "price": ext_h})
                trend = -1
                ext_l, ext_l_i = lo, i
        else:
            if lo < ext_l:
                ext_l, ext_l_i = lo, i
            elif hi >= ext_l * (1.0 + thr):
                pivots.append({"idx": ext_l_i, "time": bars[ext_l_i]["time"], "kind": "L", "price": ext_l})
                trend = 1
                ext_h, ext_h_i = hi, i
    return pivots


def _score_ratio(val: float, target: float, tol_span: float) -> float:
    return max(0.55, 1.0 - 0.45 * min(1.0, abs(val - target) / max(tol_span, 0.05)))


def _evaluate_xabcd(
    X: Dict[str, Any],
    A: Dict[str, Any],
    B: Dict[str, Any],
    C: Dict[str, Any],
    D: Dict[str, Any],
    bars: List[Dict[str, Any]],
    rsis: List[float],
    tf: str,
    forming: bool = False,
    min_rr: float = 0.9,
) -> List[Dict[str, Any]]:
    """Validate 5 alternating pivots (X,A,B,C,D) against all institutional harmonic patterns."""
    # Bullish Reversal: X(L) -> A(H) -> B(L) -> C(H) -> D(L) (buy at D!)
    # Bearish Reversal: X(H) -> A(L) -> B(H) -> C(L) -> D(H) (short at D!)
    if X["kind"] == "L" and A["kind"] == "H" and B["kind"] == "L" and C["kind"] == "H" and D["kind"] == "L":
        direction = "BULLISH"
    elif X["kind"] == "H" and A["kind"] == "L" and B["kind"] == "H" and C["kind"] == "L" and D["kind"] == "H":
        direction = "BEARISH"
    else:
        return []

    xp, ap, bp, cp, dp = X["price"], A["price"], B["price"], C["price"], D["price"]
    xa = abs(ap - xp)
    ab = abs(bp - ap)
    bc = abs(cp - bp)
    cd = abs(dp - cp)
    ad = abs(dp - ap)
    if xa <= 0 or ab <= 0 or bc <= 0 or cd <= 0:
        return []

    # Check directional validity
    if direction == "BULLISH":
        if not (ap > xp and bp < ap and cp > bp and dp < cp):
            return []
        signed_ab = (ap - bp) / xa
        signed_bc = (cp - bp) / ab
        signed_ad = (ap - dp) / xa
        signed_ac = (cp - xp) / xa
        signed_xc_d = (cp - dp) / max(abs(cp - xp), 1e-6)
    else:
        if not (ap < xp and bp > ap and cp < bp and dp > cp):
            return []
        signed_ab = (bp - ap) / xa
        signed_bc = (bp - cp) / ab
        signed_ad = (dp - ap) / xa
        signed_ac = (xp - cp) / xa
        signed_xc_d = (dp - cp) / max(abs(cp - xp), 1e-6)

    if signed_ab < 0.25 or signed_bc < 0.30:
        return []

    cd_bc = cd / bc
    cd_ab = cd / ab
    last_bar = bars[-1]
    cmp = last_bar["close"]
    d_idx = D["idx"]
    bars_since_d = (len(bars) - 1) - d_idx
    max_age = {"15m": 8, "1h": 6, "1d": 6, "1mo": 5}.get(tf, 6)
    if bars_since_d > max_age:
        return []

    hits = []
    for pname, rule in PATTERN_META.items():
        mode = rule["mode"]
        acc_parts = []
        target_d = dp

        if mode in ("ret", "ext"):
            if mode == "ret" and signed_bc > 1.05:
                continue  # C must not exceed A for standard Bat/Half Bat/Gartley
            ab_lo, ab_hi, ab_id = rule["ab"]
            bc_lo, bc_hi, bc_id = rule["bc"]
            xd_lo, xd_hi, xd_id = rule["xd"]
            if not (ab_lo <= signed_ab <= ab_hi and bc_lo <= signed_bc <= bc_hi and xd_lo <= signed_ad <= xd_hi):
                continue
            acc_parts.append(_score_ratio(signed_ab, ab_id, (ab_hi - ab_lo) * 0.7))
            acc_parts.append(_score_ratio(signed_bc, bc_id, (bc_hi - bc_lo) * 0.6))
            acc_parts.append(_score_ratio(signed_ad, xd_id, (xd_hi - xd_lo) * 0.65))
            target_d = round(ap - xd_id * xa, 2) if direction == "BULLISH" else round(ap + xd_id * xa, 2)

        elif mode == "cypher":
            ab_lo, ab_hi, ab_id = rule["ab"]
            xc_lo, xc_hi, xc_id = rule["bc_xc"]
            d_lo, d_hi, d_id = rule["cd_xc"]
            if not (ab_lo <= signed_ab <= ab_hi and xc_lo <= signed_ac <= xc_hi and d_lo <= signed_xc_d <= d_hi):
                continue
            acc_parts.append(_score_ratio(signed_ab, ab_id, 0.2))
            acc_parts.append(_score_ratio(signed_ac, xc_id, 0.25))
            acc_parts.append(_score_ratio(signed_xc_d, d_id, 0.08))
            xc_len = abs(cp - xp)
            target_d = round(cp - d_id * xc_len, 2) if direction == "BULLISH" else round(cp + d_id * xc_len, 2)

        elif mode == "shark":
            ab_lo, ab_hi, ab_id = rule["ab"]
            bc_lo, bc_hi, bc_id = rule["bc_ab"]
            ox_lo, ox_hi, ox_id = rule["cd_ox"]
            ox_d = abs(dp - xp) / max(xa, 1e-6)
            if not (ab_lo <= signed_ab <= ab_hi and bc_lo <= signed_bc <= bc_hi and ox_lo <= ox_d <= ox_hi):
                continue
            acc_parts.append(_score_ratio(signed_bc, bc_id, 0.35))
            acc_parts.append(_score_ratio(ox_d, ox_id, 0.20))
            target_d = round(ap - 0.886 * xa, 2) if direction == "BULLISH" else round(ap + 0.886 * xa, 2)

        elif mode == "abcd":
            bc_lo, bc_hi, bc_id = rule["bc"]
            c_lo, c_hi, c_id = rule["cd_bc"]
            if not (0.382 <= signed_ab <= 0.85 and bc_lo <= signed_bc <= bc_hi and c_lo <= cd_bc <= c_hi and 0.85 <= cd_ab <= 1.25):
                continue
            acc_parts.append(_score_ratio(signed_bc, bc_id, 0.18))
            acc_parts.append(_score_ratio(cd_bc, c_id, 0.25))
            acc_parts.append(_score_ratio(cd_ab, 1.0, 0.25))
            target_d = round(cp - ab, 2) if direction == "BULLISH" else round(cp + ab, 2)

        accuracy = round((sum(acc_parts) / max(len(acc_parts), 1)) * 100.0, 1)
        if accuracy < 55.0:
            continue

        # Potential Reversal Zone (PRZ) cluster & institutional SL / T1 / T2 / T3
        prz_pad = max(xa * 0.025, dp * 0.004)
        prz_mid = round((target_d + dp) / 2.0, 2)
        prz_lo = round(min(target_d, dp) - prz_pad * 0.5, 2)
        prz_hi = round(max(target_d, dp) + prz_pad * 0.5, 2)

        # Ensure live CMP hasn't completely blown past SL or already hit T2
        # Institutional Half Bat uses PRZ invalidation beyond 0.786 XA (since D is at 0.50-0.618 XA) + T3 extension beyond A
        if pname == "Half Bat":
            if direction == "BULLISH":
                sl = round(ap - 0.786 * xa, 2)
                if sl >= dp * 0.992:
                    sl = round(dp * 0.975, 2)
                t1 = round(dp + 0.618 * cd, 2)
                t2 = round(ap, 2)
                t3 = round(ap + 0.272 * xa, 2)
                if cmp < sl * 0.995 or cmp > t2 * 1.01:
                    continue
            else:
                sl = round(ap + 0.786 * xa, 2)
                if sl <= dp * 1.008:
                    sl = round(dp * 1.025, 2)
                t1 = round(dp - 0.618 * cd, 2)
                t2 = round(ap, 2)
                t3 = round(ap - 0.272 * xa, 2)
                if cmp > sl * 1.005 or cmp < t2 * 0.99:
                    continue
        elif direction == "BULLISH":
            sl = round(min(xp, dp) - xa * (0.08 if mode == "ret" else 0.14), 2)
            if sl >= dp * 0.992:
                sl = round(dp * 0.975, 2)
            t1 = round(dp + 0.382 * cd, 2)
            t2 = round(dp + 0.618 * cd, 2)
            t3 = round(ap, 2)
            if cmp < sl * 0.995 or cmp > t2 * 1.01:
                continue
        else:
            sl = round(max(xp, dp) + xa * (0.08 if mode == "ret" else 0.14), 2)
            if sl <= dp * 1.008:
                sl = round(dp * 1.025, 2)
            t1 = round(dp - 0.382 * cd, 2)
            t2 = round(dp - 0.618 * cd, 2)
            t3 = round(ap, 2)
            if cmp > sl * 1.005 or cmp < t2 * 0.99:
                continue

        entry_px = round(cmp, 2)
        risk = max(abs(entry_px - sl), entry_px * 0.005)
        rew2 = max(abs(t2 - entry_px), 0.0)
        rr = round(rew2 / max(risk, 1e-6), 2)
        if rr < min_rr:
            continue

        # Institutional Confluence Filters
        closes = [b["close"] for b in bars]
        vols = [b["volume"] for b in bars]
        ema20 = _calc_ema(closes, 20)
        ema50 = _calc_ema(closes, 50)
        rsi_now = rsis[-1]
        rsi_b = rsis[B["idx"]] if B["idx"] < len(rsis) else rsi_now
        avg_v = sum(vols[-21:-1]) / max(len(vols[-21:-1]), 1)
        rvol = round(vols[-1] / avg_v, 2) if avg_v > 0 else 1.0

        confluences = []
        score = accuracy * 0.55
        if direction == "BULLISH":
            if rsi_now > rsi_b and D["price"] <= B["price"]:
                confluences.append("Bullish RSI Divergence at D")
                score += 12
            elif rsi_now <= 42.0:
                confluences.append(f"RSI Oversold Exhaustion ({rsi_now})")
                score += 9
            if abs(cmp - ema50) / max(cmp, 1.0) <= 0.018 or abs(cmp - ema20) / max(cmp, 1.0) <= 0.015:
                confluences.append("EMA Dynamic Support Cluster")
                score += 8
            if bars[-1]["close"] > bars[-1]["open"] and bars[-1]["close"] >= bars[d_idx]["close"]:
                confluences.append("PRZ Reversal Candle Confirmed")
                score += 9
        else:
            if rsi_now < rsi_b and D["price"] >= B["price"]:
                confluences.append("Bearish RSI Divergence at D")
                score += 12
            elif rsi_now >= 58.0:
                confluences.append(f"RSI Overbought Exhaustion ({rsi_now})")
                score += 9
            if abs(cmp - ema50) / max(cmp, 1.0) <= 0.018 or abs(cmp - ema20) / max(cmp, 1.0) <= 0.015:
                confluences.append("EMA Dynamic Supply Cluster")
                score += 8
            if bars[-1]["close"] < bars[-1]["open"] and bars[-1]["close"] <= bars[d_idx]["close"]:
                confluences.append("PRZ Rejection Candle Confirmed")
                score += 9

        if rvol >= 1.25:
            confluences.append(f"Institutional RVOL {rvol}x")
            score += 8
        if rr >= 2.0:
            confluences.append(f"High R:R 1:{rr}")
            score += 6
        if pname == "Half Bat":
            confluences.append("Institutional 0.50-0.618 Mid-Bat PRZ")
            score += 4

        dist_to_prz = round(((cmp - prz_mid) / max(prz_mid, 1.0)) * 100.0, 2)
        max_dist = {"15m": 1.8, "1h": 3.0, "1d": 4.8, "1mo": 22.0}.get(tf, 4.5)
        if abs(dist_to_prz) > max_dist:
            continue
        in_prz = (prz_lo <= cmp <= prz_hi) or abs(dist_to_prz) <= (0.8 if tf == "15m" else 1.5)
        status = "APPROACHING PRZ" if forming and abs(dist_to_prz) > 0.7 else ("PRZ ACTIVE" if in_prz else "CONFIRMED")

        hits.append({
            "pattern": pname,
            "direction": direction,
            "status": status,
            "tf": tf,
            "accuracy": accuracy,
            "inst_score": min(99, round(score)),
            "note": rule["note"],
            "cmp": round(cmp, 2),
            "prz_lo": prz_lo,
            "prz_hi": prz_hi,
            "prz_mid": prz_mid,
            "dist_prz_pct": dist_to_prz,
            "sl": sl,
            "t1": t1,
            "t2": t2,
            "t3": t3,
            "rr": rr,
            "rsi": rsi_now,
            "rvol": rvol,
            "ema20": ema20,
            "ema50": ema50,
            "bars_since_d": bars_since_d,
            "confluences": confluences,
            "ratios": {
                "ab_xa": round(signed_ab, 3),
                "bc_ab": round(signed_bc, 3),
                "ad_xa": round(signed_ad, 3),
                "cd_xc": round(signed_xc_d, 3),
            },
            "points": {
                "X": {"time": X["time"], "price": round(xp, 2), "idx": X["idx"]},
                "A": {"time": A["time"], "price": round(ap, 2), "idx": A["idx"]},
                "B": {"time": B["time"], "price": round(bp, 2), "idx": B["idx"]},
                "C": {"time": C["time"], "price": round(cp, 2), "idx": C["idx"]},
                "D": {"time": D["time"], "price": round(dp, 2), "idx": D["idx"]},
            },
        })
    return hits


def _project_approaching_prz(
    X: Dict[str, Any],
    A: Dict[str, Any],
    B: Dict[str, Any],
    C: Dict[str, Any],
    bars: List[Dict[str, Any]],
    rsis: List[float],
    tf: str,
) -> List[Dict[str, Any]]:
    """Detect institutional APPROACHING PRZ setups where X-A-B-C are confirmed and CMP is heading within 3.2% of projected D."""
    if X["kind"] == "L" and A["kind"] == "H" and B["kind"] == "L" and C["kind"] == "H":
        direction = "BULLISH"
    elif X["kind"] == "H" and A["kind"] == "L" and B["kind"] == "H" and C["kind"] == "L":
        direction = "BEARISH"
    else:
        return []

    xp, ap, bp, cp = X["price"], A["price"], B["price"], C["price"]
    xa = abs(ap - xp)
    ab = abs(bp - ap)
    bc = abs(cp - bp)
    if xa <= 0 or ab <= 0 or bc <= 0:
        return []

    signed_ab = ((ap - bp) if direction == "BULLISH" else (bp - ap)) / xa
    signed_bc = ((cp - bp) if direction == "BULLISH" else (bp - cp)) / ab
    if not (0.34 <= signed_ab <= 0.85 and 0.35 <= signed_bc <= 0.90):
        return []

    cmp = bars[-1]["close"]
    if (direction == "BULLISH" and cmp >= cp) or (direction == "BEARISH" and cmp <= cp):
        return []

    out = []
    for pname, xd_id, ab_lo, ab_hi, sl_pad, note in [
        ("Half Bat", 0.50, 0.35, 0.56, 0.08, "Projected 0.50 XA Half-Bat PRZ Limit"),
        ("Gartley", 0.786, 0.56, 0.68, 0.08, "Projected 0.786 XA Gartley PRZ Limit"),
        ("Bat", 0.886, 0.35, 0.55, 0.08, "Projected 0.886 XA Bat PRZ Limit"),
        ("Butterfly", 1.272, 0.73, 0.84, 0.14, "Projected 1.272 XA Butterfly PRZ Limit"),
    ]:
        if not (ab_lo <= signed_ab <= ab_hi):
            continue
        proj_d = round((ap - xd_id * xa) if direction == "BULLISH" else (ap + xd_id * xa), 2)
        if proj_d <= 0:
            continue
        dist_pct = abs(cmp - proj_d) / max(proj_d, 1.0) * 100.0
        # Price must be approaching D (haven't blown far past D, and within 3.2% of D!)
        if dist_pct > 3.2:
            continue
        if direction == "BULLISH" and cmp < proj_d * 0.985:
            continue
        if direction == "BEARISH" and cmp > proj_d * 1.015:
            continue

        cd = abs(cp - proj_d)
        prz_pad = max(xa * 0.025, proj_d * 0.004)
        prz_lo = round(proj_d - prz_pad * 0.5, 2)
        prz_hi = round(proj_d + prz_pad * 0.5, 2)
        if pname == "Half Bat":
            if direction == "BULLISH":
                sl = round(ap - 0.786 * xa, 2)
                t1 = round(proj_d + 0.618 * cd, 2)
                t2 = round(ap, 2)
                t3 = round(ap + 0.272 * xa, 2)
            else:
                sl = round(ap + 0.786 * xa, 2)
                t1 = round(proj_d - 0.618 * cd, 2)
                t2 = round(ap, 2)
                t3 = round(ap - 0.272 * xa, 2)
        elif direction == "BULLISH":
            sl = round(min(xp, proj_d) - xa * sl_pad, 2)
            t1 = round(proj_d + 0.382 * cd, 2)
            t2 = round(proj_d + 0.618 * cd, 2)
            t3 = round(ap, 2)
        else:
            sl = round(max(xp, proj_d) + xa * sl_pad, 2)
            t1 = round(proj_d - 0.382 * cd, 2)
            t2 = round(proj_d - 0.618 * cd, 2)
            t3 = round(ap, 2)

        risk = max(abs(proj_d - sl), proj_d * 0.006)
        rr = round(abs(t2 - proj_d) / max(risk, 1e-6), 2)
        if rr < 1.1:
            continue

        ab_score = _score_ratio(signed_ab, (ab_lo + ab_hi) / 2.0, (ab_hi - ab_lo) * 0.8)
        bc_score = _score_ratio(signed_bc, 0.618, 0.35)
        prox_score = max(0.0, 1.0 - dist_pct / 4.0)
        acc = round((ab_score * 0.4 + bc_score * 0.3 + prox_score * 0.3) * 100.0, 1)
        if acc < 56.0:
            continue

        closes = [b["close"] for b in bars]
        vols = [b["volume"] for b in bars]
        avg_v = sum(vols[-21:-1]) / max(len(vols[-21:-1]), 1)
        rvol = round(vols[-1] / avg_v, 2) if avg_v > 0 else 1.0
        ema20 = _calc_ema(closes, 20)
        ema50 = _calc_ema(closes, 50)
        confs = [f"Approaching {xd_id} XA PRZ ({round(dist_pct,1)}% away)", f"High R:R 1:{rr}"]
        score = acc * 0.62 + (8 if pname == "Half Bat" else 4) + (6 if rr >= 2.0 else 0) + (6 if rvol >= 1.2 else 0)

        out.append({
            "pattern": pname,
            "direction": direction,
            "status": "PRZ ACTIVE" if dist_pct <= 0.75 else "APPROACHING PRZ",
            "tf": tf,
            "accuracy": acc,
            "inst_score": min(97, round(score)),
            "note": note,
            "cmp": round(cmp, 2),
            "prz_lo": prz_lo,
            "prz_hi": prz_hi,
            "prz_mid": proj_d,
            "dist_prz_pct": round(((cmp - proj_d) / max(proj_d, 1.0)) * 100.0, 2),
            "sl": sl,
            "t1": t1,
            "t2": t2,
            "t3": t3,
            "rr": rr,
            "rsi": rsis[-1],
            "rvol": rvol,
            "ema20": ema20,
            "ema50": ema50,
            "bars_since_d": 0,
            "confluences": confs,
            "ratios": {
                "ab_xa": round(signed_ab, 3),
                "bc_ab": round(signed_bc, 3),
                "ad_xa": xd_id,
                "cd_xc": 0.0,
            },
            "points": {
                "X": {"time": X["time"], "price": round(xp, 2), "idx": X["idx"]},
                "A": {"time": A["time"], "price": round(ap, 2), "idx": A["idx"]},
                "B": {"time": B["time"], "price": round(bp, 2), "idx": B["idx"]},
                "C": {"time": C["time"], "price": round(cp, 2), "idx": C["idx"]},
                "D": {"time": bars[-1]["time"], "price": proj_d, "idx": len(bars) - 1},
            },
        })
    return out


def detect_harmonics_for_bars(bars: List[Dict[str, Any]], tf: str = "1d", min_rr: float = 0.9) -> List[Dict[str, Any]]:
    """Run multi-depth Fractal + Pct ZigZag harmonic scan on OHLCV bars and deduplicate best hits."""
    if not bars or len(bars) < 28:
        return []
    closes = [b["close"] for b in bars]
    rsis = _calc_rsi_series(closes, 14)
    n = len(bars)

    best_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    depths = (2, 3, 4, 5) if tf in ("1mo",) else (2, 3, 5, 7)
    pct_grid = (0.5, 1.0) if tf == "15m" else ((1.2, 2.5) if tf == "1h" else ((8.0, 14.0) if tf == "1mo" else (2.0, 3.8)))

    pivot_sets = [_extract_pivots(bars, depth=d) for d in depths] + [_zigzag_pct(bars, min_pct=p) for p in pct_grid]

    for pivots in pivot_sets:
        if len(pivots) >= 5:
            for start in range(max(0, len(pivots) - 8), len(pivots) - 4):
                X, A, B, C, D = pivots[start:start + 5]
                for h in _evaluate_xabcd(X, A, B, C, D, bars, rsis, tf, forming=False, min_rr=min_rr):
                    key = (h["pattern"], h["direction"])
                    prev = best_map.get(key)
                    if not prev or (h["inst_score"], h["points"]["D"]["idx"]) > (prev["inst_score"], prev["points"]["D"]["idx"]):
                        best_map[key] = h

        if len(pivots) >= 4:
            X, A, B, C = pivots[-4:]
            last_idx = n - 1
            if last_idx > C["idx"]:
                # Projected Limit PRZ setups (APPROACHING PRZ)
                for h in _project_approaching_prz(X, A, B, C, bars, rsis, tf):
                    key = (h["pattern"], h["direction"])
                    if key not in best_map or h["inst_score"] > best_map[key]["inst_score"]:
                        best_map[key] = h

                # Synthetic trailing extreme D
                if X["kind"] == "L" and C["kind"] == "H":
                    seg = bars[C["idx"]:]
                    best_bar = min(seg, key=lambda b: b["low"])
                    idx_d = bars.index(best_bar)
                    D_syn = {"idx": idx_d, "time": best_bar["time"], "kind": "L", "price": best_bar["low"]}
                elif X["kind"] == "H" and C["kind"] == "L":
                    seg = bars[C["idx"]:]
                    best_bar = max(seg, key=lambda b: b["high"])
                    idx_d = bars.index(best_bar)
                    D_syn = {"idx": idx_d, "time": best_bar["time"], "kind": "H", "price": best_bar["high"]}
                else:
                    D_syn = None
                if D_syn and D_syn["idx"] > C["idx"]:
                    for h in _evaluate_xabcd(X, A, B, C, D_syn, bars, rsis, tf, forming=True):
                        key = (h["pattern"], h["direction"])
                        prev = best_map.get(key)
                        if not prev or h["inst_score"] > prev["inst_score"]:
                            best_map[key] = h

    out = list(best_map.values())
    out.sort(key=lambda z: (1 if z["pattern"] == "Half Bat" else 0, z["inst_score"], z["accuracy"]), reverse=True)
    return out


def _fetch_chart_bars(sess: requests.Session, y_sym: str, interval: str, rng: str) -> Optional[List[Dict[str, Any]]]:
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
        if len(bars) < 25:
            return None
        bars.sort(key=lambda b: b["time"])
        rmp = meta.get("regularMarketPrice")
        if rmp and rmp > 0 and abs(rmp - bars[-1]["close"]) / max(bars[-1]["close"], 1.0) < 0.25:
            bars[-1]["close"] = round(float(rmp), 2)
            bars[-1]["high"] = round(max(bars[-1]["high"], float(rmp)), 2)
            bars[-1]["low"] = round(min(bars[-1]["low"], float(rmp)), 2)
        return bars[-220:]
    except Exception:
        return None


def scan_harmonic_universe(
    universe: List[Dict[str, Any]],
    tf: str = "1d",
    pattern_filter: str = "ALL",
    resolve_option_fn=None,
    nifty_opt_fn=None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Parallel Multi-Timeframe Institutional Harmonic Scanner across NIFTY, BANKNIFTY & all 218 NSE F&O stocks.
    Supports tf in {'15m', '1h', '1d', '1mo'}.
    """
    tf_key = tf if tf in TF_CONFIG else "1d"
    cfg = TF_CONFIG[tf_key]
    now = time.time()

    raw_entry = _HARMONIC_SCAN_CACHE.get(tf_key)
    if not force and raw_entry and (now - raw_entry["ts"] < cfg["ttl"]):
        all_hits = raw_entry["hits"]
        scanned_count = raw_entry["scanned"]
    else:
        u_map = {x["symbol"]: x for x in universe if x.get("symbol")}
        targets = [("NIFTY", "^NSEI"), ("BANKNIFTY", "^NSEBANK")] + [
            (s, "TMPV.NS" if s == "TATAMOTORS" else f"{s}.NS") for s in sorted(u_map.keys())
        ]

        sess = requests.Session()
        sess.mount("https://", HTTPAdapter(pool_connections=36, pool_maxsize=36))
        sess.headers.update(UA_HEADER)

        bars_by_sym: Dict[str, List[Dict[str, Any]]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=28) as ex:
            fut_map = {ex.submit(_fetch_chart_bars, sess, y, cfg["interval"], cfg["range"]): sym for sym, y in targets}
            for fut in concurrent.futures.as_completed(fut_map):
                sym = fut_map[fut]
                bs = fut.result()
                if bs:
                    bars_by_sym[sym] = bs

        all_hits = []
        for sym, bs in bars_by_sym.items():
            hits = detect_harmonics_for_bars(bs, tf=tf_key)
            if not hits:
                continue
            meta_u = u_map.get(sym) or {}
            sec = "INDEX BENCHMARK" if sym in ("NIFTY", "BANKNIFTY") else meta_u.get("sector", "NSE F&O")
            for h in hits[:2]:  # Top 2 strongest distinct harmonic patterns per symbol
                h["symbol"] = sym
                h["sector"] = sec
                h["company_name"] = "Nifty 50 Index" if sym == "NIFTY" else ("Nifty Bank Index" if sym == "BANKNIFTY" else meta_u.get("company_name", sym))

                # Attach active institutional F&O option contract
                opt_type = "CE" if h["direction"] == "BULLISH" else "PE"
                opt_str = ""
                if sym == "NIFTY" and nifty_opt_fn:
                    try:
                        strike = round(h["cmp"] / 50.0) * 50
                        oq = nifty_opt_fn(strike, opt_type)
                        if oq:
                            opt_str = f"{oq.get('contract', f'NIFTY {strike} {opt_type}')} (~₹{oq.get('ltp', '--')})"
                    except Exception:
                        pass
                elif sym not in ("NIFTY", "BANKNIFTY") and resolve_option_fn:
                    try:
                        ro = resolve_option_fn(sym, h["cmp"], opt_type)
                        if ro:
                            opt_str = f"{ro.get('contract', '')} (Lot {ro.get('lot_size', '--')})"
                    except Exception:
                        pass
                h["option_contract"] = opt_str
                all_hits.append(h)

        all_hits.sort(key=lambda z: (1 if z["symbol"] in ("NIFTY", "BANKNIFTY") else 0, 1 if z["pattern"] == "Half Bat" else 0, z["inst_score"], z["accuracy"]), reverse=True)
        scanned_count = len(bars_by_sym)
        if scanned_count > 10:
            _HARMONIC_SCAN_CACHE[tf_key] = {"ts": now, "hits": all_hits, "scanned": scanned_count}

    filtered = [h for h in all_hits if pattern_filter == "ALL" or h["pattern"].lower() == pattern_filter.lower()]

    # Tally pattern breakdown
    counts_by_pattern: Dict[str, int] = {}
    for h in all_hits:
        counts_by_pattern[h["pattern"]] = counts_by_pattern.get(h["pattern"], 0) + 1

    return {
        "status": "success",
        "tf": tf_key,
        "tf_label": cfg["label"],
        "scanned": scanned_count,
        "total_patterns": len(all_hits),
        "half_bat_count": counts_by_pattern.get("Half Bat", 0),
        "bullish_count": sum(1 for h in filtered if h["direction"] == "BULLISH"),
        "bearish_count": sum(1 for h in filtered if h["direction"] == "BEARISH"),
        "counts_by_pattern": counts_by_pattern,
        "patterns": filtered[:120],
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S IST"),
    }


def inspect_symbol_harmonics(symbol: str, tf: str = "1d") -> Dict[str, Any]:
    """Fetch full candlestick history + detected XABCD Harmonic geometries for one symbol & timeframe."""
    sym = symbol.upper().strip().replace(".NS", "")
    tf_key = tf if tf in TF_CONFIG else "1d"
    cfg = TF_CONFIG[tf_key]
    y_sym = "^NSEI" if sym in ("NIFTY", "NIFTY50") else ("^NSEBANK" if sym in ("BANKNIFTY", "NIFTYBANK") else ("TMPV.NS" if sym == "TATAMOTORS" else f"{sym}.NS"))

    cache_k = f"{sym}:{tf_key}"
    now = time.time()
    if cache_k in _HARMONIC_INSPECT_CACHE and now - _HARMONIC_INSPECT_CACHE[cache_k]["ts"] < 60.0:
        return _HARMONIC_INSPECT_CACHE[cache_k]["data"]

    sess = requests.Session()
    sess.headers.update(UA_HEADER)
    bars = _fetch_chart_bars(sess, y_sym, cfg["interval"], cfg["range"])
    if not bars:
        return {"status": "error", "symbol": sym, "message": f"Unable to load {tf_key} bars for {sym}"}

    hits = detect_harmonics_for_bars(bars, tf=tf_key, min_rr=0.6)
    for h in hits:
        h["symbol"] = sym

    res = {
        "status": "success",
        "symbol": sym,
        "tf": tf_key,
        "cmp": bars[-1]["close"],
        "candles": bars,
        "patterns": hits,
    }
    _HARMONIC_INSPECT_CACHE[cache_k] = {"ts": now, "data": res}
    return res
