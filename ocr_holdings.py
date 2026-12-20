# -*- coding: utf-8 -*-
"""持仓截图识别：RapidOCR 文字识别 + 股票名称/代码匹配 + 持股数解析。"""

from __future__ import annotations

import difflib
import io
import re
import threading
import time
import unicodedata

from PIL import Image, ImageOps

import market

_engine = None
_engine_lock = threading.Lock()
_ocr_lock = threading.Lock()

_HEADER_WORDS = (
    "持仓", "市值", "成本", "现价", "盈亏", "可用", "总资产", "总市值", "交易", "记录",
    "详情", "名称", "股票", "资产", "仓位", "今日", "累计", "参考", "摊薄", "浮动", "实际",
    "数量", "市价", "金额", "比例", "收益", "股息", "分红", "账户", "冻结", "股份", "港股",
    "美股", "沪股", "深股", "北向", "南向", "买入", "卖出", "现量", "涨跌", "开盘", "最高",
    "最低", "均价", "余额", "招商", "证券", "我的", "登录", "刷新", "设置", "搜索", "自选",
)

_HK_HINT_RE = re.compile(r"HK\$|HK＄|港币|港元|HKD|港股|港股通|香港", re.IGNORECASE)


def _get_engine():
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                from rapidocr_onnxruntime import RapidOCR

                _engine = RapidOCR()
    return _engine


def warm_up() -> None:
    try:
        _get_engine()
    except Exception:  # noqa: BLE001 - 识别组件不可用时由接口返回友好提示
        pass


# ---------------------------------------------------------------------------
# 名称匹配索引
# ---------------------------------------------------------------------------


def _strip_punct(text: str) -> str:
    return re.sub(r"[\s\u3000·•.,，、/\\|:：;；()（）\[\]【】\-_*]+", "", text)


def _name_keys(name: str, is_hk: bool) -> set[str]:
    base = _strip_punct(unicodedata.normalize("NFKC", name or "").upper())
    keys = {base}
    if is_hk:
        for variant in (re.sub(r"(?:SW|W|R|S)$", "", base), re.sub(r"(?:SW|W|R|S)$", "", base)):
            if len(variant) >= 2:
                keys.add(variant)
    else:
        stripped = re.sub(r"^\*?ST", "", base)
        if len(stripped) >= 2:
            keys.add(stripped)
    keys.discard("")
    return keys


class UniverseIndex:
    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.by_code: dict[str, dict] = {}
        self.by_key: dict[str, list[dict]] = {}
        self.by_len: dict[int, list[str]] = {}
        for row in rows:
            self.by_code[row["code"]] = row
            for key in _name_keys(row["name"], row.get("market") == "HK"):
                bucket = self.by_key.setdefault(key, [])
                if row not in bucket:
                    bucket.append(row)
        for key in self.by_key:
            self.by_len.setdefault(len(key), []).append(key)
        self._fuzzy_keys = sorted(self.by_key.keys(), key=len, reverse=True)


def _line_key(text: str) -> str:
    norm = unicodedata.normalize("NFKC", text or "").upper()
    return _strip_punct(norm)


def _match_key(index: UniverseIndex, key: str) -> list[dict]:
    """把 OCR 的一行文字匹配为股票候选（精确 / 包含 / 模糊）。"""
    if not key:
        return []
    if key in index.by_key:
        return index.by_key[key]
    compact = re.sub(r"^\d{1,2}(?=[^\d])", "", key)
    if compact and compact in index.by_key:
        return index.by_key[compact]

    # 行内包含股票名称（如名称和数字被识别到同一行）
    for candidate_key in index._fuzzy_keys:
        if len(candidate_key) < 2 or len(candidate_key) > len(key):
            continue
        if candidate_key in key:
            leftover = key.replace(candidate_key, "", 1)
            if len(leftover) <= 12 and (leftover.isdigit() or len(leftover) <= 2):
                return index.by_key[candidate_key]

    # 模糊匹配：容忍 OCR 的个别错字
    if not (3 <= len(key) <= 9) or re.search(r"\d", key):
        return []
    if any(word in key for word in _HEADER_WORDS):
        return []
    best_score = 0.0
    best_keys: list[str] = []
    for length in range(max(2, len(key) - 1), len(key) + 2):
        for candidate_key in index.by_len.get(length, ()):
            if len(candidate_key) < 3:
                continue
            matcher = difflib.SequenceMatcher(None, key, candidate_key)
            if matcher.quick_ratio() < 0.72:
                continue
            score = matcher.ratio()
            if score > best_score + 1e-9:
                best_score = score
                best_keys = [candidate_key]
            elif abs(score - best_score) < 1e-9:
                best_keys.append(candidate_key)
    if best_score >= 0.74 and best_keys:
        merged: list[dict] = []
        for candidate_key in best_keys:
            for row in index.by_key[candidate_key]:
                if row not in merged:
                    merged.append(row)
        return merged
    return []


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------


