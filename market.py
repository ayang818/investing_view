# -*- coding: utf-8 -*-
"""A 股与港股行情、股票列表、现金分红及汇率数据服务。"""

from __future__ import annotations

import bisect
import json
import math
import os
import re
import ssl
import sys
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
_YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_YAHOO_HEADERS = {
    "User-Agent": _UA,
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://finance.yahoo.com/",
}
_FUND_FHSP_URL = "https://fundf10.eastmoney.com/fhsp_{code}.html"
_FUND_JBGK_URL = "https://fundf10.eastmoney.com/jbgk_{code}.html"
_FUND_FHSP_HEADERS = {
    "User-Agent": _UA,
    "Accept": "text/html,application/xhtml+xml,*/*",
    "Referer": "https://fundf10.eastmoney.com/",
}
_KLINE_PATH = "/api/qt/stock/kline/get"
_KLINE_HOSTS = ["push2his.eastmoney.com"]
_CACHE_DIR = os.environ.get("DIVIDEND_CACHE_DIR") or os.path.join(tempfile.gettempdir(), "stock_dividend_cache")
_UNIVERSE_FILE = os.path.join(_CACHE_DIR, "universe.json")

_UNIVERSE_TTL = 12 * 3600
_QUOTE_TTL = 60
_DIVIDEND_TTL = 6 * 3600
_FEE_TTL = 7 * 24 * 3600
_HISTORY_TTL = 6 * 3600
_VALUATION_TTL = 12 * 3600
_FX_TTL = 600
_FX_FALLBACK = {"HKDCNY": 0.9, "USDCNY": 7.1}
_FX_PAIRS = {"HKDCNY": "133.HKDCNH", "USDCNY": "133.USDCNH"}

_cache_lock = threading.Lock()
_ssl_context_lock = threading.Lock()
_ssl_context_obj: ssl.SSLContext | None = None
_universe_fetch_lock = threading.Lock()
_fx_fetch_lock = threading.Lock()
_universe_cache = {"ts": 0.0, "data": None}
_quote_cache: dict[str, tuple[float, dict]] = {}
_dividend_cache: dict[str, tuple[float, list]] = {}
_kline_cache: dict[str, tuple[float, list]] = {}
_valuation_cache: dict[str, tuple[float, dict]] = {}
_yahoo_cache: dict[str, tuple[float, dict]] = {}
_fund_fee_cache: dict[str, tuple[float, dict]] = {}
_fund_fee_disk_loaded = False
_fx_cache = {"ts": 0.0, "data": None}
_etf_codes: set[str] = set()
_fund_name_cache: dict[str, str] = {}
_FUND_FEE_FILE = os.path.join(_CACHE_DIR, "fund_fees.json")


class DataSourceError(RuntimeError):
    """行情或分红数据源暂时不可用。"""


class StockNotFound(LookupError):
    """未找到对应的股票。"""


def now_cn() -> datetime:
    return datetime.now(SH_TZ)


def today_cn() -> date:
    return now_cn().date()


def _build_ssl_context() -> ssl.SSLContext:
    """构造带可信 CA 的 SSL 上下文（macOS 上 Python 默认可能没有可用根证书）。"""
    ctx = ssl.create_default_context()
    candidates: list[str] = []
    try:
        import certifi  # noqa: PLC0415 - 可选依赖，缺失时回退到系统证书

        candidates.append(certifi.where())
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        bundle_dir = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(bundle_dir, "certifi", "cacert.pem"))
    candidates += [
        "/etc/ssl/cert.pem",
        "/etc/ssl/certs/ca-certificates.crt",
        "/usr/local/etc/openssl/cert.pem",
        "/opt/homebrew/etc/openssl@3/cert.pem",
    ]
    for path in candidates:
        try:
            if path and os.path.isfile(path):
                ctx.load_verify_locations(cafile=path)
        except Exception:  # noqa: BLE001 - 单个证书文件无效时继续尝试其余来源
            continue
    return ctx


def _ssl_context() -> ssl.SSLContext:
    global _ssl_context_obj
    if _ssl_context_obj is None:
        with _ssl_context_lock:
            if _ssl_context_obj is None:
                _ssl_context_obj = _build_ssl_context()
    return _ssl_context_obj


def _http_json(hosts: list[str], path_query: str, timeout: float = 10.0, retries: int = 3):
    """请求东方财富接口，失败时轮换备用域名并退避重试。"""
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        host = hosts[attempt % len(hosts)]
        url = f"https://{host}{path_query}"
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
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
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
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


def is_a_etf(code: str) -> bool:
    """判断是否为 A 股上市基金（ETF / LOF）。"""
    if is_hk_code(code):
        return False
    if code in _etf_codes:
        return True
    return bool(re.fullmatch(r"(?:51|52|56|58)\d{4}", code) or code.startswith(("159", "16", "50")))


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
    if code.startswith(("5", "6")):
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


def _sina_fund_page(page: int, node: str, fund_type: str) -> list[dict]:
    path = (
        "/Market_Center.getHQNodeData?page={page}&num=100&sort=symbol&asc=1"
        "&node={node}&symbol=&_s_r_a=page"
    ).format(page=page, node=node)
    raw = _http_text(f"{_SINA_BASE}{path}", _SINA_HEADERS, timeout=12.0)
    items = json.loads(raw) if raw.strip() else []
    rows = []
    for item in items if isinstance(items, list) else []:
        code = str(item.get("code") or "")
        name = str(item.get("name") or "").strip()
        symbol = str(item.get("symbol") or "")
        if not re.fullmatch(r"\d{6}", code) or not name:
            continue
        if symbol.startswith("sh"):
            market = "SH"
        elif symbol.startswith("bj"):
            market = "BJ"
        else:
            market = "SZ"
        rows.append({
            "code": code,
            "name": normalize_display_name(name),
            "market": market,
            "isFund": True,
            "type": fund_type,
        })
    return rows


def _fetch_sina_fund_list(node: str, fund_type: str, min_count: int) -> list[dict]:
    count_raw = _http_text(f"{_SINA_BASE}/Market_Center.getHQNodeStockCount?node={node}", _SINA_HEADERS)
    count_val = json.loads(count_raw) if count_raw.strip() else 0
    if isinstance(count_val, str):
        count_val = int(count_val) if count_val.strip().isdigit() else 0
    total = int(count_val or 0)
    pages = max(1, math.ceil(total / 100)) if total else 18
    by_code: dict[str, dict] = {}
    failed_pages: list[int] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_sina_fund_page, p, node, fund_type): p for p in range(1, pages + 1)}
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
            rows = _sina_fund_page(page, node, fund_type)
        except Exception:  # noqa: BLE001
            continue
        for row in rows:
            by_code.setdefault(row["code"], row)
    if len(by_code) < min_count:
        raise DataSourceError(f"{fund_type} 列表不完整")
    return sorted(by_code.values(), key=lambda r: r["code"])


def _fetch_a_fund_universe() -> list[dict]:
    results: dict[str, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            "ETF": pool.submit(_fetch_sina_fund_list, "etf_hq_fund", "ETF", 500),
            "LOF": pool.submit(_fetch_sina_fund_list, "lof_hq_fund", "LOF", 100),
        }
        for key, fut in futures.items():
            try:
                results[key] = fut.result()
            except Exception:  # noqa: BLE001 - ETF 与 LOF 互为独立列表
                continue
    if not results:
        raise DataSourceError("基金列表获取失败")
    combined = results.get("ETF", []) + results.get("LOF", [])
    return sorted(combined, key=lambda r: r["code"])


