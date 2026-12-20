# -*- coding: utf-8 -*-
"""A 股与港股行情、股票列表、现金分红及汇率数据服务。"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

SH_TZ = timezone(timedelta(hours=8))

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
_HEADERS = {
    "User-Agent": _UA,
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://quote.eastmoney.com/",
}

_A_SHARE_FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
_UT_TOKEN = "bd1d9ddb04089700cf9c27f6f7426281"
_PUSH_HOSTS = ["push2.eastmoney.com", "82.push2.eastmoney.com", "push2delay.eastmoney.com"]
_DATACENTER_HOSTS = ["datacenter-web.eastmoney.com", "datacenter.eastmoney.com"]
_CLIST_PATH = "/api/qt/clist/get"
_QUOTE_PATH = "/api/qt/stock/get"
_DIVIDEND_PATH = "/api/data/v1/get"
_DIVIDEND_REPORT = "RPT_SHAREBONUS_DET"
_HK_DIVIDEND_PATH = "/securities/api/data/v1/get"
_HK_DIVIDEND_REPORT = "RPT_HKF10_MAIN_DIVBASIC"
_SINA_BASE = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php"
_SINA_HQ_URL = "https://hq.sinajs.cn/list="
_SINA_HK_LIST_URL = (
    "https://stock.finance.sina.com.cn/hkstock/api/jsonp.php/var%20t=/"
    "HK_StockService.getHKStockList?page=1&num=5000"
)
_SINA_HEADERS = {
    "User-Agent": _UA,
    "Accept": "*/*",
    "Referer": "https://finance.sina.com.cn/",
}
_CACHE_DIR = os.environ.get("DIVIDEND_CACHE_DIR") or os.path.join(tempfile.gettempdir(), "stock_dividend_cache")
_UNIVERSE_FILE = os.path.join(_CACHE_DIR, "universe.json")

_UNIVERSE_TTL = 12 * 3600
_QUOTE_TTL = 60
_DIVIDEND_TTL = 6 * 3600
_FX_TTL = 600
_FX_FALLBACK = {"HKDCNY": 0.9, "USDCNY": 7.1}
_FX_PAIRS = {"HKDCNY": "133.HKDCNH", "USDCNY": "133.USDCNH"}

_cache_lock = threading.Lock()
_universe_cache = {"ts": 0.0, "data": None}
_quote_cache: dict[str, tuple[float, dict]] = {}
_dividend_cache: dict[str, tuple[float, list]] = {}
_fx_cache = {"ts": 0.0, "data": None}


class DataSourceError(RuntimeError):
    """行情或分红数据源暂时不可用。"""


class StockNotFound(LookupError):
    """未找到对应的股票。"""


def now_cn() -> datetime:
    return datetime.now(SH_TZ)


def today_cn() -> date:
    return now_cn().date()


def _http_json(hosts: list[str], path_query: str, timeout: float = 10.0, retries: int = 3):
    """请求东方财富接口，失败时轮换备用域名并退避重试。"""
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        host = hosts[attempt % len(hosts)]
        url = f"https://{host}{path_query}"
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            return json.loads(raw.decode("utf-8", errors="replace"))
        except Exception as exc:  # noqa: BLE001 - 网络层统一重试
            last_err = exc
            if attempt < retries:
                time.sleep(0.45 * (attempt + 1))
    raise DataSourceError(f"数据源请求失败: {last_err}") from last_err


def _http_text(url: str, headers: dict, timeout: float = 12.0, retries: int = 2, encoding: str = "utf-8") -> str:
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode(encoding, errors="replace")
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    raise DataSourceError(f"数据源请求失败: {last_err}") from last_err


def strip_ex_prefix(name: str) -> str:
    return re.sub(r"^(?:XD|XR|DR)\s*", "", (name or "").strip())


def normalize_display_name(name: str) -> str:
    """统一全角字符（港股简称常见「－Ｗ」等后缀）。"""
    return unicodedata.normalize("NFKC", strip_ex_prefix(name or "")).strip()


def normalize_security_name(name: str) -> str:
    text = strip_ex_prefix(name)
    text = re.sub(r"[\s\u3000]+", "", text)
    return text.replace("＊", "*").replace("ＳＴ", "ST")


def is_hk_code(code: str) -> bool:
    return len(code) == 5 and code.isdigit()


def normalize_code(raw: str) -> tuple[str, str]:
    """把用户输入或识别结果规范为 (代码, 市场类别)。"""
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().upper().replace(" ", "")
    text = re.sub(r"^(?:SH|SZ|BJ|HK)", "", text)
    text = re.sub(r"\.(?:SH|SZ|BJ|HK)$", "", text)
    if re.fullmatch(r"\d{6}", text):
        return text, "A"
    if re.fullmatch(r"\d{1,5}", text):
        return text.zfill(5), "HK"
    raise StockNotFound("股票代码格式不正确")


def secid_for(code: str) -> tuple[str, str]:
    if is_hk_code(code):
        return f"116.{code}", "HK"
    if code.startswith("6"):
        return f"1.{code}", "SH"
    if code[0] in ("4", "8") or code.startswith("92"):
        return f"0.{code}", "BJ"
    return f"0.{code}", "SZ"


# ---------------------------------------------------------------------------
# 股票列表（用于搜索与截图名称匹配）
# ---------------------------------------------------------------------------


def _fetch_universe_page(page: int, page_size: int = 100) -> tuple[int, list[dict]]:
    params = {
        "pn": str(page),
        "pz": str(page_size),
        "po": "1",
        "np": "1",
        "fltt": "2",
        "invt": "2",
        "fid": "f12",
        "fs": _A_SHARE_FS,
        "fields": "f12,f13,f14",
        "ut": _UT_TOKEN,
    }
    payload = _http_json(_PUSH_HOSTS, f"{_CLIST_PATH}?{urllib.parse.urlencode(params)}")
    data = (payload or {}).get("data") or {}
    total = int(data.get("total") or 0)
    rows = []
    for item in data.get("diff") or []:
        code = str(item.get("f12") or "")
        raw_name = str(item.get("f14") or "").strip()
        name = strip_ex_prefix(raw_name)
        if re.fullmatch(r"\d{6}", code) and name:
            market = "SH" if str(item.get("f13")) == "1" else ("BJ" if secid_for(code)[1] == "BJ" else "SZ")
            # 除权除息日东方财富会在简称前加 XD/XR/DR 并截断，先标记，稍后用分红数据补全
            truncated = bool(re.match(r"^(?:XD|XR|DR)", raw_name))
            rows.append({"code": code, "name": name, "market": market, "_truncated": truncated})
    return total, rows


def _sina_universe_page(page: int) -> list[dict]:
    path = (
        "/Market_Center.getHQNodeData?page={page}&num=100&sort=symbol&asc=1"
        "&node=hs_a&symbol=&_s_r_a=page"
    ).format(page=page)
    raw = _http_text(f"{_SINA_BASE}{path}", _SINA_HEADERS, timeout=12.0)
    items = json.loads(raw) if raw.strip() else []
    rows = []
    for item in items if isinstance(items, list) else []:
        code = str(item.get("code") or "")
        raw_name = str(item.get("name") or "").strip()
        symbol = str(item.get("symbol") or "")
        name = strip_ex_prefix(raw_name)
        if not re.fullmatch(r"\d{6}", code) or not name:
            continue
        if symbol.startswith("sh"):
            market = "SH"
        elif symbol.startswith("bj"):
            market = "BJ"
        else:
            market = "SZ"
        truncated = bool(re.match(r"^(?:XD|XR|DR)", raw_name))
        rows.append({"code": code, "name": name, "market": market, "_truncated": truncated})
    return rows


def _fetch_universe_sina() -> list[dict]:
    count_raw = _http_text(f"{_SINA_BASE}/Market_Center.getHQNodeStockCount?node=hs_a", _SINA_HEADERS)
    count_val = json.loads(count_raw) if count_raw.strip() else 0
    if isinstance(count_val, str):
        count_val = int(count_val) if count_val.strip().isdigit() else 0
    total_count = int(count_val or 0)
    pages = max(1, math.ceil(total_count / 100)) if total_count else 60
    by_code: dict[str, dict] = {}
    failed_pages: list[int] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_sina_universe_page, p): p for p in range(1, pages + 1)}
        for fut, page in futures.items():
            try:
                rows = fut.result()
            except Exception:  # noqa: BLE001
                failed_pages.append(page)
                continue
            for row in rows:
                by_code.setdefault(row["code"], row)
    for page in sorted(failed_pages):
        try:
            rows = _sina_universe_page(page)
        except Exception:  # noqa: BLE001
            continue
        for row in rows:
            by_code.setdefault(row["code"], row)
    result = sorted(by_code.values(), key=lambda r: r["code"])
    if len(result) < 4000:
        raise DataSourceError("股票列表不完整")
    return result


def _fetch_universe_em() -> list[dict]:
    total, first_rows = _fetch_universe_page(1)
    if not first_rows:
        raise DataSourceError("股票列表为空")
    pages = max(1, math.ceil(total / 100))
    by_code: dict[str, dict] = {row["code"]: row for row in first_rows}
    failed_pages: list[int] = []
    if pages > 1:
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = {pool.submit(_fetch_universe_page, p): p for p in range(2, pages + 1)}
            for fut, page in futures.items():
                try:
                    _, rows = fut.result()
                except Exception:  # noqa: BLE001 - 记录失败分页，稍后串行补抓
                    failed_pages.append(page)
                    continue
                for row in rows:
                    by_code.setdefault(row["code"], row)
    for page in sorted(failed_pages):
        try:
            _, rows = _fetch_universe_page(page)
        except Exception:  # noqa: BLE001
            continue
        for row in rows:
            by_code.setdefault(row["code"], row)
    result = sorted(by_code.values(), key=lambda r: r["code"])
    if not result or (len(result) < total * 0.9 and total > 0):
        raise DataSourceError("股票列表不完整")
    return result


def _fetch_a_universe() -> list[dict]:
    last_err: Exception | None = None
    for fetcher in (_fetch_universe_sina, _fetch_universe_em):
        try:
            result = fetcher()
        except Exception as exc:  # noqa: BLE001 - 多数据源互为备份
            last_err = exc
            continue
        _repair_truncated_names(result)
        for row in result:
            row.pop("_truncated", None)
        return result
    raise DataSourceError(f"A股列表获取失败: {last_err}")


def _hk_batch_names(codes: list[str]) -> dict[str, str]:
    if not codes:
        return {}
    url = _SINA_HQ_URL + ",".join(f"hk{c}" for c in codes)
    last_err: Exception | None = None
    text = ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=_SINA_HEADERS)
            with urllib.request.urlopen(req, timeout=12) as resp:
                text = resp.read().decode("gb18030", errors="replace")
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt == 2:
                raise DataSourceError(f"港股行情请求失败: {last_err}") from last_err
            time.sleep(0.4 * (attempt + 1))
    names: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r'var hq_str_hk(\d{5})="(.*)";', line.strip())
        if not match:
            continue
        parts = match.group(2).split(",")
        if len(parts) < 2:
            continue
        name = normalize_display_name(parts[1])
        if name and name != "FAILED":
            names[match.group(1)] = name
    return names


def _fetch_hk_universe() -> list[dict]:
    raw = _http_text(_SINA_HK_LIST_URL, _SINA_HEADERS, timeout=15.0)
    codes = [c for c in re.findall(r'"(\d{5})"', raw) if c < "10000" and not c.startswith("04")]
    if len(codes) < 1500:
        raise DataSourceError("港股代码列表不完整")
    chunks = [codes[i:i + 100] for i in range(0, len(codes), 100)]
    names: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(_hk_batch_names, chunk) for chunk in chunks]
        for fut in futures:
            try:
                names.update(fut.result())
            except Exception:  # noqa: BLE001 - 单批失败不影响其余股票
                continue
    if len(names) < 1000:
        raise DataSourceError("港股名称列表不完整")
    return [{"code": c, "name": names[c], "market": "HK"} for c in sorted(names)]


def fetch_universe() -> list[dict]:
    results: dict[str, list[dict]] = {}
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {"a": pool.submit(_fetch_a_universe), "hk": pool.submit(_fetch_hk_universe)}
        for key, fut in futures.items():
            try:
                results[key] = fut.result()
            except Exception as exc:  # noqa: BLE001 - A股与港股互为独立数据源
                errors.append(f"{key}: {exc}")
    if not results:
        raise DataSourceError("股票列表获取失败: " + "; ".join(errors))
    return results.get("a", []) + results.get("hk", [])


def _repair_truncated_names(rows: list[dict]) -> None:
    """补全处于除权除息日、被行情列表截断的股票简称。"""
    flagged = [row for row in rows if row.get("_truncated")]
    if not flagged:
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fetch_dividend_records, row["code"]): row for row in flagged}
        for fut, row in futures.items():
            try:
                records = fut.result()
            except Exception:  # noqa: BLE001 - 补全失败时保留原简称
                continue
            for rec in records:
                full_name = normalize_security_name(str(rec.get("SECURITY_NAME_ABBR") or ""))
                if full_name:
                    row["name"] = full_name
                    break


def _load_universe_disk() -> tuple[float, list[dict] | None, list[dict] | None]:
    try:
        with open(_UNIVERSE_FILE, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        legacy = payload.get("data")
        a_rows = payload.get("a") if isinstance(payload.get("a"), list) else (legacy if isinstance(legacy, list) else None)
        hk_rows = payload.get("hk") if isinstance(payload.get("hk"), list) else None
        if a_rows or hk_rows:
            return float(payload.get("ts") or 0), a_rows, hk_rows
    except (OSError, ValueError, TypeError):
        pass
    return 0.0, None, None


def _save_universe_disk(data: list[dict]) -> None:
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        tmp = f"{_UNIVERSE_FILE}.tmp"
        a_rows = [row for row in data if row.get("market") != "HK"]
        hk_rows = [row for row in data if row.get("market") == "HK"]
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"ts": time.time(), "a": a_rows, "hk": hk_rows}, fh, ensure_ascii=False)
        os.replace(tmp, _UNIVERSE_FILE)
    except OSError:
        pass


def get_universe(force: bool = False) -> list[dict]:
    now = time.time()
    with _cache_lock:
        if not force and _universe_cache["data"] is not None and now - _universe_cache["ts"] < _UNIVERSE_TTL:
            return _universe_cache["data"]
    disk_ts, disk_a, disk_hk = _load_universe_disk()
    disk_combined = ((disk_a or []) + (disk_hk or [])) or None
    disk_complete = bool(disk_a) and bool(disk_hk)
    if not force and disk_complete and now - disk_ts < _UNIVERSE_TTL:
        with _cache_lock:
            _universe_cache["data"] = disk_combined
            _universe_cache["ts"] = disk_ts
        return disk_combined
    try:
        data = fetch_universe()
        has_a = any(row.get("market") != "HK" for row in data)
        has_hk = any(row.get("market") == "HK" for row in data)
        if not has_a and disk_a:
            data = list(disk_a) + list(data)
        if not has_hk and disk_hk:
            data = list(data) + list(disk_hk)
    except Exception:
        stale = _universe_cache.get("data") or disk_combined
        if stale:
            with _cache_lock:
                _universe_cache["data"] = stale
                _universe_cache["ts"] = now
            return stale
        raise
    with _cache_lock:
        _universe_cache["data"] = data
        _universe_cache["ts"] = time.time()
    _save_universe_disk(data)
    return data


def universe_loaded() -> bool:
    return _universe_cache["data"] is not None


def lookup_universe_name(code: str) -> str | None:
    data = _universe_cache.get("data") or []
    for row in data:
        if row["code"] == code:
            return row["name"]
    return None


# ---------------------------------------------------------------------------
# 行情
# ---------------------------------------------------------------------------


def _parse_number(value) -> float | None:
    if value is None or value == "-" or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num


def _sina_symbol(code: str) -> str:
    _secid, market = secid_for(code)
    prefix = {"SH": "sh", "SZ": "sz", "BJ": "bj", "HK": "hk"}.get(market, "sz")
    return prefix + code


def fetch_quote_sina(code: str) -> dict | None:
    """新浪行情（主数据源，稳定且支持 A 股 / 港股）。"""
    _secid, market = secid_for(code)
    symbol = _sina_symbol(code)
    text = _http_text(f"{_SINA_HQ_URL}{symbol}", _SINA_HEADERS, timeout=8.0, retries=1, encoding="gb18030")
    match = re.search(r'="(.*)"', text)
    if not match:
        return None
    body = match.group(1).strip()
    if not body:
        return None
    parts = body.split(",")
    if market == "HK":
        if len(parts) < 9:
            return None
        raw_price = _parse_number(parts[6])
        prev_close = _parse_number(parts[3])
        raw_change = _parse_number(parts[8])
        price = round(raw_price, 3) if raw_price is not None and raw_price > 0 else None
        change_pct = round(raw_change, 4) if raw_change is not None else None
        if change_pct is None and price is not None and prev_close:
            change_pct = round((price / prev_close - 1) * 100, 4)
        name = normalize_display_name(parts[1] if len(parts) > 1 else "")
        quote_time = None
        if len(parts) >= 19 and parts[17] and parts[18]:
            quote_time = f"{parts[17].replace('/', '-')} {parts[18][:5]}"
        currency = "HKD"
    else:
        if len(parts) < 4:
            return None
        raw_price = _parse_number(parts[3])
        prev_close = _parse_number(parts[2])
        price = round(raw_price, 2) if raw_price is not None and raw_price > 0 else None
        change_pct = round((price / prev_close - 1) * 100, 4) if price is not None and prev_close else None
        name = normalize_display_name(parts[0])
        quote_time = None
        if len(parts) >= 32 and parts[30]:
            quote_time = f"{parts[30]} {parts[31][:5]}"
        currency = "CNY"
    return {
        "code": code,
        "name": name,
        "market": market,
        "currency": currency,
        "price": price,
        "changePct": change_pct,
        "quoteTime": quote_time,
    }


def fetch_quote(code: str) -> dict | None:
    """优先使用新浪行情，失败时回退东方财富。"""
    try:
        quote = fetch_quote_sina(code)
        if quote is not None:
            return quote
    except Exception:  # noqa: BLE001 - 走备用行情源
        pass
    return fetch_quote_em(code)


def fetch_quote_em(code: str) -> dict | None:
    secid, market = secid_for(code)
    params = {"secid": secid, "fields": "f43,f57,f58,f59,f60,f86,f170", "ut": _UT_TOKEN}
    payload = _http_json(_PUSH_HOSTS, f"{_QUOTE_PATH}?{urllib.parse.urlencode(params)}", timeout=6.0, retries=2)
    data = (payload or {}).get("data")
    if not data:
        return None
    decimals = int(data.get("f59") or 2)
    raw_price = _parse_number(data.get("f43"))
    price = round(raw_price / (10 ** decimals), decimals) if raw_price is not None else None
    raw_change = _parse_number(data.get("f170"))
    change_pct = round(raw_change / 100.0, 4) if raw_change is not None else None
    quote_time = None
    ts = _parse_number(data.get("f86"))
    if ts:
        try:
            quote_time = datetime.fromtimestamp(ts, SH_TZ).strftime("%Y-%m-%d %H:%M")
        except (OverflowError, OSError, ValueError):
            quote_time = None
    return {
        "code": str(data.get("f57") or code),
        "name": normalize_display_name(str(data.get("f58") or "")),
        "market": market,
        "currency": "HKD" if market == "HK" else "CNY",
        "price": price,
        "changePct": change_pct,
        "quoteTime": quote_time,
    }


def get_quote_cached(code: str, refresh: bool = False) -> tuple[dict | None, str | None]:
    now = time.time()
    with _cache_lock:
        cached = _quote_cache.get(code)
        if not refresh and cached and now - cached[0] < _QUOTE_TTL:
            return cached[1], None
    try:
        quote = fetch_quote(code)
    except Exception as exc:  # noqa: BLE001
        if cached:
            return cached[1], str(exc)
        return None, str(exc)
    with _cache_lock:
        _quote_cache[code] = (time.time(), quote)
    return quote, None


def fetch_quotes(codes: list[str], refresh: bool = False) -> dict[str, dict | None]:
    unique = list(dict.fromkeys(codes))
    if not unique:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(unique))) as pool:
        futures = {pool.submit(get_quote_cached, c, refresh): c for c in unique}
        return {code: fut.result()[0] for fut, code in futures.items()}


def _fetch_fx_pair(secid: str) -> tuple[float | None, str | None]:
    params = {"secid": secid, "fields": "f43,f57,f58,f59,f60,f86", "ut": _UT_TOKEN}
    payload = _http_json(_PUSH_HOSTS, f"{_QUOTE_PATH}?{urllib.parse.urlencode(params)}", timeout=8.0)
    data = (payload or {}).get("data") or {}
    decimals = int(data.get("f59") or 4)
    raw_price = _parse_number(data.get("f43"))
    if raw_price is None:
        return None, None
    quote_time = None
    ts = _parse_number(data.get("f86"))
    if ts:
        try:
            quote_time = datetime.fromtimestamp(ts, SH_TZ).strftime("%Y-%m-%d %H:%M")
        except (OverflowError, OSError, ValueError):
            quote_time = None
    return round(raw_price / (10 ** decimals), 6), quote_time


def _fetch_fx_sina() -> tuple[dict[str, float], str | None]:
    text = _http_text(
        f"{_SINA_HQ_URL}fx_shkdcnh,fx_susdcnh",
        _SINA_HEADERS,
        timeout=8.0,
        retries=1,
        encoding="gb18030",
    )
    mapping = {"fx_shkdcnh": "HKDCNY", "fx_susdcnh": "USDCNY"}
    rates: dict[str, float] = {}
    updated: str | None = None
    for symbol, key in mapping.items():
        match = re.search(rf'var hq_str_{symbol}="(.*)"', text)
        if not match:
            continue
        parts = match.group(1).split(",")
        if len(parts) < 2:
            continue
        value = _parse_number(parts[1])
        if value is not None and value > 0:
            rates[key] = round(value, 6)
        if len(parts) >= 18 and parts[0] and parts[17]:
            updated = updated or f"{parts[17]} {parts[0][:5]}"
    return rates, updated


def _fetch_fx_em_rates() -> tuple[dict[str, float], str | None]:
    rates: dict[str, float] = {}
    updated: str | None = None
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {key: pool.submit(_fetch_fx_pair, secid) for key, secid in _FX_PAIRS.items()}
        for key, fut in futures.items():
            try:
                value, ts = fut.result()
            except Exception:  # noqa: BLE001
                continue
            if value is not None and value > 0:
                rates[key] = round(value, 6)
                updated = updated or ts
    return rates, updated


def get_fx_rates(refresh: bool = False) -> dict:
    """获取港元、美元兑人民币参考汇率（新浪外汇为主，东方财富为备）。"""
    now = time.time()
    with _cache_lock:
        cached = _fx_cache.get("data")
        if not refresh and cached and now - _fx_cache["ts"] < _FX_TTL and not cached.get("fallback"):
            return cached
    rates: dict[str, float] = {}
    updated: str | None = None
    for fetcher in (_fetch_fx_sina, _fetch_fx_em_rates):
        try:
            got, ts = fetcher()
        except Exception:  # noqa: BLE001
            continue
        for key, value in got.items():
            rates.setdefault(key, value)
        updated = updated or ts
        if "HKDCNY" in rates and "USDCNY" in rates:
            break
    if "HKDCNY" in rates and not (0.5 < rates["HKDCNY"] < 1.3):
        rates.pop("HKDCNY")
    if "USDCNY" in rates and not (5.0 < rates["USDCNY"] < 9.5):
        rates.pop("USDCNY")
    if "HKDCNY" in rates and "USDCNY" in rates:
        data = {
            "HKDCNY": rates["HKDCNY"],
            "USDCNY": rates["USDCNY"],
            "updatedAt": updated,
            "fallback": False,
        }
        with _cache_lock:
            _fx_cache["ts"] = time.time()
            _fx_cache["data"] = data
        return data
    if cached and not cached.get("fallback"):
        return cached
    return {
        "HKDCNY": rates.get("HKDCNY", _FX_FALLBACK["HKDCNY"]),
        "USDCNY": rates.get("USDCNY", _FX_FALLBACK["USDCNY"]),
        "updatedAt": updated,
        "fallback": True,
    }


# ---------------------------------------------------------------------------
# 现金分红
# ---------------------------------------------------------------------------


def _to_date(value) -> date | None:
    if not value:
        return None
    text = str(value).strip()[:10].replace("/", "-")
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def fetch_dividend_records(code: str) -> list[dict]:
    """按代码自动分派 A 股或港股的分红记录接口。"""
    if is_hk_code(code):
        return fetch_hk_dividend_records(code)
    return fetch_a_dividend_records(code)


def fetch_a_dividend_records(code: str) -> list[dict]:
    params = {
        "reportName": _DIVIDEND_REPORT,
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{code}")',
        "pageNumber": "1",
        "pageSize": "100",
        "sortColumns": "REPORT_DATE",
        "sortTypes": "-1",
    }
    payload = _http_json(_DATACENTER_HOSTS, f"{_DIVIDEND_PATH}?{urllib.parse.urlencode(params)}", timeout=10.0)
    if not payload or payload.get("success") is False:
        raise DataSourceError("分红数据源返回异常")
    result = payload.get("result")
    if not result:
        return []
    records = list(result.get("data") or [])
    pages = int(result.get("pages") or 1)
    for page in range(2, min(pages, 5) + 1):
        params["pageNumber"] = str(page)
        more = _http_json(_DATACENTER_HOSTS, f"{_DIVIDEND_PATH}?{urllib.parse.urlencode(params)}", timeout=10.0)
        records.extend(((more or {}).get("result") or {}).get("data") or [])
    return records


def fetch_hk_dividend_records(code: str) -> list[dict]:
    params = {
        "reportName": _HK_DIVIDEND_REPORT,
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{code}")(IS_BFP="0")',
        "pageNumber": "1",
        "pageSize": "100",
        "sortColumns": "NOTICE_DATE,EX_DIVIDEND_DATE",
        "sortTypes": "-1,-1",
    }
    payload = _http_json(_DATACENTER_HOSTS, f"{_HK_DIVIDEND_PATH}?{urllib.parse.urlencode(params)}", timeout=10.0)
    result = (payload or {}).get("result")
    if not result:
        message = str((payload or {}).get("message") or "")
        if not payload or payload.get("success") is not False or any(token in message for token in ("为空", "无数据")):
            return []
        raise DataSourceError("港股分红数据源返回异常")
    records = list(result.get("data") or [])
    pages = int(result.get("pages") or 1)
    for page in range(2, min(pages, 5) + 1):
        params["pageNumber"] = str(page)
        more = _http_json(_DATACENTER_HOSTS, f"{_HK_DIVIDEND_PATH}?{urllib.parse.urlencode(params)}", timeout=10.0)
        records.extend(((more or {}).get("result") or {}).get("data") or [])
    return records


def parse_hk_plan_dps(plan: str, fx: dict | None = None) -> tuple[float | None, str | None]:
    """从港股分红方案中解析每股现金股息（统一折算为港元）。

    仅提取现金派息；以股代息、实物分派（如分派子公司股份）不计入现金股息。
    """
    text = unicodedata.normalize("NFKC", plan or "").strip()
    if not text:
        return None, None
    fx = fx or _FX_FALLBACK
    currency_map = {
        "港币": "HKD", "港元": "HKD", "HKD": "HKD",
        "人民币": "CNY", "RMB": "CNY", "CNY": "CNY",
        "美元": "USD", "USD": "USD",
    }

    # 主方案与「相当于/折合」说明分开，避免把实物分派折算值当成现金派息
    parts = re.split(r"(?:相当于|折合|约合|即)\s*", text, maxsplit=1)
    primary = parts[0]
    equivalent = parts[1] if len(parts) > 1 else ""

    per_share = re.compile(
        r"每股(?:派发?|派息|分派|现金股息|现金红利|股息|红利)?\s*"
        r"(?:(港币|港元|人民币|美元|HKD|RMB|CNY|USD)\s*)?"
        r"(\d+(?:\.\d+)?)\s*"
        r"(?:(港元|港币|人民币|美元|元))?"
    )
    matches: list[tuple[float, str | None, bool]] = []
    for m in per_share.finditer(primary):
        currency = currency_map.get(m.group(1) or "") or currency_map.get(m.group(3) or "")
        explicit = bool(m.group(1) or (m.group(3) and m.group(3) != "元"))
        after = primary[m.end():]
        if not currency and after.startswith(("股", "份")):
            continue
        amount = float(m.group(2))
        if amount <= 0:
            continue
        matches.append((amount, currency, explicit))

    factor = 1.0
    if matches:
        hkd_explicit = [amt for amt, cur, explicit in matches if explicit and cur == "HKD"]
        if hkd_explicit:
            amount = sum(hkd_explicit)
            primary_currency = "HKD"
        else:
            base_currency = matches[0][1]
            amount = sum(amt for amt, cur, _ in matches if cur in (base_currency, None))
            primary_currency = base_currency
    else:
        # 兼容「每 10 股派 …」的表述（排除「每 10 股分派 1 股」这类实物分派）
        m = re.search(
            r"每\s*(\d+)\s*股(?:派发?|派息|分派|现金股息|红利)?\s*"
            r"(?:(港币|港元|人民币|美元|HKD|RMB|CNY|USD)\s*)?"
            r"(\d+(?:\.\d+)?)\s*"
            r"(?:(港元|港币|人民币|美元|元))?",
            primary,
        )
        if not m:
            return None, None
        after = primary[m.end():]
        if not m.group(4) and after.startswith(("股", "份")):
            return None, None
        shares = float(m.group(1) or 10)
        amount = float(m.group(3)) / shares if shares > 0 else 0.0
        primary_currency = currency_map.get(m.group(2) or "") or currency_map.get(m.group(4) or "")
        if amount <= 0:
            return None, None

    if primary_currency == "HKD":
        return round(amount, 6), "HKD"

    hkd_equiv = re.search(r"(?:港币|港元|HKD)\s*(\d+(?:\.\d+)?)", equivalent)
    if hkd_equiv:
        value = float(hkd_equiv.group(1)) * factor
        return (round(value, 6), "HKD") if value > 0 else (None, None)

    if primary_currency == "CNY":
        value = amount / float(fx.get("HKDCNY") or _FX_FALLBACK["HKDCNY"])
    elif primary_currency == "USD":
        usd_cny = float(fx.get("USDCNY") or _FX_FALLBACK["USDCNY"])
        hkd_cny = float(fx.get("HKDCNY") or _FX_FALLBACK["HKDCNY"])
        value = amount * usd_cny / hkd_cny
    else:
        # 方案未写明币种时，港股现金派息默认按港元计
        value = amount
    value = value * factor
    return (round(value, 6), "HKD") if value > 0 else (None, None)


def build_hk_dividend_view(code: str, records: list[dict], today: date | None = None, fx: dict | None = None) -> dict:
    today = today or today_cn()
    fx = fx or get_fx_rates()
    implemented: list[dict] = []
    upcoming: list[dict] = []
    seen_impl: set[tuple] = set()
    seen_up: set[tuple] = set()

    for rec in records:
        plan = str(rec.get("PLAN_EXPLAIN") or "").strip()
        dps, _ = parse_hk_plan_dps(plan, fx)
        if dps is None:
            continue
        ex_date = _to_date(rec.get("EX_DIVIDEND_DATE"))
        notice_date = _to_date(rec.get("NOTICE_DATE"))
        pay_date = _to_date(rec.get("DIVIDEND_DATE"))
        year = str(rec.get("YEAR") or "").strip()
        report_type = str(rec.get("REPORT_TYPE") or "").strip()
        period_label = " ".join(p for p in (f"{year}年" if year else "", report_type) if p) or "现金分红"
        base = {
            "dps": dps,
            "plan": plan,
            "periodLabel": period_label,
            "exDate": ex_date.isoformat() if ex_date else None,
            "payDate": pay_date.isoformat() if pay_date else None,
        }
        if ex_date is not None and ex_date <= today:
            key = (ex_date.isoformat(), dps)
            if key in seen_impl:
                continue
            seen_impl.add(key)
            if ex_date.year < today.year - 10:
                continue
            implemented.append({**base, "reportDate": None, "progress": "已除净"})
        elif ex_date is not None and ex_date > today:
            key = (ex_date.isoformat(), dps)
            if key in seen_up:
                continue
            seen_up.add(key)
            upcoming.append({**base, "reportDate": None, "progress": "待除净"})
        elif notice_date and notice_date >= today - timedelta(days=420):
            key = (period_label, dps)
            if key in seen_up:
                continue
            seen_up.add(key)
            upcoming.append({**base, "reportDate": None, "progress": "已公告待除净"})

    implemented.sort(key=lambda e: e["exDate"], reverse=True)
    upcoming.sort(key=lambda e: (e["exDate"] or "9999-12-31", e.get("periodLabel") or ""))

    cutoff = today - timedelta(days=365)
    ttm_events = [e for e in implemented if date.fromisoformat(e["exDate"]) > cutoff]
    ttm_dps = round(sum(e["dps"] for e in ttm_events), 6)
    annual_map: dict[int, dict] = {}
    for event in implemented:
        year = int(event["exDate"][:4])
        bucket = annual_map.setdefault(year, {"year": year, "dps": 0.0, "events": 0})
        bucket["dps"] = round(bucket["dps"] + event["dps"], 6)
        bucket["events"] += 1
    annual = [annual_map[y] for y in sorted(annual_map)]
    return {
        "nameHint": "",
        "ttmDps": ttm_dps,
        "ttmEvents": ttm_events,
        "history": implemented,
        "annual": annual,
        "upcoming": upcoming[:4],
        "lastExDate": implemented[0]["exDate"] if implemented else None,
        "dividendCount": len(implemented),
    }


def get_dividend_records_cached(code: str, refresh: bool = False) -> tuple[list | None, str | None]:
    now = time.time()
    with _cache_lock:
        cached = _dividend_cache.get(code)
        if not refresh and cached and now - cached[0] < _DIVIDEND_TTL:
            return cached[1], None
    try:
        records = fetch_dividend_records(code)
    except Exception as exc:  # noqa: BLE001
        if cached:
            return cached[1], str(exc)
        return None, str(exc)
    with _cache_lock:
        _dividend_cache[code] = (time.time(), records)
    return records, None


def _a_period_label(report_date: date | None) -> str:
    if not report_date:
        return "现金分红"
    month = report_date.month
    if month == 12:
        return f"{report_date.year}年报"
    if month == 6:
        return f"{report_date.year}中报"
    if month == 3:
        return f"{report_date.year}一季报"
    if month == 9:
        return f"{report_date.year}三季报"
    return report_date.strftime("%Y-%m")


def build_dividend_view(code: str, records: list[dict], today: date | None = None) -> dict:
    today = today or today_cn()
    implemented: list[dict] = []
    upcoming: list[dict] = []
    seen_impl: set[tuple] = set()
    seen_up: set[tuple] = set()
    source_name = ""

    for rec in records:
        if not source_name and rec.get("SECURITY_NAME_ABBR"):
            source_name = normalize_security_name(str(rec.get("SECURITY_NAME_ABBR")))
        cash = _parse_number(rec.get("PRETAX_BONUS_RMB"))
        if cash is None or cash <= 0:
            continue
        dps = round(cash / 10.0, 6)
        report_date = _to_date(rec.get("REPORT_DATE"))
        ex_date = _to_date(rec.get("EX_DIVIDEND_DATE"))
        progress = str(rec.get("ASSIGN_PROGRESS") or "").strip()
        plan = str(rec.get("IMPL_PLAN_PROFILE") or "").strip()

        if ex_date is not None and ex_date <= today:
            key = (ex_date.isoformat(), dps)
            if key in seen_impl:
                continue
            seen_impl.add(key)
            if ex_date.year < today.year - 10:
                continue
            implemented.append(
                {
                    "exDate": ex_date.isoformat(),
                    "reportDate": report_date.isoformat() if report_date else None,
                    "periodLabel": _a_period_label(report_date),
                    "dps": dps,
                    "plan": plan,
                    "progress": progress or "实施分配",
                }
            )
        elif ex_date is not None and ex_date > today:
            key = (ex_date.isoformat(), dps)
            if key in seen_up:
                continue
            seen_up.add(key)
            upcoming.append(
                {
                    "exDate": ex_date.isoformat(),
                    "reportDate": report_date.isoformat() if report_date else None,
                    "periodLabel": _a_period_label(report_date),
                    "dps": dps,
                    "plan": plan,
                    "progress": progress or "待除息",
                }
            )
        elif report_date and report_date >= today - timedelta(days=550):
            if any(word in progress for word in ("停止", "取消", "不分配", "预披露", "未通过")):
                continue
            if not progress and not plan:
                continue
            key = (report_date.isoformat(), dps)
            if key in seen_up:
                continue
            seen_up.add(key)
            upcoming.append(
                {
                    "exDate": None,
                    "reportDate": report_date.isoformat(),
                    "periodLabel": _a_period_label(report_date),
                    "dps": dps,
                    "plan": plan,
                    "progress": progress or "待实施",
                }
            )

    implemented.sort(key=lambda e: e["exDate"], reverse=True)
    upcoming.sort(key=lambda e: (e["exDate"] or "9999-12-31", e["reportDate"] or ""), reverse=False)

    cutoff = today - timedelta(days=365)
    ttm_events = [e for e in implemented if date.fromisoformat(e["exDate"]) > cutoff]
    ttm_dps = round(sum(e["dps"] for e in ttm_events), 6)

    annual_map: dict[int, dict] = {}
    for event in implemented:
        year = int(event["exDate"][:4])
        bucket = annual_map.setdefault(year, {"year": year, "dps": 0.0, "events": 0})
        bucket["dps"] = round(bucket["dps"] + event["dps"], 6)
        bucket["events"] += 1
    annual = [annual_map[y] for y in sorted(annual_map)]

    return {
        "nameHint": source_name,
        "ttmDps": ttm_dps,
        "ttmEvents": ttm_events,
        "history": implemented,
        "annual": annual,
        "upcoming": upcoming[:4],
        "lastExDate": implemented[0]["exDate"] if implemented else None,
        "dividendCount": len(implemented),
    }


def get_stock(code: str, refresh: bool = False, universe: list[dict] | None = None) -> dict:
    code, _kind = normalize_code(code)
    hk = is_hk_code(code)

    uni_map: dict[str, str] = {}
    if universe is None:
        try:
            universe = get_universe()
        except Exception:  # noqa: BLE001 - 股票列表不可用时仍可查询个股
            universe = []
    for row in universe:
        uni_map[row["code"]] = row["name"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        quote_future = pool.submit(get_quote_cached, code, refresh)
        div_future = pool.submit(get_dividend_records_cached, code, refresh)
        quote, quote_error = quote_future.result()
        records, div_error = div_future.result()

    label = "港股" if hk else "A 股"
    if records is None:
        if quote is None and code not in uni_map:
            raise StockNotFound(f"未找到该{label}，请检查股票代码")
        raise DataSourceError(div_error or quote_error or "分红数据暂时不可用")
    if quote is None and not records and code not in uni_map:
        raise StockNotFound(f"未找到该{label}，请检查股票代码")

    fx = get_fx_rates(refresh) if hk else None
    view = build_hk_dividend_view(code, records, fx=fx) if hk else build_dividend_view(code, records)
    price = (quote or {}).get("price")
    ttm_dps = view["ttmDps"]
    ttm_yield = round(ttm_dps / price, 6) if price and price > 0 else None
    market = (quote or {}).get("market") or secid_for(code)[1]
    if hk:
        name = uni_map.get(code) or (quote or {}).get("name") or code
    else:
        name = view["nameHint"] or uni_map.get(code) or (quote or {}).get("name") or code
    currency = "HKD" if hk else "CNY"

    errors = []
    if quote_error:
        errors.append("行情数据获取失败")
    if div_error:
        errors.append("分红数据获取失败")
    if hk and fx and fx.get("fallback"):
        errors.append("汇率暂不可用，按参考汇率折算")

    return {
        "code": code,
        "name": name,
        "market": market,
        "currency": currency,
        "price": price,
        "changePct": (quote or {}).get("changePct"),
        "quoteTime": (quote or {}).get("quoteTime"),
        "asOf": today_cn().isoformat(),
        "fxToCny": fx["HKDCNY"] if hk and fx else 1.0,
        "fxUpdatedAt": fx.get("updatedAt") if hk and fx else None,
        "fxFallback": bool(fx.get("fallback")) if hk and fx else False,
        "ttmDps": ttm_dps,
        "ttmYield": ttm_yield,
        "ttmEvents": view["ttmEvents"],
        "history": view["history"],
        "annual": view["annual"],
        "upcoming": view["upcoming"],
        "lastExDate": view["lastExDate"],
        "dividendCount": view["dividendCount"],
        "hasDividend": ttm_dps > 0,
        "errors": errors,
    }


def get_meta(refresh: bool = False) -> dict:
    now = now_cn()
    fx = get_fx_rates(refresh)
    return {
        "asOf": now.date().isoformat(),
        "updatedAt": now.strftime("%Y-%m-%d %H:%M"),
        "source": "东方财富 / 新浪公开数据",
        "markets": ["A", "HK"],
        "fx": {
            "HKDCNY": fx["HKDCNY"],
            "USDCNY": fx["USDCNY"],
            "updatedAt": fx.get("updatedAt"),
            "fallback": bool(fx.get("fallback")),
        },
    }