def _prepare_image(image_bytes: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(image_bytes))
    image = ImageOps.exif_transpose(image)
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    else:
        image = image.convert("RGB")
    width, height = image.size
    if width < 720:
        scale = 720 / float(width)
        image = image.resize((int(width * scale), int(height * scale)), Image.LANCZOS)
    elif max(width, height) > 3200:
        scale = 3200 / float(max(width, height))
        image = image.resize((int(width * scale), int(height * scale)), Image.LANCZOS)
    return image


def ocr_lines(image_bytes: bytes) -> tuple[list[dict], tuple[int, int]]:
    image = _prepare_image(image_bytes)
    import numpy as np

    array = np.array(image)
    engine = _get_engine()
    with _ocr_lock:
        result, _elapse = engine(array)
    lines: list[dict] = []
    for item in result or []:
        try:
            box, text, score = item[0], str(item[1]).strip(), float(item[2])
        except (IndexError, TypeError, ValueError):
            continue
        if not text:
            continue
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        left, right = min(xs), max(xs)
        top, bottom = min(ys), max(ys)
        lines.append(
            {
                "text": text,
                "score": round(score, 4),
                "x": round(left, 1),
                "y": round(top, 1),
                "x2": round(right, 1),
                "y2": round(bottom, 1),
                "w": round(right - left, 1),
                "h": round(bottom - top, 1),
            }
        )
    lines.sort(key=lambda item: (item["y"], item["x"]))
    return lines, image.size


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def _normalize_numeric_text(text: str) -> str:
    norm = unicodedata.normalize("NFKC", text or "").upper()
    norm = norm.replace("，", ",").replace("。", ".").replace("·", ".").replace("•", ".")
    norm = norm.replace("／", "/").replace("％", "%").replace("−", "-").replace("–", "-").replace("—", "-")
    norm = re.sub(r"[\s\u3000]+", "", norm)
    return norm


def _code_from_line(line: dict, index: UniverseIndex) -> dict | None:
    raw = _normalize_numeric_text(line["text"])
    compact = re.sub(r"[\s\u3000]+", "", raw)
    patterns = [
        r"^(?:(?:SH|SZ|BJ|HK))?(\d{5,6})(?:\.(?:SH|SZ|BJ|HK))?$",
        r"^(?:(?:SH|SZ|BJ|HK))?(\d{6}|\d{5})(?:\.(?:SH|SZ|BJ|HK))?([^\d.,%+\-/].*)$",
    ]
    for pattern in patterns:
        match = re.match(pattern, compact)
        if not match:
            continue
        code = match.group(1)
        if code in index.by_code:
            return index.by_code[code]
    return None


def _choose_candidate(
    candidates: list[dict], hk_hint: bool
) -> tuple[dict | None, bool, list[dict]]:
    if not candidates:
        return None, False, []
    unique: list[dict] = []
    seen: set[str] = set()
    for row in candidates:
        key = f"{row['market']}:{row['code']}"
        if key not in seen:
            seen.add(key)
            unique.append(row)
    alternatives = [{"code": r["code"], "name": r["name"], "market": r["market"]} for r in unique]
    if len(unique) == 1:
        return unique[0], False, alternatives
    hk_rows = [r for r in unique if r["market"] == "HK"]
    a_rows = [r for r in unique if r["market"] != "HK"]
    if hk_hint and hk_rows:
        return hk_rows[0], True, alternatives
    if a_rows:
        return a_rows[0], True, alternatives
    return unique[0], True, alternatives