def _hk_batch_names(codes: list[str]) -> dict[str, str]:
    if not codes:
        return {}
    url = _SINA_HQ_URL + ",".join(f"hk{c}" for c in codes)
    last_err: Exception | None = None
    text = ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=_SINA_HEADERS)
            with urllib.request.urlopen(req, timeout=12, context=_ssl_context()) as resp:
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
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {
            "a": pool.submit(_fetch_a_universe),
            "fund": pool.submit(_fetch_a_fund_universe),
            "hk": pool.submit(_fetch_hk_universe),
        }
        for key, fut in futures.items():
            try:
                results[key] = fut.result()
            except Exception as exc:  # noqa: BLE001 - A股、基金与港股互为独立数据源
                errors.append(f"{key}: {exc}")
    if not results:
        raise DataSourceError("股票列表获取失败: " + "; ".join(errors))
    return results.get("a", []) + results.get("fund", []) + results.get("hk", [])


def _remember_etfs(data: list[dict] | None) -> None:
    codes = {row["code"] for row in (data or []) if row.get("isFund")}
    if codes:
        _etf_codes.update(codes)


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
    # 并发请求（首屏的 /api/universe、各只持仓的 /api/stock、后台预热）只允许一个线程真正抓取，其余线程等待并复用结果
    with _universe_fetch_lock:
        now = time.time()
        with _cache_lock:
            if not force and _universe_cache["data"] is not None and now - _universe_cache["ts"] < _UNIVERSE_TTL:
                return _universe_cache["data"]
        disk_ts, disk_a, disk_hk = _load_universe_disk()
        disk_a_stocks = [row for row in (disk_a or []) if not row.get("isFund")]
        disk_etfs = [row for row in (disk_a or []) if row.get("isFund")]
        disk_combined = ((disk_a or []) + (disk_hk or [])) or None
        disk_complete = bool(disk_a_stocks) and bool(disk_etfs) and bool(disk_hk)
        if not force and disk_complete and now - disk_ts < _UNIVERSE_TTL:
            _remember_etfs(disk_combined)
            with _cache_lock:
                _universe_cache["data"] = disk_combined
                _universe_cache["ts"] = disk_ts
            return disk_combined
        try:
            data = fetch_universe()
            has_a = any(row.get("market") != "HK" and not row.get("isFund") for row in data)
            has_etf = any(row.get("isFund") for row in data)
            has_hk = any(row.get("market") == "HK" for row in data)
            if not has_a and disk_a_stocks:
                data = list(disk_a_stocks) + list(data)
            if not has_etf and disk_etfs:
                data = list(data) + list(disk_etfs)
            if not has_hk and disk_hk:
                data = list(data) + list(disk_hk)
        except Exception:
            stale = _universe_cache.get("data") or disk_combined
            if stale:
                _remember_etfs(stale)
                with _cache_lock:
                    _universe_cache["data"] = stale
                    _universe_cache["ts"] = now
                return stale
            raise
        _remember_etfs(data)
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
    with _fx_fetch_lock:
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
    """按代码自动分派 A 股、港股、A 股 ETF 的分红记录接口。"""
    if is_hk_code(code):
        return fetch_hk_dividend_records(code)
    if is_a_etf(code):
        return fetch_a_fund_dividend_records(code)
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


def _fund_fhsp_records(code: str) -> tuple[str, list[dict]]:
    html = _http_text(_FUND_FHSP_URL.format(code=code), _FUND_FHSP_HEADERS, timeout=12.0, retries=1)
    title_match = re.search(r"<title>\s*(.*?)\s*</title>", html, re.S)
    fund_name = ""
    if title_match:
        matched = re.match(r"(.+?)\((\d{6})\)", title_match.group(1))
        if matched:
            fund_name = normalize_display_name(matched.group(1))
    if fund_name:
        _fund_name_cache[code] = fund_name
    records: list[dict] = []
    table_match = re.search(r"<table[^>]*cfxq[^>]*>(.*?)</table>", html, re.S)
    table_html = table_match.group(1) if table_match else ""
    for row_html in re.findall(r"<tr[^>]*>(.*?)</tr>", table_html, re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)
        if len(cells) < 5:
            continue
        year_raw, reg_raw, ex_raw, plan_raw, pay_raw = cells[:5]
        plan_text = re.sub(r"<[^>]+>", "", plan_raw).strip()
        matched = re.search(r"每\s*(\d*)\s*份(?:派发?|分红)?\s*(?:现金)?\s*([\d.]+)\s*元", plan_text)
        if not matched:
            continue
        parts = float(matched.group(1) or 1)
        amount = float(matched.group(2))
        if parts <= 0 or amount <= 0:
            continue
        per_ten = round(amount / parts * 10, 6)
        ex_date = _to_date(re.sub(r"<[^>]+>", "", ex_raw).strip())
        reg_date = _to_date(re.sub(r"<[^>]+>", "", reg_raw).strip())
        pay_date = _to_date(re.sub(r"<[^>]+>", "", pay_raw).strip())
        year_text = re.sub(r"<[^>]+>", "", year_raw).strip().replace("年", "")
        if not year_text and ex_date:
            year_text = str(ex_date.year)
        records.append({
            "SECURITY_CODE": code,
            "SECURITY_NAME_ABBR": fund_name,
            "PRETAX_BONUS_RMB": per_ten,
            "EX_DIVIDEND_DATE": ex_date.isoformat() if ex_date else None,
            "REPORT_DATE": reg_date.isoformat() if reg_date else None,
            "DIVIDEND_DATE": pay_date.isoformat() if pay_date else None,
            "IMPL_PLAN_PROFILE": plan_text,
            "ASSIGN_PROGRESS": "实施分配",
            "PERIOD_LABEL": f"{year_text}年分红" if year_text else "基金分红",
            "NOTICE_DATE": reg_date.isoformat() if reg_date else None,
        })
    return fund_name, records


def fetch_a_fund_dividend_records(code: str) -> list[dict]:
    """A 股 ETF / 场内基金分红：解析天天基金 F10 分红送配页面。"""
    _name, records = _fund_fhsp_records(code)
    return records


def _parse_fee_percent(text: str, label: str) -> float | None:
    matched = re.search(label + r"\s*([0-9]+(?:\.[0-9]+)?)%\s*（每年）", text)
    if not matched:
        return None
    return float(matched.group(1))


def fetch_fund_fee(code: str) -> dict | None:
    """A 股 ETF / 场内基金费率：解析天天基金 F10 基本概况的年度费率。"""
    html = _http_text(_FUND_JBGK_URL.format(code=code), _FUND_FHSP_HEADERS, timeout=12.0, retries=1)
    title_match = re.search(r"<title>\s*(.*?)\s*</title>", html, re.S)
    if title_match:
        matched = re.match(r"(.+?)\((\d{6})\)", title_match.group(1))
        if matched:
            _fund_name_cache[code] = normalize_display_name(matched.group(1))
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    management = _parse_fee_percent(text, "管理费率")
    custody = _parse_fee_percent(text, "托管费率")
    sales_service = _parse_fee_percent(text, "销售服务费率")
    if management is None and custody is None and sales_service is None:
        return None
    total = round(sum(v for v in (management, custody, sales_service) if v is not None), 4)
    return {
        "management": management,
        "custody": custody,
        "salesService": sales_service,
        "total": total,
        "source": "eastmoney",
    }


