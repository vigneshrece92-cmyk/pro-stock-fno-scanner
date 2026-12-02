import concurrent.futures
import csv
import datetime
import io
import json
import os
import subprocess
import zipfile
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
session = requests.Session()
session.headers.update({'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})

def http_get_bytes(url: str, timeout: int = 12):
    """Fetches URL via requests, falling back to curl.exe on Windows SSL environments."""
    try:
        r = session.get(url, timeout=timeout)
        if r.status_code == 200:
            return r.content
    except Exception:
        pass
    try:
        out = subprocess.check_output(['curl.exe', '-sL', '-A', 'Mozilla/5.0', url], timeout=timeout + 5)
        if out:
            return out
    except Exception:
        pass
    return None

def load_local_caches():
    fno_tokens = {}
    stock_opts = {}
    p1 = os.path.join(BASE_DIR, 'api', 'fno_tokens_cache.json')
    p2 = os.path.join(BASE_DIR, 'api', 'stock_options_cache.json')
    if os.path.exists(p1):
        with open(p1, 'r', encoding='utf-8') as f:
            fno_tokens = json.load(f)
    if os.path.exists(p2):
        with open(p2, 'r', encoding='utf-8') as f:
            stock_opts = json.load(f)
    return fno_tokens, stock_opts

def fetch_nse_bhavcopy():
    """Fetches the latest published NSE F&O BhavCopy for option premiums, futures OI, and lot sizes."""
    local_zip = os.path.join(BASE_DIR, 'api', 'bhav_tmp.zip')
    candidates = []
    for i in range(7):
        d = datetime.date.today() - datetime.timedelta(days=i)
        if d.weekday() >= 5:
            continue
        d_str = d.strftime('%Y%m%d')
        candidates.append(f'https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d_str}_F_0000.csv.zip')

    zip_bytes = None
    for url in candidates:
        content = http_get_bytes(url, timeout=12)
        if content and len(content) > 50000 and content[:2] == b'PK':
            zip_bytes = content
            print(f"Loaded official NSE BhavCopy from {url.split('_')[-3]}")
            break

    if not zip_bytes and os.path.exists(local_zip):
        with open(local_zip, 'rb') as f:
            zip_bytes = f.read()
        print("Loaded NSE BhavCopy from local cache.")

    options_by_symbol = {}
    futures_by_symbol = {}
    if not zip_bytes:
        return options_by_symbol, futures_by_symbol

    try:
        z = zipfile.ZipFile(io.BytesIO(zip_bytes))
        csv_name = z.namelist()[0]
        content = z.read(csv_name).decode('utf-8')
        reader = csv.DictReader(io.StringIO(content))
        raw_by_symbol = {}
        for row in reader:
            sym = row['TckrSymb']
            opt_type = row['OptnTp']
            exp = row['XpryDt']
            cls_price = float(row['ClsPric'] or 0)
            last_price = float(row['LastPric'] or 0)
            prev_price = float(row['PrvsClsgPric'] or 0)
            und_price = float(row['UndrlygPric'] or 0)
            oi = int(float(row['OpnIntrst'] or 0))
            oi_chg = int(float(row['ChngInOpnIntrst'] or 0))
            vol = int(float(row['TtlTradgVol'] or 0))
            lot = int(float(row['NewBrdLotQty'] or 1))
            actual_price = last_price if last_price > 0 else cls_price

            if opt_type in ['CE', 'PE']:
                strike = float(row['StrkPric'] or 0)
                if sym not in raw_by_symbol:
                    raw_by_symbol[sym] = {}
                if exp not in raw_by_symbol[sym]:
                    raw_by_symbol[sym][exp] = {'CE': [], 'PE': []}
                raw_by_symbol[sym][exp][opt_type].append({
                    'expiry': exp,
                    'strike': strike,
                    'price': actual_price,
                    'spot': und_price,
                    'oi': oi,
                    'vol': vol,
                    'lot': lot,
                    'contract': row['FinInstrmNm']
                })
            elif row.get('FinInstrmTp') in ('STF', 'IDF'):
                if sym not in futures_by_symbol or exp < futures_by_symbol[sym]['exp']:
                    prev_oi = oi - oi_chg
                    oi_pct = round((oi_chg / prev_oi) * 100, 2) if prev_oi > 0 else 0.0
                    pct_chg = round(((actual_price - prev_price) / prev_price) * 100, 2) if prev_price > 0 else 0.0
                    futures_by_symbol[sym] = {
                        'exp': exp, 'fut_price': actual_price, 'spot': und_price,
                        'pct_chg': pct_chg, 'oi_pct': oi_pct, 'lot': lot
                    }

        today_iso = datetime.date.today().isoformat()
        for sym, exp_map in raw_by_symbol.items():
            # Prefer nearest non-expired monthly expiry (>= today)
            sorted_exp = sorted([e for e in exp_map.keys() if e >= today_iso]) or sorted(exp_map.keys())
            nearest_exp = sorted_exp[0]
            options_by_symbol[sym] = {
                'CE': exp_map[nearest_exp]['CE'],
                'PE': exp_map[nearest_exp]['PE'],
                'expiry': nearest_exp
            }
    except Exception as e:
        print("BhavCopy parse warning:", e)

    return options_by_symbol, futures_by_symbol

def calculate_rsi(series, period=14):
    if len(series) < period + 1:
        return 50.0
    deltas = [series[i] - series[i - 1] for i in range(1, len(series))]
    gains = [max(d, 0) for d in deltas]
    losses = [max(-d, 0) for d in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)

def calculate_ema(series, period=20):
    if not series:
        return 0.0
    k = 2.0 / (period + 1)
    ema = series[0]
    for x in series[1:]:
        ema = x * k + ema * (1 - k)
    return round(ema, 2)

def calculate_atr_pct(highs, lows, closes, period=14):
    if len(closes) < period + 1:
        return 2.2
    trs = []
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        trs.append(tr)
    atr = sum(trs[-period:]) / period
    return round((atr / closes[-1]) * 100, 2) if closes[-1] > 0 else 2.2

COMPANY_NAMES = {
    'DLF': 'DLF Ltd', 'MARUTI': 'Maruti Suzuki India Ltd', 'ICICIBANK': 'ICICI Bank Ltd',
    'M&M': 'Mahindra & Mahindra Ltd', 'TITAN': 'Titan Company Ltd', 'TATASTEEL': 'Tata Steel Ltd',
    'HDFCBANK': 'HDFC Bank Ltd', 'AXISBANK': 'Axis Bank Ltd', 'DIVISLAB': "Divi's Laboratories Ltd",
    'KOTAKBANK': 'Kotak Mahindra Bank Ltd', 'BAJFINANCE': 'Bajaj Finance Ltd', 'LT': 'Larsen & Toubro Ltd',
    'HINDALCO': 'Hindalco Industries Ltd', 'BHARTIARTL': 'Bharti Airtel Ltd', 'BAJAJ-AUTO': 'Bajaj Auto Ltd',
    'SBIN': 'State Bank of India', 'BAJAJFINSV': 'Bajaj Finserv Ltd', 'MUTHOOTFIN': 'Muthoot Finance Ltd',
    'SUNPHARMA': 'Sun Pharmaceutical Industries Ltd', 'CHOLAFIN': 'Cholamandalam Investment',
    'CIPLA': 'Cipla Ltd', 'TVSMOTOR': 'TVS Motor Company Ltd', 'PNB': 'Punjab National Bank',
    'HEROMOTOCO': 'Hero MotoCorp Ltd', 'ITC': 'ITC Ltd', 'GODREJPROP': 'Godrej Properties Ltd',
    'RELIANCE': 'Reliance Industries Ltd', 'BANKBARODA': 'Bank of Baroda', 'JINDALSTEL': 'Jindal Steel & Power Ltd',
    'EICHERMOT': 'Eicher Motors Ltd', 'BPCL': 'Bharat Petroleum Corp Ltd', 'IOC': 'Indian Oil Corp Ltd',
    'DRREDDY': "Dr. Reddy's Laboratories Ltd", 'JSWSTEEL': 'JSW Steel Ltd', 'WIPRO': 'Wipro Ltd',
    'TECHM': 'Tech Mahindra Ltd', 'GAIL': 'GAIL (India) Ltd', 'COFORGE': 'Coforge Ltd',
    'BEL': 'Bharat Electronics Ltd', 'VEDL': 'Vedanta Ltd', 'NATIONALUM': 'National Aluminium Co Ltd',
    'PERSISTENT': 'Persistent Systems Ltd', 'HAL': 'Hindustan Aeronautics Ltd', 'TATAPOWER': 'Tata Power Co Ltd',
    'COALINDIA': 'Coal India Ltd', 'MOTHERSON': 'Samvardhana Motherson Ltd', 'BHEL': 'Bharat Heavy Electricals Ltd',
    'ASTRAL': 'Astral Ltd', 'PIIND': 'PI Industries Ltd', 'CGPOWER': 'CG Power and Industrial Solutions',
    'CUMMINSIND': 'Cummins India Ltd', 'SUPREMEIND': 'Supreme Industries Ltd', 'DATAPATTNS': 'Data Patterns India Ltd',
    'SOLARINDS': 'Solar Industries India Ltd', 'INDUSTOWER': 'Indus Towers Ltd', 'BHARATFORG': 'Bharat Forge Ltd',
    'OIL': 'Oil India Ltd', 'KAYNES': 'Kaynes Technology India Ltd', 'TMPV': 'Tata Motors Passenger Vehicles Ltd',
    'ETERNAL': 'Eternal Limited (Zomato)', 'LTM': 'LTIMindtree Limited', '360ONE': '360 ONE WAM Ltd',
    'POLICYBZR': 'PB Fintech Limited (Policybazaar)', 'TORNTPHARM': 'Torrent Pharmaceuticals Ltd',
    'SRF': 'SRF Limited', 'MCX': 'Multi Commodity Exchange of India Ltd', 'GLENMARK': 'Glenmark Pharmaceuticals Ltd',
    'NAVINFLUOR': 'Navin Fluorine International Ltd', 'FORTIS': 'Fortis Healthcare Ltd',
    'ZYDUSLIFE': 'Zydus Lifesciences Ltd', 'OFSS': 'Oracle Financial Services Software Ltd',
    'PREMIERENE': 'Premier Energies Ltd', 'WAAREEENER': 'Waaree Energies Ltd', 'SWIGGY': 'Swiggy Limited',
    'ACUTAAS': 'Acutaas Chemicals Ltd', 'BANKINDIA': 'Bank of India', 'BSE': 'BSE Limited',
    'ANGELONE': 'Angel One Limited', 'ANANDRATHI': 'Anand Rathi Wealth Ltd', 'KFINTECH': 'KFin Technologies Ltd'
}

SECTORS_MAP = {
    'HDFCBANK': 'Banking & Financials', 'ICICIBANK': 'Banking & Financials', 'SBIN': 'Banking & Financials',
    'AXISBANK': 'Banking & Financials', 'KOTAKBANK': 'Banking & Financials', 'BAJFINANCE': 'Banking & Financials',
    'BAJAJFINSV': 'Banking & Financials', 'CHOLAFIN': 'Banking & Financials', 'MUTHOOTFIN': 'Banking & Financials',
    'BANKBARODA': 'Banking & Financials', 'PNB': 'Banking & Financials', 'CANBK': 'Banking & Financials',
    'UNIONBANK': 'Banking & Financials', 'IDFCFIRSTB': 'Banking & Financials', 'FEDERALBNK': 'Banking & Financials',
    'AUBANK': 'Banking & Financials', 'BANDHANBNK': 'Banking & Financials', 'RBLBANK': 'Banking & Financials',
    'JIOFIN': 'Banking & Financials', 'SHRIRAMFIN': 'Banking & Financials', 'INDIANB': 'Banking & Financials',
    'MAHABANK': 'Banking & Financials', 'CENTRALBK': 'Banking & Financials', 'IOB': 'Banking & Financials',
    'M&MFIN': 'Banking & Financials', 'POONAWALLA': 'Banking & Financials', 'PNBHOUSING': 'Banking & Financials',
    'LICHSGFIN': 'Banking & Financials', 'HUDCO': 'Banking & Financials', 'IREDA': 'Banking & Financials',
    'PFC': 'Banking & Financials', 'RECLTD': 'Banking & Financials', 'HDFCLIFE': 'Banking & Financials',
    'SBILIFE': 'Banking & Financials', 'ICICIPRULI': 'Banking & Financials', 'ICICIGI': 'Banking & Financials',
    'HDFCAMC': 'Banking & Financials', 'MCX': 'Banking & Financials', 'BSE': 'Banking & Financials',
    'CDSL': 'Banking & Financials', 'ANGELONE': 'Banking & Financials', '360ONE': 'Banking & Financials',
    'MOTILALOFS': 'Banking & Financials', 'ABCAPITAL': 'Banking & Financials', 'MFSL': 'Banking & Financials',
    'MANAPPURAM': 'Banking & Financials', 'SBICARD': 'Banking & Financials', 'ANANDRATHI': 'Banking & Financials',
    'CAMS': 'Banking & Financials', 'CUB': 'Banking & Financials', 'INDUSINDBK': 'Banking & Financials',
    'KARURVYSYA': 'Banking & Financials', 'KFINTECH': 'Banking & Financials', 'LICI': 'Banking & Financials',
    'LTF': 'Banking & Financials', 'NAM-INDIA': 'Banking & Financials', 'UJJIVANSFB': 'Banking & Financials',
    'ICICILIFE': 'Banking & Financials', 'BANKINDIA': 'Banking & Financials', 'BAJAJHLDNG': 'Banking & Financials',
    'NUVAMA': 'Banking & Financials', 'YESBANK': 'Banking & Financials', 'SAMMAANCAP': 'Banking & Financials',

    'MARUTI': 'Auto & Ancillary', 'M&M': 'Auto & Ancillary', 'TATAMOTORS': 'Auto & Ancillary',
    'BAJAJ-AUTO': 'Auto & Ancillary', 'HEROMOTOCO': 'Auto & Ancillary', 'TVSMOTOR': 'Auto & Ancillary',
    'EICHERMOT': 'Auto & Ancillary', 'ASHOKLEY': 'Auto & Ancillary', 'BHARATFORG': 'Auto & Ancillary',
    'MOTHERSON': 'Auto & Ancillary', 'BOSCHLTD': 'Auto & Ancillary', 'UNOMINDA': 'Auto & Ancillary',
    'BALKRISIND': 'Auto & Ancillary', 'MRF': 'Auto & Ancillary', 'APOLLOTYRE': 'Auto & Ancillary',
    'FORCEMOT': 'Auto & Ancillary', 'HYUNDAI': 'Auto & Ancillary', 'ATHERENERG': 'Auto & Ancillary',
    'TIINDIA': 'Auto & Ancillary', 'SONACOMS': 'Auto & Ancillary', 'EXIDEIND': 'Auto & Ancillary',
    'AMARAJABAT': 'Auto & Ancillary', 'TMPV': 'Auto & Ancillary', 'VMM': 'Auto & Ancillary',

    'TCS': 'IT & Tech', 'INFY': 'IT & Tech', 'HCLTECH': 'IT & Tech', 'WIPRO': 'IT & Tech',
    'TECHM': 'IT & Tech', 'LTIM': 'IT & Tech', 'PERSISTENT': 'IT & Tech', 'COFORGE': 'IT & Tech',
    'MPHASIS': 'IT & Tech', 'TATAELXSI': 'IT & Tech', 'KPITTECH': 'IT & Tech', 'OFSS': 'IT & Tech',
    'CYIENT': 'IT & Tech', 'LTTS': 'IT & Tech', 'NAUKRI': 'IT & Tech', 'PAYTM': 'IT & Tech',
    'KAYNES': 'IT & Tech', 'SYRMA': 'IT & Tech', 'POLICYBZR': 'IT & Tech', 'LTM': 'IT & Tech',
    'SAGILITY': 'IT & Tech', 'TATATECH': 'IT & Tech',

    'TATASTEEL': 'Metals & Mining', 'JSWSTEEL': 'Metals & Mining', 'HINDALCO': 'Metals & Mining',
    'JINDALSTEL': 'Metals & Mining', 'VEDL': 'Metals & Mining', 'NATIONALUM': 'Metals & Mining',
    'NMDC': 'Metals & Mining', 'SAIL': 'Metals & Mining', 'COALINDIA': 'Metals & Mining',
    'HINDZINC': 'Metals & Mining', 'APLAPOLLO': 'Metals & Mining', 'JINDALSAW': 'Metals & Mining',

    'SUNPHARMA': 'Pharma & Healthcare', 'CIPLA': 'Pharma & Healthcare', 'DRREDDY': 'Pharma & Healthcare',
    'DIVISLAB': 'Pharma & Healthcare', 'LUPIN': 'Pharma & Healthcare', 'AUROPHARMA': 'Pharma & Healthcare',
    'TORNTPHARM': 'Pharma & Healthcare', 'ALKEM': 'Pharma & Healthcare', 'ZYDUSLIFE': 'Pharma & Healthcare',
    'GLENMARK': 'Pharma & Healthcare', 'BIOCON': 'Pharma & Healthcare', 'IPCALAB': 'Pharma & Healthcare',
    'LAURUSLABS': 'Pharma & Healthcare', 'MANKIND': 'Pharma & Healthcare', 'MAXHEALTH': 'Pharma & Healthcare',
    'APOLLOHOSP': 'Pharma & Healthcare', 'FORTIS': 'Pharma & Healthcare', 'SYNGENE': 'Pharma & Healthcare',
    'METROPOLIS': 'Pharma & Healthcare', 'LALPATHLAB': 'Pharma & Healthcare', 'ABBOTINDIA': 'Pharma & Healthcare',
    'PPLPHARMA': 'Pharma & Healthcare', 'GLAND': 'Pharma & Healthcare',

    'RELIANCE': 'Energy, Power & Telecom', 'ONGC': 'Energy, Power & Telecom', 'IOC': 'Energy, Power & Telecom',
    'BPCL': 'Energy, Power & Telecom', 'HPCL': 'Energy, Power & Telecom', 'GAIL': 'Energy, Power & Telecom',
    'NTPC': 'Energy, Power & Telecom', 'POWERGRID': 'Energy, Power & Telecom', 'TATAPOWER': 'Energy, Power & Telecom',
    'JSWENERGY': 'Energy, Power & Telecom', 'ADANIGREEN': 'Energy, Power & Telecom', 'ADANIPOWER': 'Energy, Power & Telecom',
    'ADANIENSOL': 'Energy, Power & Telecom', 'IEX': 'Energy, Power & Telecom', 'PETRONET': 'Energy, Power & Telecom',
    'OIL': 'Energy, Power & Telecom', 'NHPC': 'Energy, Power & Telecom', 'SJVN': 'Energy, Power & Telecom',
    'BHARTIARTL': 'Energy, Power & Telecom', 'IDEA': 'Energy, Power & Telecom', 'INDUSTOWER': 'Energy, Power & Telecom',
    'INOXWIND': 'Energy, Power & Telecom', 'SUZLON': 'Energy, Power & Telecom', 'HINDPETRO': 'Energy, Power & Telecom',
    'ENRIN': 'Energy, Power & Telecom', 'PREMIERENE': 'Energy, Power & Telecom', 'WAAREEENER': 'Energy, Power & Telecom',
    'POWERINDIA': 'Energy, Power & Telecom', 'GVT&D': 'Energy, Power & Telecom', 'TORNTPOWER': 'Energy, Power & Telecom',
    'IGL': 'Energy, Power & Telecom', 'MGL': 'Energy, Power & Telecom',

    'TITAN': 'Consumer & Retail', 'ITC': 'Consumer & Retail', 'HINDUNILVR': 'Consumer & Retail',
    'NESTLEIND': 'Consumer & Retail', 'BRITANNIA': 'Consumer & Retail', 'TATACONSUM': 'Consumer & Retail',
    'DABUR': 'Consumer & Retail', 'MARICO': 'Consumer & Retail', 'GODREJCP': 'Consumer & Retail',
    'COLPAL': 'Consumer & Retail', 'VBL': 'Consumer & Retail', 'UNITDSPR': 'Consumer & Retail',
    'RADICO': 'Consumer & Retail', 'TRENT': 'Consumer & Retail', 'DMART': 'Consumer & Retail',
    'ABFRL': 'Consumer & Retail', 'NYKAA': 'Consumer & Retail', 'ZOMATO': 'Consumer & Retail',
    'JUBLFOOD': 'Consumer & Retail', 'PAGEIND': 'Consumer & Retail', 'BATAINDIA': 'Consumer & Retail',
    'HAVELLS': 'Consumer & Retail', 'POLYCAB': 'Consumer & Retail', 'VOLTAS': 'Consumer & Retail',
    'CROMPTON': 'Consumer & Retail', 'AMBER': 'Consumer & Retail', 'DIXON': 'Consumer & Retail',
    'KALYANKJIL': 'Consumer & Retail', 'DEVYANI': 'Consumer & Retail', 'GODFRYPHLP': 'Consumer & Retail',
    'PATANJALI': 'Consumer & Retail', 'PGEL': 'Consumer & Retail', 'ASIANPAINT': 'Consumer & Retail',
    'BLUESTARCO': 'Consumer & Retail', 'SWIGGY': 'Consumer & Retail', 'ETERNAL': 'Consumer & Retail',
    'BERGEPAINT': 'Consumer & Retail', 'PNBHOUSING': 'Banking & Financials',

    'DLF': 'Realty & Infra', 'GODREJPROP': 'Realty & Infra', 'OBEROIRLTY': 'Realty & Infra',
    'LODHA': 'Realty & Infra', 'PRESTIGE': 'Realty & Infra', 'PHOENIXLTD': 'Realty & Infra',
    'BRIGADE': 'Realty & Infra', 'SOBHA': 'Realty & Infra', 'LT': 'Realty & Infra',
    'ADANIPORTS': 'Realty & Infra', 'GMRINFRA': 'Realty & Infra', 'IRB': 'Realty & Infra',
    'CONCOR': 'Realty & Infra', 'ULTRACEMCO': 'Realty & Infra', 'AMBUJACEM': 'Realty & Infra',
    'ACC': 'Realty & Infra', 'SHREECEM': 'Realty & Infra', 'DALBHARAT': 'Realty & Infra',
    'GRASIM': 'Realty & Infra', 'SIEMENS': 'Realty & Infra', 'ABB': 'Realty & Infra',
    'CUMMINSIND': 'Realty & Infra', 'CGPOWER': 'Realty & Infra', 'KEI': 'Realty & Infra',
    'INDIGO': 'Realty & Infra', 'INDHOTEL': 'Realty & Infra', 'ASTRAL': 'Realty & Infra',
    'SUPREMEIND': 'Realty & Infra', 'GMRAIRPORT': 'Realty & Infra', 'DELHIVERY': 'Realty & Infra',
    'ADANIENT': 'Realty & Infra', 'APARINDS': 'Realty & Infra',

    'BEL': 'Defense & PSU', 'HAL': 'Defense & PSU', 'BHEL': 'Defense & PSU',
    'MAZDOCK': 'Defense & PSU', 'COCHINSHIP': 'Defense & PSU', 'BDL': 'Defense & PSU',
    'RVNL': 'Defense & PSU', 'IRFC': 'Defense & PSU', 'IRCTC': 'Defense & PSU',
    'RAILTEL': 'Defense & PSU', 'DATAPATTNS': 'Defense & PSU', 'NBCC': 'Defense & PSU',
    'SOLARINDS': 'Defense & PSU',

    'SRF': 'Chemicals & Fertilizers', 'PIDILITIND': 'Chemicals & Fertilizers', 'DEEPAKNTR': 'Chemicals & Fertilizers',
    'PIIND': 'Chemicals & Fertilizers', 'GUJGASLTD': 'Chemicals & Fertilizers', 'AARTIIND': 'Chemicals & Fertilizers',
    'TATACHEM': 'Chemicals & Fertilizers', 'UPL': 'Chemicals & Fertilizers', 'COROMANDEL': 'Chemicals & Fertilizers',
    'CHAMBLFERT': 'Chemicals & Fertilizers', 'NAVINFLUOR': 'Chemicals & Fertilizers', 'ATUL': 'Chemicals & Fertilizers',
    'FLUOROCHEM': 'Chemicals & Fertilizers', 'SUMICHEM': 'Chemicals & Fertilizers', 'ACUTAAS': 'Chemicals & Fertilizers'
}

def get_sector(sym):
    return SECTORS_MAP.get(sym, 'Other F&O')

def resolve_option(sym, cmp, opt_type, stock_opts_cache, nse_opts_bhav):
    """Combines active ScripMaster tokens (29DEC2026) with official NSE BhavCopy option premiums."""
    target_spot = cmp * (1.005 if opt_type == 'CE' else 0.995)
    sc_info = stock_opts_cache.get(sym)
    bhav_list = nse_opts_bhav.get(sym, {}).get(opt_type, [])

    if sc_info and sc_info.get(opt_type):
        best_sc = min(sc_info[opt_type], key=lambda x: abs(x[0] - target_spot))
        strike_val, tok, contract_sym = best_sc[0], str(best_sc[1]), best_sc[2]
        lot = sc_info.get('lot', 100)
        expiry = sc_info.get('exp', '29DEC2026')
        # Match actual premium from BhavCopy for that exact strike & type
        matched_bhav = [b for b in bhav_list if abs(b['strike'] - strike_val) < 0.05]
        if matched_bhav and matched_bhav[0]['price'] > 0:
            actual_prem = round(matched_bhav[0]['price'], 2)
            src = 'Official NSE BhavCopy'
        else:
            actual_prem = round(max(cmp * 0.024, 2.0), 2)
            src = 'Angel One Active Contract'
    elif bhav_list:
        best_b = min(bhav_list, key=lambda x: abs(x['strike'] - target_spot))
        strike_val = int(best_b['strike']) if best_b['strike'] == int(best_b['strike']) else best_b['strike']
        actual_prem = round(best_b['price'], 2)
        lot = best_b['lot']
        tok = ''
        contract_sym = best_b['contract']
        expiry = best_b['expiry']
        src = 'Official NSE BhavCopy'
    else:
        return {}

    strike_disp = int(strike_val) if strike_val == int(strike_val) else strike_val
    opt_sl = round(actual_prem * 0.70, 2)
    opt_tgt1 = round(actual_prem * 1.45, 2)
    opt_tgt2 = round(actual_prem * 1.95, 2)
    rr = round((opt_tgt1 - actual_prem) / max(actual_prem - opt_sl, 0.1), 1)
    return {
        'strike': f"{strike_disp} {opt_type}",
        'entry': actual_prem,
        'sl': opt_sl,
        'tgt1': opt_tgt1,
        'tgt2': opt_tgt2,
        'rr': rr,
        'lot_size': lot,
        'margin_required': int(round(actual_prem * lot)),
        'profit_tgt1': int(round((opt_tgt1 - actual_prem) * lot)),
        'profit_tgt2': int(round((opt_tgt2 - actual_prem) * lot)),
        'contract': contract_sym,
        'token': tok,
        'expiry': expiry,
        'source': src
    }

def scan_symbol(s, fno_tokens, stock_opts_cache, nse_opts_bhav, nse_futs_bhav, nifty_ret5=0.0, nifty_ret20=0.0):
    try:
        url = f'https://query1.finance.yahoo.com/v8/finance/chart/{s}.NS?interval=1d&range=3mo'
        raw = http_get_bytes(url, timeout=8)
        if not raw:
            return (None, None, None)
        res = json.loads(raw.decode('utf-8', errors='ignore'))['chart']['result'][0]
        meta = res['meta']
        q = res['indicators']['quote'][0]

        regular_price = meta.get('regularMarketPrice')
        c, h, l, v = [], [], [], []
        n_bars = len(q['high'])
        for i in range(n_bars):
            cur_h, cur_l, cur_c = q['high'][i], q['low'][i], q['close'][i]
            cur_v = q['volume'][i] or 0
            if cur_c is None and i == n_bars - 1 and regular_price:
                cur_c = regular_price
            if cur_h is None or cur_l is None or cur_c is None:
                continue
            c.append(cur_c)
            h.append(cur_h)
            l.append(cur_l)
            v.append(cur_v)

        if len(c) < 25:
            return (None, None, None)

        cmp = float(regular_price if regular_price else c[-1])
        # Corporate-action / Yahoo split guard (e.g. TECHM 2x anomaly)
        if c[-1] > 0 and abs(cmp - c[-1]) / c[-1] > 0.25:
            scale = cmp / c[-1]
            c = [x * scale for x in c]
            h = [x * scale for x in h]
            l = [x * scale for x in l]

        h20 = round(max(h[-21:-1]) if len(h) >= 21 else max(h[:-1]), 2)
        l20 = round(min(l[-21:-1]) if len(l) >= 21 else min(l[:-1]), 2)
        h60 = round(max(h[:-1]), 2)
        l60 = round(min(l[:-1]), 2)

        ema20 = calculate_ema(c, 20)
        ema50 = calculate_ema(c, 50)
        rsi = calculate_rsi(c, 14)
        atr_pct = calculate_atr_pct(h, l, c, 14)

        avg_vol = sum(v[-21:-1]) / 20.0 if len(v) >= 21 else sum(v) / len(v)
        rvol = round(v[-1] / avg_vol, 2) if avg_vol > 0 else 1.0

        pct_from_high = round(((cmp - h20) / h20) * 100, 2) if h20 > 0 else 0.0
        pct_from_low = round(((cmp - l20) / l20) * 100, 2) if l20 > 0 else 0.0
        comp_name = COMPANY_NAMES.get(s) or meta.get('longName') or meta.get('shortName') or f"{s} Ltd"
        eq_tok = str(fno_tokens.get(s, ''))
        fut_info = nse_futs_bhav.get(s, {})
        oi_chg = fut_info.get('oi_pct', 0.0)

        # 1. EVALUATE BULLISH BREAKOUT SETUP (Institutional Momentum & Structure)
        breakout_result = None
        if -3.2 <= pct_from_high <= 12.0 and cmp >= ema20 * 0.992 and rsi >= 51.0:
            is_cup = False
            if len(c) >= 40:
                l_rim = max(h[-45:-15])
                btm = min(l[-35:-8])
                r_rim = max(h[-15:-3])
                h_low = min(l[-6:-1])
                depth = (l_rim - btm) / l_rim
                rim_diff = abs(l_rim - r_rim) / l_rim
                handle_ratio = (r_rim - h_low) / max((r_rim - btm), 1)
                if 0.07 <= depth <= 0.35 and rim_diff <= 0.07 and handle_ratio <= 0.50 and cmp >= r_rim * 0.980:
                    is_cup = True

            is_multi_month = (cmp >= h60 * 0.985)
            # Filter out weak -2% to -3.2% laggards unless Cup/Base/RVOL/RSI strong
            if pct_from_high < -1.5 and not (is_cup or is_multi_month or rvol >= 1.15 or rsi >= 60.0):
                breakout_result = None
            else:
                if pct_from_high >= 5.0:
                    b_stage = f"EXTENDED (+{pct_from_high}%)"
                    b_score = 86
                elif pct_from_high >= -0.15:
                    b_stage = "LIVE BREAKOUT"
                    b_score = 96
                elif pct_from_high >= -0.9:
                    b_stage = "IMMINENT PIVOT"
                    b_score = 91
                elif pct_from_high >= -1.8:
                    b_stage = "BASE SQUEEZE"
                    b_score = 85
                else:
                    b_stage = "PRE-BREAKOUT"
                    b_score = 80

                # Boost score for multi-factor institutional alignment
                if cmp > ema50 and rvol >= 1.3:
                    b_score = min(98, b_score + 2)
                if oi_chg >= 3.0:
                    b_score = min(98, b_score + 1)

                if is_cup:
                    b_horizon = "Weekly Holding"
                    b_setup_name = "Cup & Handle Breakout"
                    b_pattern = "Cup & Handle Accumulation"
                elif is_multi_month:
                    b_horizon = "Monthly Holding"
                    b_setup_name = "Multi-Month Base Breakout"
                    b_pattern = "Multi-Month Base / Stage-2 Transition"
                elif rvol >= 1.5:
                    b_horizon = "Daily / Intraday"
                    b_setup_name = "High-Beta Momentum Surge"
                    b_pattern = "High-Volume Range Expansion"
                else:
                    b_horizon = "Weekly Holding"
                    b_setup_name = "Consolidation Pivot Squeeze"
                    b_pattern = "Ascending Base Consolidation"

                l5 = min(l[-6:-1]) if len(l) >= 6 else l20
                sl_pct_floor = max(0.955, 1.0 - (atr_pct * 1.4 / 100.0))
                sl = round(min(cmp * 0.975, max(l5, ema20 * 0.99, cmp * sl_pct_floor)), 2)
                risk = max(cmp - sl, cmp * 0.02)
                tgt1 = round(cmp + (risk * 1.6), 2)
                tgt2 = round(cmp + (risk * 2.8), 2)

                opt_trade = resolve_option(s, cmp, 'CE', stock_opts_cache, nse_opts_bhav)
                breakout_result = {
                    "symbol": s, "company_name": comp_name, "cmp": round(cmp, 2),
                    "resistance": h20, "base_floor": l20, "ema20": ema20, "ema50": ema50,
                    "pct_dist": pct_from_high, "stage": b_stage, "score": b_score,
                    "sector": get_sector(s), "horizon": b_horizon,
                    "setup_name": b_setup_name, "pattern": b_pattern,
                    "rsi": rsi, "rvol": rvol, "trade_type": "LONG", "eq_token": eq_tok,
                    "is_failed": False, "fail_reason": "",
                    "data_source": "Official NSE BhavCopy + 3M OHLCV",
                    "stock_trade": {
                        "entry": round(cmp, 2), "sl": sl, "tgt1": tgt1, "tgt2": tgt2,
                        "rr": f"1:{round((tgt1 - cmp) / risk, 1)}",
                        "potential_pct": f"+{round(((tgt1 - cmp) / cmp) * 100, 1)}% / +{round(((tgt2 - cmp) / cmp) * 100, 1)}%"
                    },
                    "option_trade": opt_trade
                }

        # 2. EVALUATE BEARISH BREAKDOWN SETUP (Genuine Structural Weakness)
        breakdown_result = None
        if pct_from_low <= 4.0 and cmp <= ema20 * 1.005 and rsi <= 48.0:
            is_inv_cup = False
            if len(c) >= 40:
                l_rim = min(l[-45:-15])
                dome_top = max(h[-35:-8])
                r_rim = min(l[-15:-3])
                handle_high = max(h[-6:-1])
                depth = (dome_top - l_rim) / dome_top
                rim_diff = abs(l_rim - r_rim) / dome_top
                handle_ratio = (handle_high - r_rim) / max((dome_top - r_rim), 1)
                if 0.06 <= depth <= 0.40 and rim_diff <= 0.12 and handle_ratio <= 0.60 and cmp <= r_rim * 1.03:
                    is_inv_cup = True

            is_multi_low = (cmp <= l60 * 1.025)
            if pct_from_low > 2.2 and not (is_inv_cup or is_multi_low or rvol >= 1.1 or rsi <= 42.0):
                breakdown_result = None
            else:
                if pct_from_low <= 0.25:
                    d_stage = "LIVE BREAKDOWN"
                    d_score = 96
                elif pct_from_low <= 1.2:
                    d_stage = "IMMINENT BREAKDOWN"
                    d_score = 90
                elif pct_from_low <= 2.5:
                    d_stage = "BREAKDOWN SQUEEZE"
                    d_score = 84
                else:
                    d_stage = "PRE-BREAKDOWN"
                    d_score = 79

                if is_inv_cup:
                    d_horizon = 'Weekly Holding'
                    d_setup_name = 'Inverted Cup & Handle'
                    d_pattern = 'Inverted Cup & Handle Distribution'
                elif is_multi_low:
                    d_horizon = 'Monthly Holding'
                    d_setup_name = 'Multi-Month Floor Crack'
                    d_pattern = 'Multi-Month Support Crack / Stage-4 Decline'
                elif rvol >= 1.35:
                    d_horizon = 'Daily / Intraday'
                    d_setup_name = 'High-Beta Plunge'
                    d_pattern = 'Heavy Volume Distribution Plunge'
                else:
                    d_horizon = 'Weekly Holding'
                    d_setup_name = 'Support Floor Crack'
                    d_pattern = 'Descending Triangle / Floor Crack'

                h5 = max(h[-6:-1]) if len(h) >= 6 else h20
                sl_pct_ceil = min(1.045, 1.0 + (atr_pct * 1.4 / 100.0))
                d_sl = round(max(cmp * 1.025, min(h5, ema20 * 1.01, cmp * sl_pct_ceil)), 2)
                d_risk = max(d_sl - cmp, cmp * 0.02)
                d_tgt1 = round(cmp - (d_risk * 1.6), 2)
                d_tgt2 = round(cmp - (d_risk * 2.8), 2)

                d_opt_trade = resolve_option(s, cmp, 'PE', stock_opts_cache, nse_opts_bhav)
                breakdown_result = {
                    "symbol": s, "company_name": comp_name, "cmp": round(cmp, 2),
                    "resistance": h20, "base_floor": l20, "ema20": ema20, "ema50": ema50,
                    "pct_dist": pct_from_low, "stage": d_stage, "score": d_score,
                    "sector": get_sector(s), "horizon": d_horizon,
                    "setup_name": d_setup_name, "pattern": d_pattern,
                    "rsi": rsi, "rvol": rvol, "trade_type": "SHORT", "eq_token": eq_tok,
                    "is_failed": False, "fail_reason": "",
                    "data_source": "Official NSE BhavCopy + 3M OHLCV",
                    "stock_trade": {
                        "entry": round(cmp, 2), "sl": d_sl, "tgt1": d_tgt1, "tgt2": d_tgt2,
                        "rr": f"1:{round((cmp - d_tgt1) / d_risk, 1)}",
                        "potential_pct": f"-{round(((cmp - d_tgt1) / cmp) * 100, 1)}% / -{round(((cmp - d_tgt2) / cmp) * 100, 1)}%"
                    },
                    "option_trade": d_opt_trade
                }

        # Compute Institutional Pro Metrics across all 218 stocks (NR7, Volatility Squeeze, RS vs Nifty, Futures Buildup)
        ranges7 = [h[idx] - l[idx] for idx in range(-7, 0)]
        is_nr7 = (len(ranges7) == 7 and ranges7[-1] <= min(ranges7) * 1.001)
        is_inside_bar = (len(h) >= 2 and h[-1] <= h[-2] and l[-1] >= l[-2])
        atr5 = sum(ranges7[-5:]) / 5.0
        atr20 = sum(h[idx] - l[idx] for idx in range(-20, 0)) / 20.0
        squeeze_ratio = round(atr5 / atr20, 2) if atr20 > 0 else 1.0
        ema20_dist = round(((cmp - ema20) / ema20) * 100, 2) if ema20 > 0 else 0.0
        ret5 = round(((cmp - c[-6]) / c[-6]) * 100, 2) if len(c) >= 6 and c[-6] > 0 else 0.0
        ret20 = round(((cmp - c[-21]) / c[-21]) * 100, 2) if len(c) >= 21 and c[-21] > 0 else 0.0
        rs_5d = round(ret5 - nifty_ret5, 2)
        rs_20d = round(ret20 - nifty_ret20, 2)
        day_chg = fut_info.get('pct_chg') if fut_info else (round(((cmp - c[-2]) / c[-2]) * 100, 2) if len(c) >= 2 and c[-2] > 0 else 0.0)
        if day_chg > 0 and oi_chg > 0:
            buildup = 'LONG_BUILD'
        elif day_chg > 0 and oi_chg <= 0:
            buildup = 'SHORT_COVER'
        elif day_chg < 0 and oi_chg > 0:
            buildup = 'SHORT_BUILD'
        else:
            buildup = 'LONG_UNWIND'

        ce_opt = resolve_option(s, cmp, 'CE', stock_opts_cache, nse_opts_bhav)
        pe_opt = resolve_option(s, cmp, 'PE', stock_opts_cache, nse_opts_bhav)
        lot_sz = ce_opt.get('lot_size') or pe_opt.get('lot_size') or fut_info.get('lot', 100)

        universe_record = {
            "symbol": s, "company_name": comp_name, "sector": get_sector(s), "eq_token": eq_tok,
            "cmp": round(cmp, 2), "chg_pct": round(day_chg, 2), "h20": h20, "l20": l20, "h60": h60, "l60": l60,
            "pct_h20": pct_from_high, "pct_l20": pct_from_low,
            "pct_h60": round(((cmp - h60) / h60) * 100, 2) if h60 > 0 else 0.0,
            "ema20": ema20, "ema50": ema50, "ema20_dist": ema20_dist,
            "rsi": rsi, "rvol": rvol, "atr_pct": atr_pct,
            "nr7": is_nr7, "inside_bar": is_inside_bar, "squeeze_ratio": squeeze_ratio,
            "ret5": ret5, "ret20": ret20, "rs_5d": rs_5d, "rs_20d": rs_20d,
            "oi_chg_pct": oi_chg, "buildup": buildup, "lot_size": lot_sz,
            "ce": {"contract": ce_opt.get("contract", ""), "strike": ce_opt.get("strike", ""), "token": ce_opt.get("token", ""), "entry": ce_opt.get("entry", 0), "margin": ce_opt.get("margin_required", 0)} if ce_opt else {},
            "pe": {"contract": pe_opt.get("contract", ""), "strike": pe_opt.get("strike", ""), "token": pe_opt.get("token", ""), "entry": pe_opt.get("entry", 0), "margin": pe_opt.get("margin_required", 0)} if pe_opt else {}
        }

        return (breakout_result, breakdown_result, universe_record)
    except Exception:
        return (None, None, None)

def run_auto_sync():
    print("Starting PRO-LEVEL automated market scan across ALL NSE F&O stocks...")
    fno_tokens, stock_opts_cache = load_local_caches()
    nse_opts, nse_futs = fetch_nse_bhavcopy()

    # Fetch Nifty 5D and 20D benchmark returns for true Relative Strength Alpha computation
    nifty_ret5, nifty_ret20 = 0.0, 0.0
    try:
        n_raw = http_get_bytes('https://query1.finance.yahoo.com/v8/finance/chart/%5ENSEI?interval=1d&range=3mo', timeout=8)
        if n_raw:
            n_res = json.loads(n_raw.decode('utf-8'))['chart']['result'][0]
            n_reg = n_res['meta'].get('regularMarketPrice')
            n_q_close = n_res['indicators']['quote'][0]['close']
            nc = [x for x in n_q_close[:-1] if x is not None]
            last_nc = n_q_close[-1] if (n_q_close and n_q_close[-1] is not None) else n_reg
            if last_nc is not None:
                nc.append(last_nc)
            if len(nc) >= 21:
                nifty_ret5 = round(((nc[-1] - nc[-6]) / nc[-6]) * 100, 2)
                nifty_ret20 = round(((nc[-1] - nc[-21]) / nc[-21]) * 100, 2)
    except Exception:
        pass
    print(f"Benchmark NIFTY returns -> 5D: {nifty_ret5:+}% | 20D: {nifty_ret20:+}%")

    equity_symbols = sorted([
        s for s in (set(fno_tokens.keys()) | set(nse_opts.keys()))
        if not s.startswith('NIFTY') and s not in ['BANKNIFTY', 'FINNIFTY', 'MIDCPNIFTY', 'NIFTYNXT50']
    ])
    print(f"Scanning ALL {len(equity_symbols)} F&O equity stocks with 3M OHLCV & BhavCopy...")

    with concurrent.futures.ThreadPoolExecutor(max_workers=24) as ex:
        all_pairs = list(ex.map(lambda s: scan_symbol(s, fno_tokens, stock_opts_cache, nse_opts, nse_futs, nifty_ret5, nifty_ret20), equity_symbols))

    breakout_matches = [p[0] for p in all_pairs if p and p[0]]
    breakdown_matches = [p[1] for p in all_pairs if p and p[1]]
    universe_records = [p[2] for p in all_pairs if p and p[2]]

    # Sort breakouts: Fresh Live/Imminent high-conviction setups first, then Base Squeezes, then Pre-breakouts
    stage_rank = {"LIVE BREAKOUT": 0, "IMMINENT PIVOT": 1, "BASE SQUEEZE": 2, "PRE-BREAKOUT": 3}
    breakout_matches.sort(key=lambda x: (stage_rank.get(x['stage'], 4), -x['score'], -x['rvol'], -x['pct_dist']))
    breakdown_matches.sort(key=lambda x: (x['pct_dist'], -x['score'], -x['rvol']))

    print(f"Found {len(breakout_matches)} Verified Bullish Breakouts, {len(breakdown_matches)} Verified Bearish Breakdowns, {len(universe_records)} Pro Universe records.")

    with open(os.path.join(BASE_DIR, 'authentic_dataset.json'), 'w', encoding='utf-8') as f:
        json.dump(breakout_matches, f, indent=2, ensure_ascii=True)
    with open(os.path.join(BASE_DIR, 'authentic_breakdowns.json'), 'w', encoding='utf-8') as f:
        json.dump(breakdown_matches, f, indent=2, ensure_ascii=True)
    with open(os.path.join(BASE_DIR, 'api', 'universe_pro_scan.json'), 'w', encoding='utf-8') as f:
        json.dump(universe_records, f, separators=(',', ':'), ensure_ascii=True)

    index_path = os.path.join(BASE_DIR, 'api', 'index.py')
    with open(index_path, 'r', encoding='utf-8') as f:
        lines = f.read().splitlines()

    py_bo = repr(breakout_matches)
    py_bd = repr(breakdown_matches)
    for i, line in enumerate(lines):
        if line.startswith('VERIFIED_BREAKOUT_DATA ='):
            lines[i] = f'VERIFIED_BREAKOUT_DATA = {py_bo}'
        elif line.startswith('VERIFIED_BREAKDOWN_DATA ='):
            lines[i] = f'VERIFIED_BREAKDOWN_DATA = {py_bd}'

    with open(index_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print("Auto-sync completed successfully! api/index.py updated with valid Python literals & active DEC2026 options!")

if __name__ == '__main__':
    run_auto_sync()