def detect_anchors(lines: list[dict], index: UniverseIndex, hk_hint: bool) -> list[dict]:
    anchors: list[dict] = []
    for line in lines:
        code_row = _code_from_line(line, index)
        if code_row is not None:
            anchors.append(
                {
                    "code": code_row["code"],
                    "name": code_row["name"],
                    "market": code_row["market"],
                    "match_type": "code",
                    "match_score": 1.0,
                    "ambiguous": False,
                    "alternatives": [{"code": code_row["code"], "name": code_row["name"], "market": code_row["market"]}],
                    "top": line["y"],
                    "bottom": line["y2"],
                    "height": line["h"],
                    "raw_name": line["text"],
                }
            )
            continue
        key = _line_key(line["text"])
        if len(key) < 2 or len(key) > 24:
            continue
        if any(ch.isdigit() for ch in key) and not re.search(r"[\u4e00-\u9fff]", key):
            continue
        matched = _match_key(index, key)
        if not matched:
            continue
        row, ambiguous, alternatives = _choose_candidate(matched, hk_hint)
        if row is None:
            continue
        exact_keys = _name_keys(row["name"], row["market"] == "HK")
        exact = key in exact_keys
        match_type = "exact" if exact else "fuzzy"
        score = 1.0
        if not exact:
            best = 0.0
            for candidate_row in matched:
                for candidate_key in _name_keys(candidate_row["name"], candidate_row["market"] == "HK"):
                    best = max(best, difflib.SequenceMatcher(None, key, candidate_key).ratio())
            score = round(best, 3)
        ambiguity_note = ""
        if ambiguous:
            if row["market"] == "HK":
                ambiguity_note = "A/H 同名股票，已按港股匹配，请确认市场"
            else:
                ambiguity_note = "A/H 同名股票，已按 A 股匹配，可切换为港股"
        anchors.append(
            {
                "code": row["code"],
                "name": row["name"],
                "market": row["market"],
                "match_type": match_type,
                "match_score": score,
                "ambiguous": ambiguous,
                "ambiguity_note": ambiguity_note,
                "alternatives": alternatives,
                "top": line["y"],
                "bottom": line["y2"],
                "height": line["h"],
                "raw_name": line["text"],
            }
        )

    anchors.sort(key=lambda item: item["top"])
    # 同一条持仓里名称与代码常分两行显示：合并相邻的同一股票锚点
    merged: list[dict] = []
    for anchor in anchors:
        if merged:
            prev = merged[-1]
            close_y = abs(anchor["top"] - prev["top"]) <= max(76.0, prev["height"] * 2.1)
            if prev["code"] == anchor["code"] and close_y:
                if anchor.get("match_type") == "code" and prev.get("match_type") != "code":
                    prev["match_type"] = "code"
                    prev["match_score"] = 1.0
                prev["top"] = min(prev["top"], anchor["top"])
                prev["bottom"] = max(prev["bottom"], anchor["bottom"])
                prev["height"] = max(prev["height"], anchor["height"])
                continue
        merged.append(dict(anchor))

    # 去掉同一股票重复出现的行（例如上方自选列表也有该股票）
    unique: list[dict] = []
    seen: dict[str, int] = {}
    for anchor in merged:
        code = anchor["code"]
        if code in seen:
            # 若前一条因名称匹配但当前有代码/更明确，则替换
            idx = seen[code]
            if unique[idx]["match_type"] != "code" and anchor["match_type"] == "code":
                unique[idx] = anchor
            continue
        seen[code] = len(unique)
        unique.append(anchor)
    unique.sort(key=lambda item: item["top"])
    return unique