def _load_fund_fee_disk_locked() -> None:
    global _fund_fee_disk_loaded
    if _fund_fee_disk_loaded:
        return
    _fund_fee_disk_loaded = True
    try:
        with open(_FUND_FEE_FILE, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        if isinstance(payload, dict):
            for code, entry in payload.items():
                if isinstance(entry, dict) and isinstance(entry.get("fee"), dict):
                    _fund_fee_cache[code] = (float(entry.get("ts") or 0), entry["fee"])
    except (OSError, ValueError, TypeError):
        pass


def _save_fund_fee_disk_locked() -> None:
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        tmp = _FUND_FEE_FILE + ".tmp"
        payload = {code: {"ts": ts, "fee": fee} for code, (ts, fee) in _fund_fee_cache.items()}
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, _FUND_FEE_FILE)
    except OSError:
        pass


def get_fund_fee_cached(code: str, refresh: bool = False) -> dict | None:
    now = time.time()
    with _cache_lock:
        _load_fund_fee_disk_locked()
        cached = _fund_fee_cache.get(code)
        if not refresh and cached and now - cached[0] < _FEE_TTL:
            return cached[1]
    try:
        fee = fetch_fund_fee(code)
    except Exception:  # noqa: BLE001 - 费率抓取失败不影响行情与分红
        return None
    if fee is None:
        return None
    with _cache_lock:
        _fund_fee_cache[code] = (time.time(), fee)
        _save_fund_fee_disk_locked()
    return fee


def _yahoo_symbol(code: str) -> str:
    if is_hk_code(code):
        return f"{int(code):04d}.HK"
    _secid, market = secid_for(code)
    suffix = {"SH": "SS", "SZ": "SZ", "BJ": "BJ"}.get(market, "SZ")
    return f"{code}.{suffix}"


def _fetch_yahoo_series(code: str) -> dict:
    """获取 Yahoo 日线收盘价与分红事件（A 股、港股、ETF 通用）。"""
    symbol = _yahoo_symbol(code)
    start_ts = int((now_cn() - timedelta(days=365 * 12)).timestamp())
    url = (
        _YAHOO_CHART_URL.format(symbol=urllib.parse.quote(symbol))
        + f"?period1={start_ts}&period2={int(time.time())}&events=div&interval=1d"
    )
    text = _http_text(url, _YAHOO_HEADERS, timeout=12.0, retries=1)
    payload = json.loads(text)
    chart = payload.get("chart") or {}
    result = (chart.get("result") or [None])[0]
    if not result:
        error = chart.get("error") or {}
        raise DataSourceError(f"Yahoo 行情失败: {error.get('description') or error.get('code') or '无数据'}")
    meta = result.get("meta") or {}
    timestamps = result.get("timestamp") or []
    quote_list = ((result.get("indicators") or {}).get("quote") or [{}])
    closes = quote_list[0].get("close") if quote_list else []
    prices: list[tuple[str, float]] = []
    seen_dates: set[str] = set()
    for ts, close in zip(timestamps, closes):
        value = _parse_number(close)
        if not ts or value is None or value <= 0:
            continue
        day = datetime.fromtimestamp(int(ts), SH_TZ).date().isoformat()
        if day in seen_dates:
            continue
        seen_dates.add(day)
        prices.append((day, value))
    prices.sort(key=lambda item: item[0])
    dividends: list[tuple[str, float]] = []
    seen_divs: set[tuple[str, float]] = set()
    for item in ((result.get("events") or {}).get("dividends") or {}).values():
        amount = _parse_number(item.get("amount"))
        ts = item.get("date")
        if amount is None or amount <= 0 or not ts:
            continue
        day = datetime.fromtimestamp(int(ts), SH_TZ).date().isoformat()
        key = (day, round(amount, 6))
        if key in seen_divs:
            continue
        seen_divs.add(key)
        dividends.append(key)
    dividends.sort(key=lambda item: item[0])
    return {
        "symbol": symbol,
        "isFund": str(meta.get("instrumentType") or "").upper() == "ETF",
        "name": normalize_display_name(str(meta.get("longName") or meta.get("shortName") or "")),
        "currency": meta.get("currency") or ("HKD" if is_hk_code(code) else "CNY"),
        "prices": prices,
        "dividends": dividends,
    }


def _get_yahoo_series_cached(code: str, refresh: bool = False) -> dict:
    now = time.time()
    with _cache_lock:
        cached = _yahoo_cache.get(code)
        if not refresh and cached and now - cached[0] < _HISTORY_TTL:
            return cached[1]
    data = _fetch_yahoo_series(code)
    with _cache_lock:
        _yahoo_cache[code] = (time.time(), data)
    return data


def _fetch_hk_yahoo_dividend_records(code: str) -> list[dict]:
    try:
        data = _get_yahoo_series_cached(code)
    except Exception:  # noqa: BLE001 - 港股 ETF 分红兜底失败时按无分红处理
        return []
    records = []
    for ex_date, amount in data.get("dividends") or []:
        records.append({
            "SECURITY_CODE": code,
            "PLAN_EXPLAIN": f"每股派港元 {amount} 元",
            "EX_DIVIDEND_DATE": ex_date,
            "NOTICE_DATE": None,
            "DIVIDEND_DATE": None,
            "YEAR": ex_date[:4],
            "REPORT_TYPE": "",
            "IS_BFP": "0",
            "_source": "yahoo",
        })
    return records


def fetch_hk_dividend_records(code: str) -> list[dict]:
    records = _fetch_hk_em_dividend_records(code)
    if records:
        return records
    return _fetch_hk_yahoo_dividend_records(code)


def _fetch_hk_em_dividend_records(code: str) -> list[dict]:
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


def is_hk_fund(code: str, records: list | None = None, name: str = "") -> bool:
    if records and any(rec.get("_source") == "yahoo" for rec in records):
        try:
            return bool(_get_yahoo_series_cached(code).get("isFund"))
        except Exception:  # noqa: BLE001
            return True
    if records:
        return False
    try:
        return bool(_get_yahoo_series_cached(code).get("isFund"))
    except Exception:  # noqa: BLE001
        return bool(re.search(r"ETF|基金|TRUST|INDEX", name or "", re.IGNORECASE))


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
        period_label = str(rec.get("PERIOD_LABEL") or "").strip() or _a_period_label(report_date)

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
                    "periodLabel": period_label,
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
                    "periodLabel": period_label,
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
                    "periodLabel": period_label,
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


def _fetch_kline_em(code: str) -> list[tuple[str, float]]:
    secid, _market = secid_for(code)
    beg = (today_cn() - timedelta(days=365 * 12)).strftime("%Y%m%d")
    end = today_cn().strftime("%Y%m%d")
    params = {
        "secid": secid,
        "klt": "101",
        "fqt": "0",
        "beg": beg,
        "end": end,
        "lmt": "1000000",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        "ut": _UT_TOKEN,
    }
    payload = _http_json(_KLINE_HOSTS, f"{_KLINE_PATH}?{urllib.parse.urlencode(params)}", timeout=12.0)
    klines = ((payload or {}).get("data") or {}).get("klines") or []
    prices: list[tuple[str, float]] = []
    for line in klines:
        parts = str(line).split(",")
        if len(parts) < 3:
            continue
        close = _parse_number(parts[2])
        if close is None or close <= 0:
            continue
        prices.append((parts[0][:10], close))
    return prices


def _fetch_sina_kline(code: str) -> list[tuple[str, float]]:
    if is_hk_code(code):
        raise DataSourceError("新浪日线仅支持 A 股")
    symbol = _sina_symbol(code)
    url = (
        "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
        f"?symbol={symbol}&scale=240&ma=no&datalen=1023"
    )
    text = _http_text(url, _SINA_HEADERS, timeout=12.0, retries=1)
    items = json.loads(text) if text.strip() and text.strip() != "null" else []
    prices: list[tuple[str, float]] = []
    for item in items if isinstance(items, list) else []:
        day = str(item.get("day") or "")[:10]
        close = _parse_number(item.get("close"))
        if day and close is not None and close > 0:
            prices.append((day, close))
    return prices


def _fetch_tencent_kline(code: str) -> list[tuple[str, float]]:
    if is_hk_code(code):
        symbol = f"hk{code}"
    else:
        _secid, market = secid_for(code)
        prefix = {"SH": "sh", "SZ": "sz", "BJ": "bj"}.get(market, "sz")
        symbol = prefix + code
    url = (
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        f"?param={symbol},day,,,2000,qfq"
    )
    text = _http_text(
        url,
        {"User-Agent": _UA, "Accept": "*/*", "Referer": "https://gu.qq.com/"},
        timeout=12.0,
        retries=1,
    )
    payload = json.loads(text)
    node = ((payload.get("data") or {}).get(symbol) or {})
    klines = node.get("qfqday") or node.get("day") or []
    prices: list[tuple[str, float]] = []
    for row in klines:
        if not isinstance(row, list) or len(row) < 3:
            continue
        day = str(row[0])[:10]
        close = _parse_number(row[2])
        if day and close is not None and close > 0:
            prices.append((day, close))
    return prices


def get_price_history_cached(code: str, refresh: bool = False) -> list[tuple[str, float]]:
    now = time.time()
    with _cache_lock:
        cached = _kline_cache.get(code)
        if not refresh and cached and now - cached[0] < _HISTORY_TTL:
            return cached[1]
    candidates: list[list[tuple[str, float]]] = []
    try:
        yahoo_prices = _get_yahoo_series_cached(code, refresh=refresh).get("prices") or []
        if yahoo_prices:
            candidates.append(yahoo_prices)
    except Exception:  # noqa: BLE001 - 继续尝试备用价格源
        pass
    if not candidates or len(max(candidates, key=len)) < 60:
        for fetcher in (_fetch_sina_kline, _fetch_tencent_kline, _fetch_kline_em):
            try:
                prices = fetcher(code)
            except Exception:  # noqa: BLE001 - 多价格源互为备份
                continue
            if prices:
                candidates.append(prices)
    prices = max(candidates, key=len) if candidates else []
    if not prices:
        raise DataSourceError("历史价格数据为空")
    with _cache_lock:
        _kline_cache[code] = (time.time(), prices)
    return prices


def _fetch_a_valuation_history(code: str) -> list[dict]:
    rows: list[dict] = []
    for page in range(1, 8):
        params = {
            "reportName": "RPT_VALUEANALYSIS_DET",
            "columns": "TRADE_DATE,PE_TTM,PB_MRQ",
            "filter": f'(SECURITY_CODE="{code}")',
            "pageNumber": str(page),
            "pageSize": "500",
            "sortColumns": "TRADE_DATE",
            "sortTypes": "-1",
        }
        payload = _http_json(_DATACENTER_HOSTS, f"{_DIVIDEND_PATH}?{urllib.parse.urlencode(params)}", timeout=12.0)
        result = (payload or {}).get("result")
        if not result:
            break
        data = result.get("data") or []
        if not data:
            break
        for row in data:
            day = _to_date(row.get("TRADE_DATE"))
            if not day:
                continue
            rows.append({
                "date": day.isoformat(),
                "pe": _parse_number(row.get("PE_TTM")),
                "pb": _parse_number(row.get("PB_MRQ")),
            })
        pages = int(result.get("pages") or 1)
        if page >= min(pages, 7):
            break
    rows.sort(key=lambda item: item["date"])
    return rows


def _fetch_hk_financial_history(code: str) -> list[dict]:
    params = {
        "reportName": "RPT_HKF10_FN_MAININDICATOR",
        "columns": "REPORT_DATE,REPORT_TYPE,EPS_TTM,BPS",
        "filter": f'(SECURITY_CODE="{code}")',
        "pageNumber": "1",
        "pageSize": "200",
        "sortColumns": "REPORT_DATE",
        "sortTypes": "-1",
    }
    payload = _http_json(_DATACENTER_HOSTS, f"{_DIVIDEND_PATH}?{urllib.parse.urlencode(params)}", timeout=12.0)
    result = (payload or {}).get("result")
    if not result:
        return []
    rows: list[dict] = []
    for row in result.get("data") or []:
        day = _to_date(row.get("REPORT_DATE"))
        if not day:
            continue
        eps = _parse_number(row.get("EPS_TTM"))
        bps = _parse_number(row.get("BPS"))
        if eps is None and bps is None:
            continue
        rows.append({
            "date": day.isoformat(),
            "eps": eps,
            "bps": bps,
        })
    rows.sort(key=lambda item: item["date"])
    return rows


def get_valuation_history_cached(code: str, refresh: bool = False) -> dict:
    now = time.time()
    with _cache_lock:
        cached = _valuation_cache.get(code)
        if not refresh and cached and now - cached[0] < _VALUATION_TTL:
            return cached[1]
    if is_hk_code(code):
        kind = "hk"
        rows = _fetch_hk_financial_history(code)
    elif is_a_etf(code):
        kind = "none"
        rows = []
    else:
        kind = "a"
        rows = _fetch_a_valuation_history(code)
    data = {"kind": kind, "rows": rows}
    with _cache_lock:
        _valuation_cache[code] = (time.time(), data)
    return data


def _extract_dividend_events(code: str, records: list[dict], today: date, fx: dict | None = None) -> list[tuple[date, float]]:
    events: list[tuple[date, float]] = []
    for rec in records or []:
        if is_hk_code(code):
            dps, _ = parse_hk_plan_dps(str(rec.get("PLAN_EXPLAIN") or ""), fx)
        else:
            cash = _parse_number(rec.get("PRETAX_BONUS_RMB"))
            dps = round(cash / 10.0, 6) if cash is not None and cash > 0 else None
        if dps is None or dps <= 0:
            continue
        ex_date = _to_date(rec.get("EX_DIVIDEND_DATE"))
        if not ex_date or ex_date > today:
            continue
        if ex_date < today - timedelta(days=366 * 11):
            continue
        events.append((ex_date, dps))
    events.sort(key=lambda item: item[0])
    deduped: list[tuple[date, float]] = []
    seen: set[tuple[str, float]] = set()
    for ex_date, dps in events:
        key = (ex_date.isoformat(), dps)
        if key in seen:
            continue
        seen.add(key)
        deduped.append((ex_date, dps))
    return deduped