def _extract_row(
    anchor: dict,
    band_lines: list[dict],
    quote: dict | None,
    index: UniverseIndex,
) -> dict:
    shares_candidates: list[dict] = []
    decimals: list[dict] = []
    signed_amounts: list[dict] = []
    price_pairs: list[tuple[float, float, float]] = []
    pair_re = re.compile(r"(?<![\d.])([+\-]?\d[\d,]*(?:\.\d+)?)/([+\-]?\d[\d,]*(?:\.\d+)?)(?![\d.])")
    token_re = re.compile(r"([+\-]?)(\d[\d,]*(?:\.\d+)?)(%?)")

    for line in band_lines:
        text = _normalize_numeric_text(line["text"])
        if not text:
            continue
        working = text
        # 1) 斜杠组合：持仓/可用、成本/现价
        for match in pair_re.finditer(text):
            raw_a, raw_b = match.group(1), match.group(2)
            try:
                val_a = float(raw_a.replace(",", ""))
                val_b = float(raw_b.replace(",", ""))
            except ValueError:
                continue
            int_a = "." not in raw_a and "," not in raw_a
            int_b = "." not in raw_b and "," not in raw_b
            if int_a and int_b:
                if 10 <= val_a <= 50_000_000 and 10 <= val_b <= 50_000_000:
                    if not (1990 <= val_a <= 2100 and 1 <= val_b <= 12 and text.count("/") >= 2):
                        shares_candidates.append(
                            {
                                "value": int(round(val_a)),
                                "source": "pair",
                                "x": line["x"],
                                "y": line["y"],
                                "same": val_a == val_b,
                                "has_comma": "," in raw_a,
                                "unit": False,
                            }
                        )
            else:
                if 0.05 <= val_a <= 500_000 and 0.05 <= val_b <= 500_000:
                    price_pairs.append((val_a, val_b, line["x"]))
        working = pair_re.sub(" ", working)
        working = re.sub(r"[+\-]?\d[\d,]*(?:\.\d+)?\s*%", " ", working)

        # 2) 其余数字
        for match in token_re.finditer(working):
            sign, raw_num, _pct = match.group(1), match.group(2), match.group(3)
            try:
                value = float(raw_num.replace(",", ""))
            except ValueError:
                continue
            if value <= 0:
                continue
            has_decimal = "." in raw_num
            has_comma = "," in raw_num
            after = working[match.end(): match.end() + 2]
            if sign in ("+", "-"):
                signed_amounts.append(
                    {
                        "value": value if sign == "+" else -value,
                        "has_decimal": has_decimal,
                        "has_comma": has_comma,
                        "raw": raw_num,
                    }
                )
                continue
            if has_decimal:
                decimals.append(
                    {
                        "value": value,
                        "has_comma": has_comma,
                        "x": line["x"],
                        "y": line["y"],
                        "raw": raw_num,
                    }
                )
            else:
                if 1 <= value <= 50_000_000:
                    unit_bonus = after.startswith("股")
                    shares_candidates.append(
                        {
                            "value": int(round(value)),
                            "source": "token",
                            "x": line["x"],
                            "y": line["y"],
                            "same": False,
                            "has_comma": has_comma,
                            "unit": unit_bonus,
                        }
                    )
                if has_comma and value >= 1000:
                    decimals.append(
                        {
                            "value": value,
                            "has_comma": True,
                            "x": line["x"],
                            "y": line["y"],
                            "raw": raw_num,
                        }
                    )

    quote_price = (quote or {}).get("price")
    mv_candidates = [item["value"] for item in decimals if item["value"] >= 50]
    market_value = max(mv_candidates) if mv_candidates else None

    # 按数值合并持股候选，保留最高权重信息
    grouped: dict[int, dict] = {}
    for cand in shares_candidates:
        value = cand["value"]
        entry = grouped.get(value)
        if entry is None:
            entry = {
                "value": value,
                "count": 0,
                "pair": False,
                "same": False,
                "unit": False,
                "token": False,
                "has_comma": False,
            }
            grouped[value] = entry
        entry["count"] += 1
        entry["pair"] = entry["pair"] or cand["source"] == "pair"
        entry["same"] = entry["same"] or bool(cand.get("same"))
        entry["unit"] = entry["unit"] or bool(cand.get("unit"))
        entry["token"] = entry["token"] or cand["source"] == "token"
        entry["has_comma"] = entry["has_comma"] or bool(cand.get("has_comma"))

    scored: list[tuple[float, int]] = []
    for value, info in grouped.items():
        score = 0.0
        if info["pair"]:
            score += 72
            if info["same"]:
                score += 14
        if info["token"]:
            score += 26
            if info["has_comma"]:
                score -= 34
        if info["unit"]:
            score += 28
        if info["count"] >= 2:
            score += 12
        if value % 100 == 0:
            score += 10
        if 100 <= value <= 2_000_000:
            score += 8
        if 1900 <= value <= 2100:
            score -= 36
        if market_value and value == int(market_value):
            score -= 18
        if market_value and quote_price and quote_price > 0:
            implied = market_value / value
            ratio = implied / quote_price
            if 0.75 <= ratio <= 1.35:
                score += 88
                if 0.98 <= ratio <= 1.02:
                    score += 22
            elif 0.5 <= ratio <= 2.2:
                score += 30
            else:
                score -= 25
        scored.append((score, value))
    scored.sort(key=lambda item: (-item[0], -len(str(item[1]))))

    shares: int | None = None
    shares_source = "none"
    review_reasons: list[str] = []
    if scored:
        top_score, top_value = scored[0]
        shares = top_value
        info = grouped[top_value]
        if info["pair"]:
            shares_source = "pair"
        elif info["unit"]:
            shares_source = "unit"
        elif top_score >= 45:
            shares_source = "token"
        else:
            shares_source = "weak"
            review_reasons.append("持股数量建议核对")
        if len(scored) > 1 and top_score - scored[1][0] < 16 and scored[1][1] != top_value:
            if not info["pair"] and not info["unit"]:
                review_reasons.append("持股数量存在多个候选")
    elif market_value and quote_price and quote_price > 0:
        estimate = market_value / quote_price
        nearest_int = int(round(estimate))
        if nearest_int > 0 and abs(estimate - nearest_int) / nearest_int < 0.04:
            shares = nearest_int
            shares_source = "inferred"
            review_reasons.append("持股数量由市值与现价推算，请核对")
        else:
            for lot in (100, 500, 1000):
                nearest = int(round(estimate / lot)) * lot
                if nearest > 0 and abs(estimate - nearest) / nearest < 0.06:
                    shares = nearest
                    shares_source = "inferred"
                    review_reasons.append("持股数量由市值与现价推算，请核对")
                    break
    if shares is None:
        shares_source = "none"
        review_reasons.append("未识别到持股数量，请补充")

    # 成本价：优先使用 成本/现价 斜杠组合，其次 盈亏 反推，再其次剩余小数
    cost: float | None = None
    effective_price = (market_value / shares) if (market_value and shares) else quote_price
    if price_pairs and effective_price and shares:
        best_pair = None
        for val_a, val_b, _x in price_pairs:
            err_a = abs(val_a - effective_price) / effective_price
            err_b = abs(val_b - effective_price) / effective_price
            if min(err_a, err_b) <= 0.025 and max(err_a, err_b) > 0.0005:
                other = val_b if err_a < err_b else val_a
                if 0.01 <= other <= 1_000_000:
                    best_pair = other
                    break
        cost = best_pair
    if cost is None and shares and effective_price and signed_amounts:
        amounts = [item for item in signed_amounts if item["has_comma"] or abs(item["value"]) >= 20]
        if amounts:
            pl = max(amounts, key=lambda item: abs(item["value"]))["value"]
            candidate = effective_price - pl / shares
            if 0.01 <= candidate <= max(effective_price * 3, 10) and abs(candidate - effective_price) > 0.001:
                cost = candidate
    if cost is None and effective_price:
        leftovers: list[float] = []
        for item in decimals:
            value = item["value"]
            if market_value and abs(value - market_value) < 0.01:
                continue
            if abs(value - effective_price) / effective_price <= 0.015:
                continue
            if 0.05 <= value <= 50_000 and 0.05 <= value / effective_price <= 3:
                leftovers.append(value)
        if len(leftovers) == 1:
            cost = leftovers[0]
    if cost is not None:
        cost = round(cost, 4)

    # 汇总复核提示
    if anchor["match_type"] == "fuzzy":
        review_reasons.insert(0, "股票名称由模糊匹配识别，请核对")
    if anchor.get("ambiguous"):
        review_reasons.insert(
            0,
            anchor.get("ambiguity_note") or "同名股票同时存在于 A 股与港股，请确认市场",
        )
    if not quote:
        review_reasons.append("未获取到该股票实时行情，持股数请核对") if shares_source not in ("pair", "unit") else None

    confidence = "high" if not review_reasons else "review"
    row = index.by_code.get(anchor["code"], {})
    return {
        "code": anchor["code"],
        "name": row.get("name") or anchor["name"],
        "market": row.get("market") or anchor["market"],
        "currency": "HKD" if (row.get("market") or anchor["market"]) == "HK" else "CNY",
        "shares": shares,
        "cost": cost,
        "confidence": confidence,
        "review_reasons": review_reasons,
        "shares_source": shares_source,
        "match_type": anchor["match_type"],
        "match_score": anchor["match_score"],
        "raw_name": anchor.get("raw_name"),
        "alternatives": anchor.get("alternatives") or [],
        "raw_text": " | ".join(item["text"] for item in band_lines),
    }