def _years_ago(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def _percentile_rank(values: list[float], current: float | None) -> float | None:
    if current is None or current <= 0 or len(values) < 5:
        return None
    below = sum(1 for value in values if value <= current)
    return round(below / len(values) * 100, 1)


def _compute_history_percentiles(
    code: str,
    events: list[tuple[date, float]],
    prices: list[tuple[str, float]],
    valuation: dict,
    current_price: float | None,
    current_ttm: float,
    today: date,
) -> dict:
    windows = [("1y", 1), ("3y", 3), ("5y", 5), ("10y", 10)]
    event_dates = [item[0] for item in events]
    prefix = [0.0]
    for _ex_date, dps in events:
        prefix.append(prefix[-1] + dps)

    def ttm_at(day: date) -> float:
        right = bisect.bisect_right(event_dates, day)
        left = bisect.bisect_right(event_dates, day - timedelta(days=365))
        return prefix[right] - prefix[left]

    dated_prices: list[tuple[str, float, float]] = []
    for day_str, close in prices or []:
        if close is None or close <= 0:
            continue
        try:
            day = date.fromisoformat(day_str[:10])
        except ValueError:
            continue
        dated_prices.append((day.isoformat(), close, ttm_at(day)))
    dated_prices.sort(key=lambda item: item[0])

    price_now = current_price
    if price_now is None and dated_prices:
        price_now = dated_prices[-1][1]
    current_div_yield = (current_ttm / price_now) if price_now and current_ttm > 0 else None

    kind = (valuation or {}).get("kind") or "none"
    val_rows = (valuation or {}).get("rows") or []
    current_pe = None
    current_pb = None
    hk_fin: list[dict] = []
    hk_eff_dates: list[str] = []
    if kind == "a" and val_rows:
        latest = val_rows[-1]
        if latest.get("pe") is not None and latest["pe"] > 0:
            current_pe = round(latest["pe"], 2)
        if latest.get("pb") is not None and latest["pb"] > 0:
            current_pb = round(latest["pb"], 2)
    elif kind == "hk" and val_rows:
        hk_fin = val_rows
        latest = hk_fin[-1]
        if price_now and latest.get("eps") and latest["eps"] > 0:
            current_pe = round(price_now / latest["eps"], 2)
        if price_now and latest.get("bps") and latest["bps"] > 0:
            current_pb = round(price_now / latest["bps"], 2)
        for row in hk_fin:
            eff = date.fromisoformat(row["date"]) + timedelta(days=90)
            hk_eff_dates.append(eff.isoformat())

    windows_out: dict[str, dict] = {}
    for label, years in windows:
        cutoff = _years_ago(today, years).isoformat()
        pts = [item for item in dated_prices if item[0] > cutoff]
        price_values = [item[1] for item in pts]
        yield_values = [item[2] / item[1] for item in pts if item[2] > 0 and item[1] > 0]
        pe_values: list[float] = []
        pb_values: list[float] = []
        if kind == "a":
            pe_values = [r["pe"] for r in val_rows if r["date"] > cutoff and r.get("pe") and r["pe"] > 0]
            pb_values = [r["pb"] for r in val_rows if r["date"] > cutoff and r.get("pb") and r["pb"] > 0]
        elif kind == "hk" and hk_fin:
            for day_str, close, _ttm in pts:
                idx = bisect.bisect_right(hk_eff_dates, day_str) - 1
                if idx < 0:
                    continue
                row = hk_fin[idx]
                if row.get("eps") and row["eps"] > 0:
                    pe_values.append(close / row["eps"])
                if row.get("bps") and row["bps"] > 0:
                    pb_values.append(close / row["bps"])
        windows_out[label] = {
            "divYield": _percentile_rank(yield_values, current_div_yield),
            "pe": _percentile_rank(pe_values, current_pe),
            "pb": _percentile_rank(pb_values, current_pb),
            "price": _percentile_rank(price_values, price_now),
        }

    return {
        "current": {
            "divYield": round(current_div_yield, 6) if current_div_yield is not None else None,
            "pe": current_pe,
            "pb": current_pb,
            "price": price_now,
        },
        "windows": windows_out,
    }


def get_stock(code: str, refresh: bool = False, universe: list[dict] | None = None) -> dict:
    code, _kind = normalize_code(code)
    hk = is_hk_code(code)

    uni_map: dict[str, str] = {}
    uni_rows: dict[str, dict] = {}
    if universe is None:
        try:
            universe = get_universe()
        except Exception:  # noqa: BLE001 - 股票列表不可用时仍可查询个股
            universe = []
    for row in universe:
        uni_map[row["code"]] = row["name"]
        uni_rows[row["code"]] = row

    with ThreadPoolExecutor(max_workers=4) as pool:
        quote_future = pool.submit(get_quote_cached, code, refresh)
        div_future = pool.submit(get_dividend_records_cached, code, refresh)
        price_future = pool.submit(get_price_history_cached, code, refresh)
        val_future = pool.submit(get_valuation_history_cached, code, refresh)
        quote, quote_error = quote_future.result()
        records, div_error = div_future.result()
        try:
            price_history = price_future.result()
        except Exception:  # noqa: BLE001 - 历史价格失败不影响行情与分红
            price_history = []
        try:
            valuation = val_future.result()
        except Exception:  # noqa: BLE001 - 估值历史失败时仅缺少 PE/PB 分位
            valuation = {"kind": "none", "rows": []}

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
        is_fund = is_hk_fund(code, records, name)
        fund_type = "ETF" if is_fund else None
    else:
        is_fund = is_a_etf(code)
        name = (
            view["nameHint"]
            or (_fund_name_cache.get(code) if is_fund else "")
            or uni_map.get(code)
            or (quote or {}).get("name")
            or code
        )
        fund_type = None
        if is_fund:
            row = uni_rows.get(code) or {}
            fund_type = row.get("type") or (
                "ETF" if (re.fullmatch(r"(?:51|52|56|58)\d{4}", code) or code.startswith("159")) else "LOF"
            )
    currency = "HKD" if hk else "CNY"

    today = today_cn()
    try:
        events = _extract_dividend_events(code, records, today, fx)
        percentiles = _compute_history_percentiles(code, events, price_history, valuation, price, ttm_dps, today)
    except Exception:  # noqa: BLE001 - 分位计算失败不影响主流程
        percentiles = {
            "current": {"divYield": ttm_yield, "pe": None, "pb": None, "price": price},
            "windows": {},
        }

    errors = []
    if quote_error:
        errors.append("行情数据获取失败")
    if div_error:
        errors.append("分红数据获取失败")
    if hk and fx and fx.get("fallback"):
        errors.append("汇率暂不可用，按参考汇率折算")

    current_metrics = percentiles.get("current") or {}
    fee = get_fund_fee_cached(code, refresh) if (is_fund and not hk) else None
    return {
        "code": code,
        "name": name,
        "market": market,
        "currency": currency,
        "isFund": is_fund,
        "fundType": fund_type,
        "securityType": fund_type or "STOCK",
        "fee": fee,
        "price": price,
        "changePct": (quote or {}).get("changePct"),
        "quoteTime": (quote or {}).get("quoteTime"),
        "asOf": today.isoformat(),
        "fxToCny": fx["HKDCNY"] if hk and fx else 1.0,
        "fxUpdatedAt": fx.get("updatedAt") if hk and fx else None,
        "fxFallback": bool(fx.get("fallback")) if hk and fx else False,
        "ttmDps": ttm_dps,
        "ttmYield": ttm_yield,
        "pe": current_metrics.get("pe"),
        "pb": current_metrics.get("pb"),
        "percentiles": percentiles,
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


# ============ 选股筛选（全市场快照 + 历史分位） ============
_TENCENT_QUOTE_HEADERS = {
    "User-Agent": _UA,
    "Referer": "https://gu.qq.com/",
    "Accept": "*/*",
}
_FUND_DIVIDEND_URL = (
    "https://fund.eastmoney.com/Data/funddataIndex_Interface.aspx"
    "?dt=8&page={page}&rank=DJR&sort=desc&gs=&ftype=&year={year}"
)
_SCREENER_TTL = 12 * 3600
_SCREENER_CACHE_VERSION = 2
_SCREENER_SCOPES = ("a_stock", "hk_stock", "a_fund", "hk_fund")
_screener_mem_cache: dict[str, tuple[float, list[dict]]] = {}
_screener_aux_cache: dict[str, tuple[float, object]] = {}
_screener_lock = threading.Lock()


def _parse_float(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip().replace(",", "").replace("%", "")
        if value in ("", "-", "--", "null", "None"):
            return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _tencent_symbol(code: str) -> str:
    if is_hk_code(code):
        return "hk" + code
    _secid, market = secid_for(code)
    prefix = {"SH": "sh", "SZ": "sz", "BJ": "bj"}.get(market, "sz")
    return prefix + code


def _fetch_tencent_quote_batch(codes: list[str]) -> dict[str, list[str]]:
    if not codes:
        return {}
    url = "https://qt.gtimg.cn/q=" + ",".join(_tencent_symbol(code) for code in codes)
    try:
        text = _http_text(url, _TENCENT_QUOTE_HEADERS, timeout=15.0, retries=1, encoding="gbk")
    except Exception:  # noqa: BLE001 - 批量行情失败时由调用方跳过缺失标的
        return {}
    out: dict[str, list[str]] = {}
    for line in text.split(";"):
        line = line.strip()
        if not line.startswith("v_"):
            continue
        try:
            _key, rest = line.split("=", 1)
            body = rest.strip().strip('"')
            parts = body.split("~")
            if len(parts) < 50:
                continue
            code = parts[2].strip()
            if code:
                out[code] = parts
        except Exception:  # noqa: BLE001
            continue
    return out


def _fetch_tencent_quotes(codes: list[str], batch_size: int = 150, workers: int = 8) -> dict[str, list[str]]:
    unique = list(dict.fromkeys(codes))
    chunks = [unique[i:i + batch_size] for i in range(0, len(unique), batch_size)]
    if not chunks:
        return {}
    merged: dict[str, list[str]] = {}
    with ThreadPoolExecutor(max_workers=min(workers, len(chunks))) as pool:
        for part in pool.map(_fetch_tencent_quote_batch, chunks):
            merged.update(part)
    return merged


def _screener_disk_path(scope: str) -> str:
    return os.path.join(_CACHE_DIR, f"screener_{scope}.json")


def _load_screener_disk(scope: str) -> tuple[float, list[dict]] | None:
    try:
        with open(_screener_disk_path(scope), "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        if int(payload.get("version") or 0) != _SCREENER_CACHE_VERSION:
            return None
        ts = float(payload.get("ts") or 0)
        rows = payload.get("rows")
        if isinstance(rows, list) and rows and time.time() - ts < _SCREENER_TTL:
            return ts, rows
    except Exception:  # noqa: BLE001
        pass
    return None


def _save_screener_disk(scope: str, rows: list[dict]) -> None:
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        path = _screener_disk_path(scope)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": _SCREENER_CACHE_VERSION, "ts": time.time(), "rows": rows}, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001
        pass


def _parse_js_var_array(text: str, name: str) -> list:
    match = re.search(r"var\s+" + re.escape(name) + r"\s*=\s*(\[.*?\])\s*;", text, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _fetch_fund_dividend_year(year: int) -> list[list]:
    first_text = _http_text(
        _FUND_DIVIDEND_URL.format(page=1, year=year),
        {"User-Agent": _UA, "Referer": "https://fund.eastmoney.com/data/fundfenhong.html"},
        timeout=15.0,
        retries=1,
    )
    first_rows = _parse_js_var_array(first_text, "jjfh_data")
    pages = 1
    info_pos = first_text.find("pageinfo")
    if info_pos >= 0:
        try:
            inner = first_text[info_pos:info_pos + 80].split("[", 1)[1].split("]", 1)[0]
            pages = max(1, int(inner.split(",")[0].strip()))
        except Exception:  # noqa: BLE001
            pages = 1
    rows: list[list] = list(first_rows)
    if pages > 1:
        def fetch_page(page: int) -> list:
            try:
                text = _http_text(
                    _FUND_DIVIDEND_URL.format(page=page, year=year),
                    {"User-Agent": _UA, "Referer": "https://fund.eastmoney.com/data/fundfenhong.html"},
                    timeout=15.0,
                    retries=1,
                )
                return _parse_js_var_array(text, "jjfh_data")
            except Exception:  # noqa: BLE001
                return []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for part in pool.map(fetch_page, range(2, pages + 1)):
                if part:
                    rows.extend(part)
    return rows


def get_fund_dividend_ttm_map(refresh: bool = False) -> dict[str, float]:
    """全市场基金近 365 天每份累计分红（按除息日）。"""
    key = "fund_div_ttm"
    now = time.time()
    with _screener_lock:
        cached = _screener_aux_cache.get(key)
        if not refresh and cached and now - cached[0] < _SCREENER_TTL:
            return cached[1]  # type: ignore[return-value]
    today = today_cn()
    start = today - timedelta(days=365)
    years = sorted({start.year, today.year})
    totals: dict[str, float] = {}
    for year in years:
        try:
            rows = _fetch_fund_dividend_year(year)
        except Exception:  # noqa: BLE001
            rows = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 5:
                continue
            code = str(row[0] or "").strip()
            if not code:
                continue
            try:
                ex_date = date.fromisoformat(str(row[3] or "")[:10])
            except ValueError:
                continue
            if not (start < ex_date <= today):
                continue
            dps = _parse_float(row[4])
            if dps is not None and dps > 0:
                totals[code] = round(totals.get(code, 0.0) + dps, 6)
    with _screener_lock:
        _screener_aux_cache[key] = (time.time(), totals)
    return totals


def _fetch_hk_fin_bulk_page(filter_expr: str, page: int) -> tuple[int, list[dict]]:
    params = {
        "reportName": "RPT_HKF10_FN_MAININDICATOR",
        "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE,EPS_TTM,BPS",
        "filter": filter_expr,
        "pageNumber": str(page),
        "pageSize": "500",
        "sortColumns": "REPORT_DATE",
        "sortTypes": "-1",
    }
    try:
        data = _http_json(
            _DATACENTER_HOSTS,
            "/api/data/v1/get?" + urllib.parse.urlencode(params),
            timeout=15.0,
            retries=1,
        )
    except Exception:  # noqa: BLE001
        return 0, []
    result = (data or {}).get("result") or {}
    rows = result.get("data") or []
    pages = int(result.get("pages") or 0)
    return pages, rows if isinstance(rows, list) else []


def get_hk_fin_bulk_latest(refresh: bool = False) -> dict[str, dict]:
    """港股全市场最近一期 EPS_TTM / BPS（用于快照 PE/PB）。"""
    key = "hk_fin_latest"
    now = time.time()
    with _screener_lock:
        cached = _screener_aux_cache.get(key)
        if not refresh and cached and now - cached[0] < _SCREENER_TTL:
            return cached[1]  # type: ignore[return-value]
    start = (today_cn() - timedelta(days=730)).isoformat()
    filter_expr = f"(REPORT_DATE>='{start}')"
    pages, first_rows = _fetch_hk_fin_bulk_page(filter_expr, 1)
    rows: list[dict] = list(first_rows)
    if pages > 1:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for _p, part in pool.map(lambda p: _fetch_hk_fin_bulk_page(filter_expr, p), range(2, pages + 1)):
                if part:
                    rows.extend(part)
    latest: dict[str, dict] = {}
    for row in rows:
        code = str(row.get("SECURITY_CODE") or "").strip()
        if not code or code in latest:
            continue
        eps = _parse_float(row.get("EPS_TTM"))
        bps = _parse_float(row.get("BPS"))
        if eps is None and bps is None:
            continue
        latest[code] = {
            "date": str(row.get("REPORT_DATE") or "")[:10],
            "eps": eps if eps is not None and eps > 0 else None,
            "bps": bps if bps is not None and bps > 0 else None,
        }
    with _screener_lock:
        _screener_aux_cache[key] = (time.time(), latest)
    return latest


def _fetch_yahoo_ttm_dividend(code: str) -> float:
    symbol = _yahoo_symbol(code)
    start_ts = int((now_cn() - timedelta(days=400)).timestamp())
    url = (
        _YAHOO_CHART_URL.format(symbol=urllib.parse.quote(symbol))
        + f"?period1={start_ts}&period2={int(time.time())}&events=div&interval=1mo"
    )
    text = _http_text(url, _YAHOO_HEADERS, timeout=12.0, retries=1)
    payload = json.loads(text)
    chart = payload.get("chart") or {}
    result = (chart.get("result") or [None])[0]
    if not result:
        return 0.0
    today = today_cn()
    start = today - timedelta(days=365)
    total = 0.0
    seen: set[tuple[str, float]] = set()
    for item in ((result.get("events") or {}).get("dividends") or {}).values():
        amount = _parse_float(item.get("amount"))
        ts = item.get("date")
        if amount is None or amount <= 0 or not ts:
            continue
        day = datetime.fromtimestamp(int(ts), SH_TZ).date()
        if not (start < day <= today):
            continue
        key = (day.isoformat(), round(amount, 6))
        if key in seen:
            continue
        seen.add(key)
        total += amount
    return round(total, 6)


def _build_screener_a_stock() -> list[dict]:
    universe = get_universe()
    rows = [row for row in universe if row.get("market") != "HK" and not row.get("isFund")]
    quotes = _fetch_tencent_quotes([row["code"] for row in rows])
    out: list[dict] = []
    for row in rows:
        code = row["code"]
        parts = quotes.get(code)
        if not parts:
            continue
        price = _parse_float(parts[3])
        pe = _parse_float(parts[39])
        pb = _parse_float(parts[46])
        mcap = _parse_float(parts[44])
        yld = _parse_float(parts[64])
        out.append({
            "code": code,
            "name": row.get("name") or parts[1] or code,
            "market": row.get("market") or secid_for(code)[1],
            "type": "STOCK",
            "isFund": False,
            "currency": "CNY",
            "price": price,
            "dividendYield": round(yld / 100.0, 6) if yld is not None and yld > 0 else None,
            "pe": round(pe, 2) if pe is not None and pe > 0 else None,
            "pb": round(pb, 2) if pb is not None and pb > 0 else None,
            "marketCap": mcap,
        })
    return out


def _build_screener_a_fund() -> list[dict]:
    universe = get_universe()
    rows = [row for row in universe if row.get("market") != "HK" and row.get("isFund")]
    quotes = _fetch_tencent_quotes([row["code"] for row in rows])
    ttm_map = get_fund_dividend_ttm_map()
    out: list[dict] = []
    for row in rows:
        code = row["code"]
        parts = quotes.get(code)
        if not parts:
            continue
        price = _parse_float(parts[3])
        dps = ttm_map.get(code) or 0.0
        yld = (dps / price) if price and price > 0 and dps > 0 else None
        fund_type = row.get("type") or ("ETF" if is_a_etf(code) else "LOF")
        out.append({
            "code": code,
            "name": row.get("name") or parts[1] or code,
            "market": row.get("market") or secid_for(code)[1],
            "type": fund_type,
            "isFund": True,
            "currency": "CNY",
            "price": price,
            "dividendYield": round(yld, 6) if yld is not None else None,
            "pe": None,
            "pb": None,
            "marketCap": None,
        })
    return out


def _fetch_hk_quotes_snapshot() -> dict[str, list[str]]:
    universe = get_universe()
    codes = [row["code"] for row in universe if row.get("market") == "HK"]
    return _fetch_tencent_quotes(codes)


def _build_screener_hk_stock(quotes: dict[str, list[str]] | None = None) -> list[dict]:
    universe = get_universe()
    rows = [row for row in universe if row.get("market") == "HK"]
    quotes = quotes if quotes is not None else _fetch_tencent_quotes([row["code"] for row in rows])
    fin_map = get_hk_fin_bulk_latest()
    out: list[dict] = []
    for row in rows:
        code = row["code"]
        parts = quotes.get(code)
        if not parts:
            continue
        typ = parts[63] if len(parts) > 63 else ""
        if str(typ).startswith("GP-FUND"):
            continue
        price = _parse_float(parts[3])
        yld = _parse_float(parts[47])
        mcap = _parse_float(parts[44])
        fin = fin_map.get(code) or {}
        pe = None
        pb = None
        if price and price > 0:
            if fin.get("eps"):
                pe = price / fin["eps"]
            if fin.get("bps"):
                pb = price / fin["bps"]
        if pe is None:
            tpe = _parse_float(parts[39])
            if tpe is not None and tpe > 0:
                pe = tpe
        out.append({
            "code": code,
            "name": row.get("name") or parts[1] or code,
            "market": "HK",
            "type": "STOCK",
            "isFund": False,
            "currency": "HKD",
            "price": price,
            "dividendYield": round(yld / 100.0, 6) if yld is not None and yld > 0 else None,
            "pe": round(pe, 2) if pe is not None and pe > 0 else None,
            "pb": round(pb, 2) if pb is not None and pb > 0 else None,
            "marketCap": mcap,
        })
    return out


def _build_screener_hk_fund(quotes: dict[str, list[str]] | None = None) -> list[dict]:
    universe = get_universe()
    rows = [row for row in universe if row.get("market") == "HK"]
    quotes = quotes if quotes is not None else _fetch_tencent_quotes([row["code"] for row in rows])
    fund_rows: list[tuple[dict, list[str], bool]] = []
    for row in rows:
        parts = quotes.get(row["code"])
        if not parts:
            continue
        typ = str(parts[63] if len(parts) > 63 else "")
        if typ.startswith("GP-FUND"):
            fund_rows.append((row, parts, "REITS" in typ.upper()))

    def resolve(item: tuple[dict, list[str], bool]) -> dict | None:
        row, parts, is_reit = item
        code = row["code"]
        price = _parse_float(parts[3])
        yld = None
        tpe_yld = _parse_float(parts[47])
        if is_reit and tpe_yld is not None and tpe_yld > 0:
            yld = tpe_yld / 100.0
        elif price and price > 0:
            try:
                ttm = _fetch_yahoo_ttm_dividend(code)
            except Exception:  # noqa: BLE001
                ttm = 0.0
            if ttm > 0:
                yld = ttm / price
        return {
            "code": code,
            "name": row.get("name") or parts[1] or code,
            "market": "HK",
            "type": "REIT" if is_reit else "ETF",
            "isFund": True,
            "currency": "HKD",
            "price": price,
            "dividendYield": round(yld, 6) if yld is not None and yld > 0 else None,
            "pe": None,
            "pb": None,
            "marketCap": _parse_float(parts[44]),
        }

    out: list[dict] = []
    if fund_rows:
        with ThreadPoolExecutor(max_workers=16) as pool:
            for item in pool.map(resolve, fund_rows):
                if item:
                    out.append(item)
    return out


def get_screener_snapshot(scope: str, refresh: bool = False) -> list[dict]:
    scope = scope if scope in _SCREENER_SCOPES else "a_stock"
    now = time.time()
    with _screener_lock:
        cached = _screener_mem_cache.get(scope)
        if not refresh and cached and now - cached[0] < _SCREENER_TTL:
            return cached[1]
    if not refresh:
        disk = _load_screener_disk(scope)
        if disk:
            with _screener_lock:
                _screener_mem_cache[scope] = disk
            return disk[1]
    if scope == "a_stock":
        rows = _build_screener_a_stock()
    elif scope == "a_fund":
        rows = _build_screener_a_fund()
    elif scope == "hk_stock":
        rows = _build_screener_hk_stock()
    else:
        rows = _build_screener_hk_fund()
    with _screener_lock:
        _screener_mem_cache[scope] = (time.time(), rows)
    if rows:
        _save_screener_disk(scope, rows)
    return rows


def _screener_sort_value(row: dict, sort: str, period: str):
    if sort == "divYield_desc":
        value = row.get("dividendYield")
        return (value is None, -(value or 0.0))
    if sort == "divYield_asc":
        value = row.get("dividendYield")
        return (value is None, value or 0.0)
    if sort == "pe_asc":
        value = row.get("pe")
        return (value is None, value or 0.0)
    if sort == "pe_desc":
        value = row.get("pe")
        return (value is None, -(value or 0.0))
    if sort == "pb_asc":
        value = row.get("pb")
        return (value is None, value or 0.0)
    if sort == "pb_desc":
        value = row.get("pb")
        return (value is None, -(value or 0.0))
    if sort == "mcap_desc":
        value = row.get("marketCap")
        return (value is None, -(value or 0.0))
    if sort == "price_asc":
        value = row.get("price")
        return (value is None, value or 0.0)
    if sort == "price_desc":
        value = row.get("price")
        return (value is None, -(value or 0.0))
    pct = ((row.get("percentiles") or {}).get("windows") or {}).get(period) or {}
    if sort == "divYieldPct_desc":
        value = pct.get("divYield")
        return (value is None, -(value or 0.0))
    if sort == "pePct_asc":
        value = pct.get("pe")
        return (value is None, value or 0.0)
    if sort == "pbPct_asc":
        value = pct.get("pb")
        return (value is None, value or 0.0)
    if sort == "pricePct_asc":
        value = pct.get("price")
        return (value is None, value or 0.0)
    value = row.get("dividendYield")
    return (value is None, -(value or 0.0))


def _screener_presort(row: dict, sort: str):
    if sort == "divYieldPct_desc":
        return _screener_sort_value(row, "divYield_desc", "")
    if sort == "pePct_asc":
        return _screener_sort_value(row, "pe_asc", "")
    if sort == "pbPct_asc":
        return _screener_sort_value(row, "pb_asc", "")
    if sort == "pricePct_asc":
        return _screener_sort_value(row, "price_asc", "")
    return _screener_sort_value(row, sort, "")


def screen_stocks(params: dict | None = None) -> dict:
    """按当前股息率/PE/PB 与历史分位动态筛选，返回结果列表。"""
    params = params or {}
    scope = str(params.get("scope") or "a_stock")
    refresh = str(params.get("refresh") or "").lower() in ("1", "true", "yes")
    period = str(params.get("pct_period") or "5y")
    if period not in ("1y", "3y", "5y", "10y"):
        period = "5y"
    sort = str(params.get("sort") or "divYield_desc")

    def num(name: str) -> float | None:
        return _parse_float(params.get(name))

    yield_min = num("yield_min")
    yield_max = num("yield_max")
    pe_min = num("pe_min")
    pe_max = num("pe_max")
    pb_min = num("pb_min")
    pb_max = num("pb_max")
    mcap_min = num("mcap_min")
    div_pct_min = num("div_pct_min")
    pe_pct_max = num("pe_pct_max")
    pb_pct_max = num("pb_pct_max")
    try:
        limit = min(max(int(params.get("limit") or 30), 1), 100)
    except (TypeError, ValueError):
        limit = 30
    try:
        eval_limit = min(max(int(params.get("eval_limit") or 60), 1), 120)
    except (TypeError, ValueError):
        eval_limit = 60

    scopes = list(_SCREENER_SCOPES) if scope == "all" else [scope if scope in _SCREENER_SCOPES else "a_stock"]
    snapshot: list[dict] = []
    if len(scopes) > 1:
        with ThreadPoolExecutor(max_workers=len(scopes)) as pool:
            parts = list(pool.map(lambda sc: get_screener_snapshot(sc, refresh=refresh), scopes))
        for part in parts:
            snapshot.extend(part)
    else:
        snapshot.extend(get_screener_snapshot(scopes[0], refresh=refresh))

    def pass_snapshot(row: dict) -> bool:
        y = row.get("dividendYield")
        y_pct = y * 100.0 if y is not None else None
        pe = row.get("pe")
        pb = row.get("pb")
        mcap = row.get("marketCap")
        if yield_min is not None and (y_pct is None or y_pct < yield_min):
            return False
        if yield_max is not None and (y_pct is None or y_pct > yield_max):
            return False
        if pe_min is not None and (pe is None or pe < pe_min):
            return False
        if pe_max is not None and (pe is None or pe > pe_max):
            return False
        if pb_min is not None and (pb is None or pb < pb_min):
            return False
        if pb_max is not None and (pb is None or pb > pb_max):
            return False
        if mcap_min is not None and (mcap is None or mcap < mcap_min):
            return False
        return True

    candidates = [dict(row) for row in snapshot if pass_snapshot(row)]
    candidates.sort(key=lambda row: _screener_presort(row, sort))

    pct_sort = sort in ("divYieldPct_desc", "pePct_asc", "pbPct_asc", "pricePct_asc")
    has_pct_filter = any(v is not None for v in (div_pct_min, pe_pct_max, pb_pct_max))
    pool = candidates[:eval_limit] if (has_pct_filter or pct_sort) else candidates[:limit]

    def evaluate(row: dict) -> dict:
        code = row["code"]
        try:
            data = get_stock(code, refresh=False)
        except Exception as exc:  # noqa: BLE001
            row["percentiles"] = None
            row["pctError"] = str(exc)
            return row
        pcts = data.get("percentiles") or {}
        row["percentiles"] = pcts
        row["price"] = data.get("price") if data.get("price") is not None else row.get("price")
        row["dividendYield"] = data.get("ttmYield") if data.get("ttmYield") is not None else row.get("dividendYield")
        row["pe"] = data.get("pe") if data.get("pe") is not None else row.get("pe")
        row["pb"] = data.get("pb") if data.get("pb") is not None else row.get("pb")
        row["name"] = data.get("name") or row.get("name")
        if data.get("isFund"):
            row["isFund"] = True
            row["type"] = data.get("fundType") or row.get("type")
        return row

    evaluated: list[dict] = []
    if pool:
        with ThreadPoolExecutor(max_workers=8) as ex:
            evaluated = list(ex.map(evaluate, pool))

    def pass_pct(row: dict) -> bool:
        if not (has_pct_filter or pct_sort):
            return True
        pcts = row.get("percentiles") or {}
        win = (pcts.get("windows") or {}).get(period) or {}
        if div_pct_min is not None:
            value = win.get("divYield")
            if value is None or value < div_pct_min:
                return False
        if pe_pct_max is not None:
            value = win.get("pe")
            if value is None or value > pe_pct_max:
                return False
        if pb_pct_max is not None:
            value = win.get("pb")
            if value is None or value > pb_pct_max:
                return False
        return True

    results = [row for row in evaluated if pass_pct(row)]
    results.sort(key=lambda row: _screener_sort_value(row, sort, period))
    items = results[:limit]

    return {
        "scope": scope,
        "pctPeriod": period,
        "sort": sort,
        "snapshotCount": len(snapshot),
        "candidateCount": len(candidates),
        "evaluatedCount": len(evaluated),
        "matchedCount": len(results),
        "limit": limit,
        "evalLimit": eval_limit,
        "asOf": now_cn().strftime("%Y-%m-%d %H:%M"),
        "items": items,
    }