def parse_holdings(lines: list[dict], image_size: tuple[int, int], universe: list[dict] | None = None) -> list[dict]:
    rows_universe = universe if universe is not None else market.get_universe()
    index = UniverseIndex(rows_universe)
    hk_hint = any(_HK_HINT_RE.search(line["text"] or "") for line in lines)
    anchors = detect_anchors(lines, index, hk_hint)
    if not anchors:
        return []
    image_w, image_h = image_size
    del image_w
    top_gaps = [anchors[i + 1]["top"] - anchors[i]["top"] for i in range(len(anchors) - 1) if anchors[i + 1]["top"] - anchors[i]["top"] > 20]
    median_gap = sorted(top_gaps)[len(top_gaps) // 2] if top_gaps else max(120.0, anchors[0]["height"] * 4.2)

    bands: list[list[dict]] = []
    for i, anchor in enumerate(anchors):
        band_top = anchor["top"] - max(14.0, anchor["height"] * 0.8)
        if i + 1 < len(anchors):
            band_bottom = anchors[i + 1]["top"] - max(12.0, anchors[i + 1]["height"] * 0.75)
        else:
            band_bottom = anchor["top"] + max(median_gap * 1.12, anchor["height"] * 5.0)
        band_bottom = min(band_bottom, image_h + 10.0)
        band_bottom = max(band_bottom, band_top + anchor["height"] * 2.2)
        band_lines = []
        for line in lines:
            center_y = (line["y"] + line["y2"]) / 2.0
            if band_top <= center_y <= band_bottom:
                band_lines.append(line)
        band_lines.sort(key=lambda item: (item["y"], item["x"]))
        bands.append(band_lines)

    quotes = market.fetch_quotes([anchor["code"] for anchor in anchors])
    results: list[dict] = []
    seen_codes: set[str] = set()
    for anchor, band_lines in zip(anchors, bands):
        if anchor["code"] in seen_codes:
            continue
        seen_codes.add(anchor["code"])
        results.append(_extract_row(anchor, band_lines, quotes.get(anchor["code"]), index))
    return results


def recognize_holdings(image_bytes: bytes) -> dict:
    started = time.time()
    lines, image_size = ocr_lines(image_bytes)
    universe = market.get_universe()
    rows = parse_holdings(lines, image_size, universe)
    raw_text = "\n".join(line["text"] for line in lines)
    return {
        "rows": rows,
        "raw_text": raw_text,
        "lines_count": len(lines),
        "image": {"width": image_size[0], "height": image_size[1]},
        "elapsedMs": int((time.time() - started) * 1000),
    }
