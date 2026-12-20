'use strict';

/* ============================================================
   股息簿 · 前端应用
   ============================================================ */

const STORE_HOLDINGS = 'dividend_holdings_v1';
const STORE_TAX = 'dividend_tax_v1';
const STORE_WALLETS = 'dividend_wallets_v1';
const STORE_UNIVERSE = 'dividend_universe_v2';

const DEFAULT_TAX = { a: 0.10, hk: 0.20 };
const TAX_OPTIONS = {
  a: [
    { value: 0, label: '持股超过 1 年', short: '超过1年', rateText: '0%', desc: '股息红利所得暂免征收个人所得税（卖出时按先进先出计算持股期限）' },
    { value: 0.10, label: '持股 1 个月至 1 年', short: '1个月-1年', rateText: '10%', desc: '减按 50% 计入应纳税所得额，适用 20% 税率，实际税负 10%' },
    { value: 0.20, label: '持股 1 个月以内', short: '1个月以内', rateText: '20%', desc: '全额计入应纳税所得额，适用 20% 税率' },
  ],
  hk: [
    { value: 0.20, label: '港股通', short: '港股通', rateText: '20%', desc: '内地个人投资者通过港股通取得股息红利，按 20% 代扣个人所得税' },
    { value: 0, label: '香港券商直接持有', short: '直接持有', rateText: '0%', desc: '香港不代扣股息税；内地税务居民的境外所得申报请以当地税务机关口径为准' },
  ],
};

const PALETTE = ['#2c6a53', '#d3a24a', '#c56b4d', '#4f7c8a', '#8a9a5b', '#7b6b9d', '#b48962', '#5f8474'];
const MARKET_LABEL = { SH: '沪市', SZ: '深市', BJ: '北交所', HK: '港股' };
const MARKET_SHORT = { SH: '沪', SZ: '深', BJ: '京', HK: '港' };
const DEMO_HOLDINGS = [
  { code: '600519', shares: 100, cost: 1420 },
  { code: '600036', shares: 2000, cost: 35.2 },
  { code: '000651', shares: 600, cost: 33.8 },
  { code: '00700', shares: 200, cost: 310.5 },
  { code: '00005', shares: 400, cost: 105.2 },
  { code: '00941', shares: 400, cost: 72.3 },
];

const state = {
  wallets: [],
  activeWalletId: 'all',
  lastWalletId: '',
  stocks: {},
  universe: [],
  universeMap: new Map(),
  universeReady: false,
  universeLoading: false,
  universeError: '',
  meta: null,
  metaError: '',
  expanded: new Set(),
  refreshing: false,
  modal: null,
  ocr: null,
  manualAdded: [],
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/* ============ 基础工具 ============ */
function esc(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function normText(value) {
  return String(value == null ? '' : value).normalize('NFKC').toUpperCase().replace(/\s+/g, '');
}

function marketOf(code) {
  if (/^\d{5}$/.test(code)) return 'HK';
  if (code.startsWith('6')) return 'SH';
  if (code.startsWith('4') || code.startsWith('8') || code.startsWith('92')) return 'BJ';
  return 'SZ';
}

function isHkCode(code) { return /^\d{5}$/.test(code); }
function curOf(market) { return market === 'HK' ? 'HKD' : 'CNY'; }
function symOf(currency) { return currency === 'HKD' ? 'HK$ ' : '¥ '; }

function fmtNum(value, digits = 2) {
  const n = Number(value);
  if (value == null || !Number.isFinite(n)) return '—';
  return n.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function fmtMoney(value, currency = 'CNY', digits = 2) {
  const n = Number(value);
  if (value == null || !Number.isFinite(n)) return '—';
  return (currency === 'HKD' ? 'HK$ ' : '¥ ') + fmtNum(n, digits);
}
function fmtPrice(value, currency = 'CNY') {
  return fmtMoney(value, currency, currency === 'HKD' ? 3 : 2);
}
function fmtDps(value, currency = 'CNY') {
  const n = Number(value);
  if (value == null || !Number.isFinite(n)) return '—';
  return symOf(currency) + fmtNum(n, 3);
}
function fmtCost(value, currency = 'CNY') {
  const n = Number(value);
  if (value == null || !Number.isFinite(n) || n <= 0) return '';
  return symOf(currency) + fmtNum(n, currency === 'HKD' ? 3 : 2);
}
function fmtPct(value, digits = 2) {
  const n = Number(value);
  if (value == null || !Number.isFinite(n)) return '—';
  return `${n.toFixed(digits)}%`;
}
function fmtMarketValue(value, currency = 'CNY') {
  const n = Number(value);
  if (value == null || !Number.isFinite(n)) return '—';
  const sym = currency === 'HKD' ? 'HK$ ' : '¥ ';
  if (Math.abs(n) >= 10000) return `${sym}${(n / 10000).toFixed(2)} 万`;
  return sym + fmtNum(n, 2);
}
function fmtCompact(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  if (Math.abs(n) >= 1e8) return `¥ ${(n / 1e8).toFixed(2)} 亿`;
  if (Math.abs(n) >= 1e4) return `¥ ${(n / 1e4).toFixed(2)} 万`;
  return `¥ ${fmtNum(n, 0)}`;
}
function fmtAxis(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n <= 0) return '0';
  if (n >= 1e8) return `${(n / 1e8).toFixed(1)}亿`;
  if (n >= 1e4) return `${(n / 1e4).toFixed(n >= 1e5 ? 0 : 1)}万`;
  return Math.round(n).toLocaleString('zh-CN');
}
function marketBadge(market, short = false) {
  const cls = market === 'HK' ? ' m-hk' : (market === 'BJ' ? ' m-bj' : '');
  return `<span class="market-badge${cls}" title="${esc(MARKET_LABEL[market] || market)}">${esc(short ? (MARKET_SHORT[market] || market) : (MARKET_LABEL[market] || market))}</span>`;
}
function taxOption(type, value) {
  return TAX_OPTIONS[type].find((opt) => Math.abs(opt.value - Number(value)) < 1e-9) || TAX_OPTIONS[type][0];
}
function taxSummaryTextFor(tax) {
  const a = taxOption('a', tax.a);
  const hk = taxOption('hk', tax.hk);
  const hkText = hk.label === '港股通' ? '港股通' : `港股${hk.short}`;
  return `A股 ${a.short} ${a.rateText} · ${hkText} ${hk.rateText}`;
}
function taxSummaryText() {
  const active = activeWallet();
  if (active) return taxSummaryTextFor(active.tax);
  if (!state.wallets.length) return taxSummaryTextFor(DEFAULT_TAX);
  const first = taxSummaryTextFor(state.wallets[0].tax);
  const same = state.wallets.every((w) => taxSummaryTextFor(w.tax) === first);
  return same ? first : `各账户分别计税（${state.wallets.length} 个账户）`;
}

/* ============ 账户（多钱包） ============ */
function genWalletId() {
  return `w_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
}
function walletById(id) {
  return state.wallets.find((w) => w.id === id) || null;
}
function activeWallet() {
  return state.activeWalletId === 'all' ? null : walletById(state.activeWalletId);
}
function targetWallet() {
  const active = activeWallet();
  if (active) return active;
  return walletById(state.lastWalletId) || state.wallets[0] || null;
}
function viewHoldings() {
  if (state.activeWalletId === 'all') {
    return state.wallets.flatMap((wallet) => wallet.holdings.map((holding) => ({ wallet, holding })));
  }
  const wallet = activeWallet();
  return wallet ? wallet.holdings.map((holding) => ({ wallet, holding })) : [];
}
function allWalletCodes() {
  const codes = [];
  state.wallets.forEach((wallet) => wallet.holdings.forEach((h) => codes.push(h.code)));
  return Array.from(new Set(codes));
}
function normalizeHoldings(raw) {
  if (!Array.isArray(raw)) return [];
  const seen = new Set();
  const out = [];
  raw.forEach((item) => {
    if (!item) return;
    const code = String(item.code || '');
    if (!/^\d{5,6}$/.test(code) || seen.has(code)) return;
    const shares = Math.round(Number(item.shares));
    if (!Number.isFinite(shares) || shares <= 0) return;
    seen.add(code);
    out.push({ code, shares, cost: Number(item.cost) > 0 ? Number(item.cost) : null });
  });
  return out;
}
function normalizeTax(raw, fallback = DEFAULT_TAX) {
  const base = fallback || DEFAULT_TAX;
  const a = Number(raw && raw.a);
  const hk = Number(raw && raw.hk);
  return {
    a: TAX_OPTIONS.a.some((opt) => Math.abs(opt.value - a) < 1e-9) ? a : base.a,
    hk: TAX_OPTIONS.hk.some((opt) => Math.abs(opt.value - hk) < 1e-9) ? hk : base.hk,
  };
}
function universeLookup(code) {
  return state.universeMap.get(code) || null;
}
function stockNameFallback(code) {
  const entry = state.stocks[code];
  if (entry && entry.status === 'ok') return entry.data.name;
  const uni = universeLookup(code);
  if (uni) return uni.name;
  return code;
}

/* ============ 本地存储 ============ */
function loadLocal() {
  state.wallets = [];
  state.activeWalletId = 'all';
  state.lastWalletId = '';
  let loaded = false;
  try {
    const raw = JSON.parse(localStorage.getItem(STORE_WALLETS) || 'null');
    if (raw && Array.isArray(raw.wallets) && raw.wallets.length) {
      const seen = new Set();
      raw.wallets.forEach((item) => {
        if (!item) return;
        let id = String(item.id || '');
        if (!id || seen.has(id)) id = genWalletId();
        seen.add(id);
        const name = String(item.name || '').trim().slice(0, 24) || `账户 ${state.wallets.length + 1}`;
        state.wallets.push({
          id,
          name,
          holdings: normalizeHoldings(item.holdings),
          tax: normalizeTax(item.tax),
        });
      });
      if (state.wallets.length) {
        loaded = true;
        const activeId = String(raw.activeId || '');
        state.activeWalletId = activeId === 'all' || state.wallets.some((w) => w.id === activeId) ? activeId : 'all';
      }
    }
  } catch (err) { /* 回退到旧版数据 */ }
  if (!loaded) {
    // 兼容旧版单钱包数据：迁入默认账户，旧键保留不删除
    let holdings = [];
    try { holdings = normalizeHoldings(JSON.parse(localStorage.getItem(STORE_HOLDINGS) || '[]')); } catch (err) { holdings = []; }
    let tax = { ...DEFAULT_TAX };
    try {
      const legacyTax = JSON.parse(localStorage.getItem(STORE_TAX) || 'null');
      if (legacyTax) tax = normalizeTax(legacyTax);
    } catch (err) { /* 使用默认税率 */ }
    state.wallets = [{ id: 'w_default', name: '默认账户', holdings, tax }];
    state.activeWalletId = 'all';
    saveWallets();
  }
}
function saveWallets() {
  try {
    localStorage.setItem(STORE_WALLETS, JSON.stringify({
      version: 1,
      activeId: state.activeWalletId,
      wallets: state.wallets,
    }));
  } catch (err) { /* ignore */ }
}
function readUniverseCache() {
  try {
    const cached = JSON.parse(localStorage.getItem(STORE_UNIVERSE) || 'null');
    if (cached && Array.isArray(cached.list) && cached.list.length > 1000) return cached;
  } catch (err) { /* ignore */ }
  return null;
}
function saveUniverseCache(list) {
  try {
    localStorage.setItem(STORE_UNIVERSE, JSON.stringify({ date: new Date().toISOString().slice(0, 10), list }));
  } catch (err) { /* 超出存储配额时忽略，仅本次会话生效 */ }
}

/* ============ API ============ */
async function api(url, options) {
  let res;
  try {
    res = await fetch(url, options);
  } catch (err) {
    throw new Error('无法连接本地服务，请确认服务已启动');
  }
  let payload = null;
  try { payload = await res.json(); } catch (err) { /* ignore */ }
  if (!payload || payload.ok !== true) {
    const message = (payload && payload.error && payload.error.message) || `请求失败（${res.status}）`;
    throw new Error(message);
  }
  return payload.data;
}

function toast(message, type = '') {
  const root = $('#toastRoot');
  if (!root) return;
  const el = document.createElement('div');
  el.className = `toast${type ? ' ' + type : ''}`;
  const icon = type === 'error' ? 'i-alert' : 'i-check';
  el.innerHTML = `<svg class="icon"><use href="#${icon}"></use></svg><span>${esc(message)}</span>`;
  root.appendChild(el);
  requestAnimationFrame(() => el.classList.add('show'));
  setTimeout(() => {
    el.classList.remove('show');
    setTimeout(() => el.remove(), 260);
  }, 3200);
}

/* ============ 数据加载 ============ */
async function loadMeta(refresh = false) {
  try {
    const data = await api(`/api/meta${refresh ? '?refresh=1' : ''}`);
    state.meta = data;
    state.metaError = '';
  } catch (err) {
    state.metaError = err.message;
  }
  renderHeader();
}

async function loadUniverse() {
  const cached = readUniverseCache();
  const today = new Date().toISOString().slice(0, 10);
  if (cached && cached.list.length) {
    applyUniverse(cached.list);
    if (cached.date === today) return;
  }
  if (state.universeLoading) return;
  state.universeLoading = true;
  state.universeError = '';
  try {
    const data = await api('/api/universe');
    applyUniverse(data.list || []);
    saveUniverseCache(data.list || []);
  } catch (err) {
    if (!state.universe.length) {
      state.universeError = err.message;
      toast(`股票列表加载失败：${err.message}`, 'error');
    }
  } finally {
    state.universeLoading = false;
  }
}

function applyUniverse(list) {
  state.universe = list;
  state.universeMap = new Map(list.map((item) => [item.code, item]));
  state.universeReady = list.length > 0;
  renderHeader();
  refreshOpenPicker();
}

function refreshOpenPicker() {
  // 若当前正打开着选择器菜单，列表到位后重新计算候选
  const active = document.activeElement;
  if (active && active.classList && active.classList.contains('picker-input')) {
    active.dispatchEvent(new Event('input', { bubbles: true }));
  }
}

async function loadStocks(codes, { refresh = false } = {}) {
  const unique = Array.from(new Set(codes));
  const todo = unique.filter((code) => refresh || !state.stocks[code] || state.stocks[code].status === 'error');
  if (!todo.length) { render(); return; }
  todo.forEach((code) => { state.stocks[code] = { status: 'loading' }; });
  render();
  await Promise.all(todo.map(async (code) => {
    try {
      const data = await api(`/api/stock?code=${encodeURIComponent(code)}${refresh ? '&refresh=1' : ''}`);
      state.stocks[code] = { status: 'ok', data };
    } catch (err) {
      state.stocks[code] = { status: 'error', error: err.message };
    }
  }));
  render();
}

/* ============ 组合计算（含红利税与汇率折算） ============ */
function calcPortfolio() {
  const fxHkd = Number(state.meta && state.meta.fx && state.meta.fx.HKDCNY) || 0.9;
  const fxFallback = !state.meta || !state.meta.fx || !!state.meta.fx.fallback;
  const fxUpdatedAt = state.meta && state.meta.fx ? state.meta.fx.updatedAt : null;
  const currentYear = Number(((state.meta && state.meta.asOf) || new Date().toISOString()).slice(0, 4));
  const years = [currentYear - 4, currentYear - 3, currentYear - 2, currentYear - 1, currentYear];
  const viewAll = state.activeWalletId === 'all';
  const walletsInView = viewAll ? state.wallets : (activeWallet() ? [activeWallet()] : []);
  const pairs = [];
  walletsInView.forEach((wallet) => {
    wallet.holdings.forEach((holding) => pairs.push({ wallet, holding }));
  });

  const rows = pairs.map(({ wallet, holding }, index) => {
    const code = holding.code;
    const entry = state.stocks[code];
    const status = entry ? entry.status : 'idle';
    const data = status === 'ok' ? entry.data : null;
    const market = data ? data.market : marketOf(code);
    const hk = market === 'HK';
    const currency = hk ? 'HKD' : 'CNY';
    const fx = hk ? fxHkd : 1;
    const taxRate = hk ? Number(wallet.tax.hk) : Number(wallet.tax.a);
    const shares = Math.max(0, Number(holding.shares) || 0);
    const cost = Number(holding.cost) > 0 ? Number(holding.cost) : null;
    const uni = universeLookup(code);
    const name = data ? data.name : (uni ? uni.name : code);
    const price = data ? data.price : null;
    const dps = data ? Number(data.ttmDps) || 0 : 0;
    const grossNative = shares * dps;
    const netNative = grossNative * (1 - taxRate);
    const taxNative = grossNative * taxRate;
    const grossCny = grossNative * fx;
    const netCny = netNative * fx;
    const taxCny = taxNative * fx;
    const mvNative = price != null ? shares * price : null;
    const mvCny = mvNative != null ? mvNative * fx : null;
    const netYield = price ? (dps * (1 - taxRate) / price) * 100 : null;
    const grossYield = price ? (dps / price) * 100 : null;
    const costYieldNet = cost ? (dps * (1 - taxRate) / cost) * 100 : null;
    const annualMap = {};
    if (data && Array.isArray(data.annual)) data.annual.forEach((item) => { annualMap[item.year] = item.dps; });
    return {
      key: `${wallet.id}:${code}`, walletId: wallet.id, walletName: wallet.name,
      holding, index, code, status, error: entry && entry.error, data, name, market, hk, currency, fx, taxRate,
      shares, cost, price, changePct: data ? data.changePct : null, dps, grossNative, netNative, taxNative,
      grossCny, netCny, taxCny, mvNative, mvCny, netYield, grossYield, costYieldNet, annualMap,
    };
  });

  const okRows = rows.filter((r) => r.status === 'ok');
  const totals = {
    grossCny: 0, taxCny: 0, netCny: 0, mvCny: 0, hasMv: false,
    grossNativeByCur: { CNY: 0, HKD: 0 }, netNativeByCur: { CNY: 0, HKD: 0 }, taxNativeByCur: { CNY: 0, HKD: 0 },
  };
  okRows.forEach((r) => {
    totals.grossCny += r.grossCny;
    totals.taxCny += r.taxCny;
    totals.netCny += r.netCny;
    totals.grossNativeByCur[r.currency] += r.grossNative;
    totals.netNativeByCur[r.currency] += r.netNative;
    totals.taxNativeByCur[r.currency] += r.taxNative;
    if (r.mvCny != null) { totals.mvCny += r.mvCny; totals.hasMv = true; }
  });
  totals.netYield = totals.hasMv && totals.mvCny > 0 ? (totals.netCny / totals.mvCny) * 100 : null;
  totals.grossYield = totals.hasMv && totals.mvCny > 0 ? (totals.grossCny / totals.mvCny) * 100 : null;
  totals.monthlyNet = totals.netCny / 12;
  totals.effectiveTaxRate = totals.grossCny > 0 ? (totals.taxCny / totals.grossCny) * 100 : null;
  totals.aCount = rows.filter((r) => r.market !== 'HK').length;
  totals.hkCount = rows.filter((r) => r.market === 'HK').length;
  totals.pending = rows.some((r) => r.status === 'loading' || r.status === 'idle');
  totals.errorCount = rows.filter((r) => r.status === 'error').length;

  const walletStats = walletsInView.map((wallet) => {
    const wRows = rows.filter((r) => r.walletId === wallet.id);
    const ok = wRows.filter((r) => r.status === 'ok');
    const stat = { id: wallet.id, name: wallet.name, count: wallet.holdings.length, okCount: ok.length, netCny: 0, grossCny: 0, taxCny: 0, mvCny: 0, hasMv: false, netYield: null, pending: false, errorCount: 0 };
    ok.forEach((r) => {
      stat.netCny += r.netCny;
      stat.grossCny += r.grossCny;
      stat.taxCny += r.taxCny;
      if (r.mvCny != null) { stat.mvCny += r.mvCny; stat.hasMv = true; }
    });
    stat.netYield = stat.hasMv && stat.mvCny > 0 ? (stat.netCny / stat.mvCny) * 100 : null;
    stat.pending = wRows.some((r) => r.status === 'loading' || r.status === 'idle');
    stat.errorCount = wRows.filter((r) => r.status === 'error').length;
    return stat;
  });
  const walletGroups = walletsInView.map((wallet) => ({
    wallet,
    rows: rows.filter((r) => r.walletId === wallet.id),
    stat: walletStats.find((s) => s.id === wallet.id),
  }));

  const yearTotals = years.map((year) => {
    let value = 0;
    okRows.forEach((r) => {
      const dps = Number(r.annualMap[year] || 0);
      value += r.shares * dps * r.fx * (1 - r.taxRate);
    });
    return { year, value, current: year === currentYear };
  });

  // 按股票代码合并各账户的税后年度股息（同一只股票分散在多个账户时合并展示）
  const compMap = new Map();
  okRows.forEach((r) => {
    if (r.netCny <= 0.005) return;
    const existing = compMap.get(r.code);
    if (existing) existing.value += r.netCny;
    else compMap.set(r.code, { name: r.name, market: r.market, value: r.netCny, index: r.index });
  });
  const compositionAll = Array.from(compMap.values()).sort((a, b) => b.value - a.value);
  const composition = [];
  if (compositionAll.length <= 6) {
    compositionAll.forEach((item) => composition.push({ name: item.name, market: item.market, value: item.value, color: PALETTE[item.index % PALETTE.length] }));
  } else {
    compositionAll.slice(0, 5).forEach((item) => composition.push({ name: item.name, market: item.market, value: item.value, color: PALETTE[item.index % PALETTE.length] }));
    const rest = compositionAll.slice(5);
    composition.push({ name: `其他 ${rest.length} 只`, market: '', value: rest.reduce((sum, item) => sum + item.value, 0), color: '#a8a294' });
  }

  return {
    rows, okRows, totals, walletStats, walletGroups, yearTotals, composition,
    fxHkd, fxFallback, fxUpdatedAt, currentYear, viewAll, activeWallet: activeWallet(),
  };
}

/* ============ 渲染：顶栏 / 页面切换 ============ */
function renderHeader() {
  const dateEl = $('#dataDate');
  const pill = $('#dataPill');
  const actions = $('#headerActions');
  if (!dateEl || !pill || !actions) return;
  if (state.meta) {
    pill.classList.remove('warn');
    dateEl.textContent = `数据更新 · ${state.meta.asOf}`;
  } else if (state.metaError) {
    pill.classList.add('warn');
    dateEl.textContent = '数据源未连接';
  } else {
    dateEl.textContent = '正在连接数据';
  }
  actions.hidden = viewHoldings().length === 0;
  const btn = $('#refreshBtn');
  if (btn) btn.classList.toggle('spinning', state.refreshing);
}

function renderWalletBar() {
  const bar = $('#walletBar');
  if (!bar) return;
  if (!state.wallets.length) { bar.hidden = true; return; }
  bar.hidden = false;
  const viewAll = state.activeWalletId === 'all';
  const totalPositions = state.wallets.reduce((sum, w) => sum + w.holdings.length, 0);
  const tabs = [];
  tabs.push(`<button type="button" class="wallet-tab${viewAll ? ' active' : ''}" data-action="select-wallet" data-id="all" role="tab" aria-selected="${viewAll}">
    <span class="wallet-tab-icon all">合</span>
    <span class="wallet-tab-main"><strong>全部账户</strong><small>${state.wallets.length} 个账户 · ${totalPositions} 条持仓</small></span>
  </button>`);
  state.wallets.forEach((wallet) => {
    const active = !viewAll && wallet.id === state.activeWalletId;
    tabs.push(`<button type="button" class="wallet-tab${active ? ' active' : ''}" data-action="select-wallet" data-id="${esc(wallet.id)}" role="tab" aria-selected="${active}">
      <span class="wallet-tab-icon">${esc((wallet.name || '账').slice(0, 1))}</span>
      <span class="wallet-tab-main"><strong>${esc(wallet.name)}</strong><small>${wallet.holdings.length} 条持仓</small></span>
    </button>`);
  });
  bar.innerHTML = `<div class="wallet-bar-inner">
    <div class="wallet-tabs" role="tablist" aria-label="账户切换">${tabs.join('')}</div>
    <button class="btn btn-ghost btn-sm wallet-manage" type="button" data-action="open-wallets"><svg class="icon"><use href="#i-wallet"></use></svg><span>管理账户</span></button>
  </div>`;
}

function renderEmptyHint() {
  const hint = $('#emptyWalletHint');
  if (!hint) return;
  const wallet = targetWallet();
  if (!wallet) { hint.hidden = true; return; }
  hint.hidden = false;
  const text = state.activeWalletId === 'all' && state.wallets.length > 1
    ? `当前为全部账户汇总；在下方添加或导入的持仓将保存到「${esc(wallet.name)}」，可先在上方切换账户标签。`
    : `在下方添加或导入的持仓将保存到「${esc(wallet.name)}」。`;
  hint.innerHTML = `<svg class="icon"><use href="#i-wallet"></use></svg><span>${text}</span>`;
}

function render() {
  renderHeader();
  renderWalletBar();
  const empty = $('#emptyView');
  const dash = $('#dashboardView');
  const hasHoldings = viewHoldings().length > 0;
  empty.hidden = hasHoldings;
  dash.hidden = !hasHoldings;
  if (hasHoldings) {
    const ctx = calcPortfolio();
    dash.innerHTML = buildDashboardHtml(ctx);
  } else {
    dash.innerHTML = '';
    renderEmptyHint();
  }
}

/* ============ 渲染：仪表盘 ============ */
function buildDashboardHtml(ctx) {
  const t = ctx.totals;
  const loadingOnly = t.pending && ctx.okRows.length === 0;
  const bigValue = loadingOnly ? '—' : fmtNum(t.netCny, 2);
  const effectiveTax = t.effectiveTaxRate == null ? '—' : `${t.effectiveTaxRate.toFixed(1)}%`;
  const errRows = ctx.rows.filter((r) => r.status === 'error');
  const advisory = errRows.length
    ? `<div class="advisory"><svg class="icon"><use href="#i-alert"></use></svg><span><b>${errRows.length} 只持仓数据暂时获取失败</b>（${errRows.map((r) => esc(r.name)).join('、')}），尚未计入以上汇总。可点击表格中的“重试”。</span></div>`
    : '';
  const multiWallet = state.wallets.length > 1;
  const scopeText = ctx.viewAll
    ? (multiWallet ? `全部账户汇总 · ${state.wallets.length} 个账户` : '全部持仓')
    : `账户：${ctx.activeWallet ? ctx.activeWallet.name : ''}`;

  const summaryHtml = `
    <section class="summary-card" aria-label="年度股息汇总">
      <div class="summary-main">
        <div class="summary-label">预计年度现金股息 <span class="badge-tax"><svg class="icon"><use href="#i-shield"></use></svg>税后口径</span><span class="badge-scope">${esc(scopeText)}</span></div>
        <div class="summary-amount">
          <span class="currency">¥</span><span class="value">${bigValue}</span><span class="per">/ 年</span>
        </div>
        <div class="summary-sub">
          <span>税前 <b>¥ ${fmtNum(t.grossCny, 2)}</b></span><span class="sep">|</span>
          <span>预估红利税 <b>¥ ${fmtNum(t.taxCny, 2)}</b></span><span class="sep">|</span>
          <span>综合税负 <b>${effectiveTax}</b></span>
          ${t.pending && ctx.okRows.length > 0 ? '<span class="sep">|</span><span>部分持仓加载中…</span>' : ''}
        </div>
        <div class="summary-taxline">
          <button class="tax-assumption" type="button" data-action="open-tax" title="调整税率假设">
            <svg class="icon"><use href="#i-percent"></use></svg>
            <span>税负假设：<strong>${esc(taxSummaryText())}</strong></span>
            <svg class="icon"><use href="#i-edit"></use></svg>
          </button>
          ${t.hkCount > 0 ? `<span class="fx-note">1 HKD = ¥${ctx.fxHkd.toFixed(4)}${ctx.fxFallback ? '（参考汇率）' : ''} · 港股已折合人民币</span>` : ''}
        </div>
      </div>
      <div class="summary-stats">
        <div class="stat">
          <div class="stat-label">税后组合股息率</div>
          <div class="stat-value">${loadingOnly || t.netYield == null ? '—' : `${t.netYield.toFixed(2)}%`}</div>
          <div class="stat-note">${t.grossYield == null ? '按现价与近 12 个月分红' : `税前 ${t.grossYield.toFixed(2)}%`}</div>
        </div>
        <div class="stat">
          <div class="stat-label">持股总市值</div>
          <div class="stat-value">${loadingOnly || !t.hasMv ? '—' : fmtCompact(t.mvCny)}</div>
          <div class="stat-note">A 股 ${t.aCount} 只 · 港股 ${t.hkCount} 只</div>
        </div>
        <div class="stat">
          <div class="stat-label">月均税后股息</div>
          <div class="stat-value">${loadingOnly ? '—' : fmtMoney(t.monthlyNet, 'CNY', 0)}</div>
          <div class="stat-note">税后年度股息 ÷ 12</div>
        </div>
      </div>
    </section>`;

  const buildRowBlock = (r) => {
    const rowHtml = buildHoldingRow(r);
    if (r.status === 'ok' && state.expanded.has(r.key)) {
      return rowHtml + buildDetailHtml(r, ctx);
    }
    return rowHtml;
  };
  let rowsHtml = '';
  if (ctx.viewAll && multiWallet) {
    ctx.walletGroups.forEach((group) => {
      if (!group.rows.length) return;
      rowsHtml += buildWalletGroupHeadHtml(group);
      rowsHtml += group.rows.map(buildRowBlock).join('');
    });
  } else {
    rowsHtml = ctx.rows.map(buildRowBlock).join('');
  }

  const holdingsPanel = `
    <section class="card panel holdings-panel">
      <div class="panel-head">
        <div>
          <h2 class="panel-title">持仓明细</h2>
          <p class="panel-sub">${ctx.rows.length} 条持仓 · A 股 ${t.aCount} 只 · 港股 ${t.hkCount} 只 · ${esc(scopeText)} · 股息与税额按当前持股数估算</p>
        </div>
        <span class="panel-badge">点击箭头看分红明细</span>
      </div>
      <div class="ht-head">
        <div>股票</div><div>持股数</div><div>现价 / 成本</div><div style="text-align:right">持仓市值</div><div>近12月每股分红</div><div>税后股息率</div><div style="text-align:right">年度股息（税后）</div><div></div>
      </div>
      <div class="holdings-list" id="holdingsList">${rowsHtml}</div>
      <p class="detail-note" style="margin-top:14px">持股数与成本可直接修改，金额即时重算；年度股息按近 12 个月已实施现金分红（税前）扣除预估红利税后估算。</p>
    </section>`;

  const rightCol = `
    <div class="right-col">
      <section class="card panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">年度股息构成</h2>
            <p class="panel-sub">税后 · 折合人民币${ctx.viewAll && multiWallet ? ' · 同一股票跨账户合并' : ''}</p>
          </div>
          <span class="panel-badge">按持仓</span>
        </div>
        ${buildCompositionHtml(ctx)}
      </section>
      <section class="card panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">历年股息</h2>
            <p class="panel-sub">税后估算 · 按当前持股与税率回溯</p>
          </div>
          <span class="panel-badge">近 5 年</span>
        </div>
        ${buildYearChartHtml(ctx)}
      </section>
    </div>`;

  const overviewHtml = ctx.viewAll && multiWallet ? buildWalletOverviewHtml(ctx) : '';
  return `${summaryHtml}${advisory}${overviewHtml}<div class="dash-grid">${holdingsPanel}${rightCol}</div>`;
}

function buildWalletGroupHeadHtml(group) {
  const stat = group.stat || { netCny: 0, mvCny: 0, hasMv: false, pending: false, okCount: 0 };
  const statText = stat.pending && stat.okCount === 0
    ? '加载中…'
    : `税后年度股息 ${fmtMoney(stat.netCny, 'CNY')}${stat.hasMv ? ` · 市值 ${fmtCompact(stat.mvCny)}` : ''}`;
  return `<div class="wallet-group-head">
    <div class="wallet-group-name">
      <span class="wallet-avatar">${esc((group.wallet.name || '账').slice(0, 1))}</span>
      <strong>${esc(group.wallet.name)}</strong>
      <span class="wallet-group-count">${group.rows.length} 条持仓</span>
    </div>
    <div class="wallet-group-stat">${esc(statText)}</div>
  </div>`;
}

function buildWalletOverviewHtml(ctx) {
  const totalNet = ctx.totals.netCny;
  const cards = ctx.walletStats.map((s, i) => {
    const color = PALETTE[i % PALETTE.length];
    const share = totalNet > 0 ? (s.netCny / totalNet) * 100 : 0;
    const yieldText = s.netYield == null ? '—' : `${s.netYield.toFixed(2)}%`;
    return `<button type="button" class="wallet-card" data-action="select-wallet" data-id="${esc(s.id)}" title="查看「${esc(s.name)}」明细">
      <div class="wallet-card-top">
        <span class="wallet-avatar" style="background:${color}22;color:${color}">${esc((s.name || '账').slice(0, 1))}</span>
        <span class="wallet-card-name">${esc(s.name)}</span>
        <span class="wallet-card-count">${s.count} 条持仓</span>
      </div>
      <div class="wallet-card-amount">${fmtMoney(s.netCny, 'CNY')}<small>/ 年 · 税后</small></div>
      <div class="wallet-card-meta"><span>市值 ${s.hasMv ? fmtCompact(s.mvCny) : '—'}</span><span>股息率 ${yieldText}</span></div>
      <div class="wallet-card-bar">
        <div class="wallet-card-track"><div class="wallet-card-fill" style="width:${share.toFixed(1)}%;background:${color}"></div></div>
        <span>${share.toFixed(1)}%</span>
      </div>
    </button>`;
  }).join('');
  return `<section class="card panel wallet-overview" aria-label="账户总览">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">账户总览</h2>
        <p class="panel-sub">${state.wallets.length} 个账户的持仓与税后年度股息 · 点击卡片查看单个账户</p>
      </div>
      <button class="btn btn-ghost btn-sm" type="button" data-action="open-wallets"><svg class="icon"><use href="#i-wallet"></use></svg><span>管理账户</span></button>
    </div>
    <div class="wallet-cards">${cards}</div>
  </section>`;
}

function buildHoldingRow(r) {
  const cur = r.currency;
  const avatar = `<span class="stock-avatar${r.hk ? ' hk' : ''}" aria-hidden="true">${esc((r.name || r.code).replace(/^\*?ST/, '').slice(0, 1) || '股')}</span>`;
  const nameHtml = `<div class="stock-meta"><div class="stock-name-line"><span class="stock-name" title="${esc(r.name)}">${esc(r.name)}</span></div><div class="stock-sub">${esc(r.code)} · ${esc(MARKET_LABEL[r.market] || r.market)}</div></div>`;

  if (r.status === 'error') {
    return `<div class="ht-row row-error" data-code="${r.code}" data-wallet="${esc(r.walletId)}" style="grid-template-columns:minmax(0,1fr) auto">
      <div class="c-stock">${avatar}${nameHtml}</div>
      <button class="btn btn-sm btn-ghost" type="button" data-action="retry-stock" data-code="${r.code}"><svg class="icon"><use href="#i-refresh"></use></svg>重试</button>
      <div class="row-error-note"><span><svg class="icon" style="width:14px;height:14px;vertical-align:-2px;margin-right:4px"><use href="#i-alert"></use></svg>${esc(r.error || '数据获取失败，请稍后重试')}</span></div>
    </div>`;
  }
  if (r.status !== 'ok') {
    return `<div class="ht-row row-loading" data-code="${r.code}" data-wallet="${esc(r.walletId)}">
      <div class="c-stock">${avatar}${nameHtml}</div>
      <div class="c-shares"><div class="skel" style="height:30px;border-radius:9px"></div></div>
      <div class="c-price"><div class="skel" style="width:80%"></div></div>
      <div class="c-mv"><div class="skel" style="width:76%;margin-left:auto"></div></div>
      <div class="c-dps"><div class="skel" style="width:78%"></div></div>
      <div class="c-yield"><div class="skel" style="width:46px;height:24px;border-radius:8px"></div></div>
      <div class="c-annual"><div class="skel" style="width:82%;height:18px;margin-left:auto"></div></div>
      <div class="c-act"></div>
    </div>`;
  }

  const open = state.expanded.has(r.key);
  const priceStr = r.price != null ? fmtPrice(r.price, cur) : '—';
  const costStr = r.cost ? `成本 ${fmtCost(r.cost, cur)}` : '未填成本';
  const costField = `<div class="val-sub cost-edit" title="${esc(costStr)} · 可直接修改成本价"><span class="cost-cur">${r.hk ? 'HK$' : '¥'}</span><input class="cost-input" type="number" min="0" step="0.001" inputmode="decimal" value="${r.cost != null ? esc(String(r.cost)) : ''}" placeholder="未填" data-field="cost" data-code="${r.code}" data-wallet="${esc(r.walletId)}" aria-label="${esc(r.name)} 成本价"></div>`;
  const mvStr = r.mvNative != null ? fmtMarketValue(r.mvNative, cur) : '—';
  const mvSub = r.hk && r.mvCny != null ? `≈ ${fmtMarketValue(r.mvCny, 'CNY')}` : '';
  const dpsStr = r.dps > 0 ? fmtDps(r.dps, cur) : '—';
  const dpsSub = r.dps > 0 ? `近 12 个月 · ${r.data.ttmEvents.length} 次` : '近 12 个月无分红';
  const yieldStr = r.dps > 0 && r.netYield != null ? `${r.netYield.toFixed(2)}%` : '—';
  const ratePct = `${Math.round(r.taxRate * 100)}%`;
  const annualSub = r.dps <= 0
    ? '暂无现金分红'
    : (r.hk
      ? `折合 ¥ ${fmtNum(r.netCny, 2)} · 税 ${ratePct}`
      : (r.taxRate > 0 ? `税前 ${fmtMoney(r.grossNative, 'CNY')} · 税 ${ratePct}` : '适用 0% 税率'));

  return `<div class="ht-row${open ? ' is-open' : ''}" data-code="${r.code}" data-wallet="${esc(r.walletId)}">
    <div class="c-stock">${avatar}${nameHtml}</div>
    <div class="c-shares"><span class="cell-label">持股</span><div class="shares-wrap"><input class="shares-input" type="number" min="1" step="1" inputmode="numeric" value="${r.shares}" data-field="shares" data-code="${r.code}" data-wallet="${esc(r.walletId)}" aria-label="${esc(r.name)} 持股数量"><span class="shares-unit">股</span></div></div>
    <div class="c-price"><span class="cell-label">现价</span><div><div class="val-main">${priceStr}</div>${costField}</div></div>
    <div class="c-mv"><span class="cell-label">持仓市值</span><div><div class="val-main" title="${r.mvNative != null ? esc(fmtMoney(r.mvNative, cur)) : ''}">${esc(mvStr)}</div>${mvSub ? `<div class="val-sub" title="${esc(fmtMoney(r.mvCny, 'CNY'))}">${esc(mvSub)}</div>` : ''}</div></div>
    <div class="c-dps"><span class="cell-label">每股分红</span><div><div class="val-main">${dpsStr}</div><div class="val-sub">${dpsSub}</div></div></div>
    <div class="c-yield"><span class="pill-yield${r.dps > 0 ? '' : ' muted'}">${yieldStr}</span><div class="val-sub">税后股息率</div></div>
    <div class="c-annual"><div class="val-main" title="${esc(fmtMoney(r.netNative, cur))}">${fmtMoney(r.netNative, cur)}</div><div class="val-sub">${esc(annualSub)}</div></div>
    <div class="c-act">
      <button class="icon-btn${open ? ' open' : ''}" type="button" data-action="toggle-detail" data-key="${esc(r.key)}" title="查看分红明细" aria-expanded="${open}" aria-label="查看 ${esc(r.name)} 分红明细"><svg class="icon"><use href="#i-chevron"></use></svg></button>
      <button class="icon-btn danger" type="button" data-action="remove-holding" data-wallet="${esc(r.walletId)}" data-code="${r.code}" title="移除持仓" aria-label="移除 ${esc(r.name)}"><svg class="icon"><use href="#i-trash"></use></svg></button>
    </div>
  </div>`;
}

function buildDetailHtml(r, ctx) {
  const cur = r.currency;
  const data = r.data;
  const ratePct = `${Math.round(r.taxRate * 100)}%`;
  const events = data.ttmEvents || [];
  const upcoming = data.upcoming || [];

  const eventHtml = events.length
    ? events.map((ev) => {
      const cash = r.shares * ev.dps;
      const exLabel = r.hk ? '除净日' : '除息日';
      return `<div class="event-item">
        <div class="event-main">
          <div class="event-head"><span class="event-period">${esc(ev.periodLabel || '现金分红')}</span><span class="event-date">${exLabel} ${esc(ev.exDate || '—')}${ev.payDate ? ` · 派息日 ${esc(ev.payDate)}` : ''}</span></div>
          <div class="event-plan">${esc(ev.plan || '现金分红')}</div>
        </div>
        <div class="event-side"><div class="event-dps">${fmtDps(ev.dps, cur)}/股</div><div class="event-cash">${r.shares} 股 → ${fmtMoney(cash, cur)}</div></div>
      </div>`;
    }).join('')
    : `<div class="event-item"><div class="event-main"><div class="event-period">近 12 个月暂无已实施现金分红</div><div class="event-plan">${data.lastExDate ? `最近一次除息日为 ${esc(data.lastExDate)}，当前年度股息按 0 计。` : '该股票暂无现金分红记录，年度股息按 0 计。'}</div></div></div>`;

  const upcomingHtml = upcoming.length
    ? `<div class="upcoming-block">
        <div class="detail-title">已公告待实施 / 待除净 <span class="tag">不计入年度股息</span></div>
        <div class="event-list">
          ${upcoming.map((ev) => `<div class="upcoming-item"><div class="event-main"><div class="event-head"><span class="event-period">${esc(ev.periodLabel || '现金分红')} · ${esc(ev.progress || '待实施')}</span><span class="event-date">${ev.exDate ? `除净日 ${esc(ev.exDate)}` : '除净日待定'}</span></div><div class="event-plan">${esc(ev.plan || '')}</div></div><div class="event-side"><div class="event-dps">${fmtDps(ev.dps, cur)}/股</div></div></div>`).join('')}
        </div>
      </div>`
    : '';

  const annualMap = {};
  (data.annual || []).forEach((item) => { annualMap[item.year] = item.dps; });
  const yearList = [];
  for (let y = ctx.currentYear; y >= ctx.currentYear - 5; y -= 1) {
    yearList.push({ year: y, dps: Number(annualMap[y] || 0) });
  }
  const yearMax = Math.max(...yearList.map((item) => item.dps), 0);
  const miniYears = yearMax > 0
    ? `<div class="mini-years">
        ${yearList.map((item) => `<div class="mini-year-row${item.year === ctx.currentYear ? ' current' : ''}">
          <span class="mini-year-label">${item.year}${item.year === ctx.currentYear ? '*' : ''}</span>
          <div class="mini-year-track"><div class="mini-year-fill" style="width:${item.dps > 0 ? Math.max(6, (item.dps / yearMax) * 100) : 0}%"></div></div>
          <span class="mini-year-val">${item.dps > 0 ? `${fmtDps(item.dps, cur)}` : '—'}</span>
        </div>`).join('')}
      </div>
      <p class="detail-note">按除息年度汇总的每股现金分红；* 为今年以来已实施部分。</p>`
    : `<div class="detail-note">暂无历年现金分红记录。</div>`;

  const metaItems = [
    ['最近除息日', data.lastExDate || '—'],
    ['分红记录', data.dividendCount ? `近 10 年 ${data.dividendCount} 次` : '暂无'],
    [r.hk ? '折算汇率' : '红利税率', r.hk ? `1 HKD = ¥${r.fx.toFixed(4)}` : ratePct],
    ['税后成本股息率', r.costYieldNet == null ? '未填成本' : `${r.costYieldNet.toFixed(2)}%`],
  ];

  return `<div class="ht-detail" data-detail="${esc(r.key)}">
    <div class="detail-grid">
      <div>
        <div class="detail-title">年度股息测算明细 <span class="tag">近 12 个月已实施</span></div>
        <div class="event-list">${eventHtml}</div>
        ${upcomingHtml}
        <div class="detail-total">
          <div class="detail-total-row"><span>当前持仓市值</span><b>${r.mvNative != null ? fmtMoney(r.mvNative, cur) : '—'}${r.hk && r.mvCny != null ? ` <span style="font-weight:500;opacity:.8">≈ ¥ ${fmtNum(r.mvCny, 2)}</span>` : ''}</b></div>
          <div class="detail-total-row"><span>近 12 个月每股分红合计</span><b>${fmtDps(r.dps, cur)} × ${r.shares} 股</b></div>
          <div class="detail-total-row"><span>税前年度股息</span><b>${fmtMoney(r.grossNative, cur)}</b></div>
          <div class="detail-total-row"><span>预估红利税（${ratePct}）</span><b>− ${fmtMoney(r.taxNative, cur)}</b></div>
          <div class="detail-total-row strong"><span>税后年度股息</span><b>${fmtMoney(r.netNative, cur)}${r.hk ? ` <span style="font-weight:500;opacity:.8">≈ ¥ ${fmtNum(r.netCny, 2)}</span>` : ''}</b></div>
        </div>
        <p class="detail-note">年度股息按近 12 个月已实施现金分红 × 当前持股数估算；实际派息金额、除息日与税额以公司公告及券商扣款为准。</p>
      </div>
      <div>
        <div class="detail-title">历年每股现金分红 <span class="tag">${r.hk ? '港元' : '人民币'}</span></div>
        ${miniYears}
        <div class="detail-meta">
          ${metaItems.map(([label, value]) => `<div class="meta-item"><div class="meta-label">${esc(label)}</div><div class="meta-value">${esc(value)}</div></div>`).join('')}
        </div>
      </div>
    </div>
  </div>`;
}

function buildCompositionHtml(ctx) {
  const items = ctx.composition;
  if (!items.length) {
    return `<div class="empty-chart"><svg class="icon"><use href="#i-info"></use></svg>当前持仓近 12 个月暂无现金分红，或持仓数据仍在加载中。</div>`;
  }
  const total = items.reduce((sum, item) => sum + item.value, 0);
  const max = Math.max(...items.map((item) => item.value), 1);
  return `<div class="comp-list">
    ${items.map((item) => `<div class="comp-item">
      <div class="comp-top">
        <div class="comp-name"><span class="color-dot" style="background:${item.color}"></span><span title="${esc(item.name)}">${esc(item.name)}</span>${item.market ? marketBadge(item.market, true) : ''}</div>
        <div class="comp-amount">${fmtMoney(item.value, 'CNY', 2)}</div>
      </div>
      <div class="comp-bar"><div class="comp-track"><div class="comp-fill" style="width:${(item.value / max) * 100}%;background:${item.color}"></div></div><span class="comp-pct">${total > 0 ? ((item.value / total) * 100).toFixed(1) : '0.0'}%</span></div>
    </div>`).join('')}
  </div>
  <p class="chart-note">按各持仓税后年度股息折合人民币计算，仅展示有现金分红的持仓。</p>`;
}

function buildYearChartHtml(ctx) {
  const years = ctx.yearTotals;
  const max = Math.max(...years.map((item) => item.value), 0);
  if (!(max > 0)) {
    return `<div class="empty-chart"><svg class="icon"><use href="#i-info"></use></svg>暂无可回溯的历年现金分红数据。</div>`;
  }
  const cols = years.map((item) => {
    const height = item.value > 0 ? Math.max(6, (item.value / max) * 100) : 0;
    const label = item.current ? `${item.year}<small> 至今</small>` : String(item.year);
    return `<div class="year-col${item.current ? ' current' : ''}${item.value <= 0 ? ' zero' : ''}" title="${item.year} 年税后估算股息：${fmtMoney(item.value, 'CNY', 2)}">
      <div class="year-val">${item.value > 0 ? fmtAxis(item.value) : '0'}</div>
      <div class="year-bar-wrap"><div class="year-bar" style="height:${height}%"></div></div>
      <div class="year-label">${label}</div>
    </div>`;
  }).join('');
  return `<div class="year-chart">${cols}</div>
    <p class="chart-note">按当前持股数、当前税率回溯各除息年度已实施现金分红，并折算为人民币；${ctx.currentYear} 年为截至目前，不代表全年预测。</p>`;
}

/* ============ 股票搜索与选择器 ============ */
function searchUniverse(rawQuery, limit = 8) {
  const q = normText(rawQuery || '');
  if (!q) return [];
  const digits = /^\d+$/.test(q);
  const scored = [];
  for (const s of state.universe) {
    const name = normText(s.name);
    const plain = name.replace(/-[A-Z]+$/, '');
    let score = 0;
    if (digits) {
      const qNoZero = q.replace(/^0+/, '');
      if (s.code === q) score = 120;
      else if (s.market === 'HK' && s.code === q.padStart(5, '0')) score = 110;
      else if (s.market !== 'HK' && s.code === q.padStart(6, '0')) score = 100;
      else if (s.code.startsWith(q) || (qNoZero && s.code.replace(/^0+/, '').startsWith(qNoZero))) score = 78;
      else if (s.code.includes(q) || (qNoZero && s.code.includes(qNoZero))) score = 42;
    } else {
      if (name === q || plain === q) score = 96;
      else if (name.startsWith(q) || plain.startsWith(q)) score = 84;
      else if (name.includes(q) || plain.includes(q)) score = 64;
    }
    if (score) scored.push({ s, score });
  }
  scored.sort((a, b) => b.score - a.score || (a.s.market === 'HK' ? 1 : 0) - (b.s.market === 'HK' ? 1 : 0) || a.s.code.localeCompare(b.s.code));
  return scored.slice(0, limit).map((x) => x.s);
}

function pickerMenuHtml(suggestions, emptyText) {
  if (!state.universeReady) {
    return `<div class="picker-hint">${state.universeError ? `股票列表加载失败：${esc(state.universeError)}` : '股票列表加载中，请稍候…'}</div>`;
  }
  if (!suggestions.length) {
    return `<div class="picker-empty">${esc(emptyText || '没有找到匹配的股票，可输入 6 位 A 股代码或 5 位港股代码')}</div>`;
  }
  return suggestions.map((s, i) => `<button type="button" class="picker-item" role="option" data-code="${esc(s.code)}" data-i="${i}">
    <span class="market-badge${s.market === 'HK' ? ' m-hk' : (s.market === 'BJ' ? ' m-bj' : '')}">${esc(MARKET_SHORT[s.market] || s.market)}</span>
    <span class="picker-item-name">${esc(s.name)}</span>
    <span class="picker-item-code">${esc(s.code)}</span>
  </button>`).join('');
}

function resolveExactStock(query) {
  const q = normText(query || '');
  if (!q) return null;
  if (/^\d{5,6}$/.test(q) && state.universeMap.has(q)) return state.universeMap.get(q);
  if (/^\d{1,4}$/.test(q)) {
    const hkCode = q.padStart(5, '0');
    if (state.universeMap.has(hkCode)) return state.universeMap.get(hkCode);
  }
  return state.universe.find((s) => {
    const name = normText(s.name);
    return name === q || name.replace(/-[A-Z]+$/, '') === q;
  }) || null;
}

function setupManualForm({ formEl, pickerEl, inputEl, sharesEl, costEl, onAdded, signal }) {
  const menuEl = $('.picker-menu', pickerEl);
  let selected = null;
  let suggestions = [];
  let activeIndex = -1;
  let open = false;
  const opts = signal ? { signal } : undefined;

  const close = () => {
    open = false;
    activeIndex = -1;
    if (menuEl) { menuEl.hidden = true; menuEl.innerHTML = ''; }
    inputEl.setAttribute('aria-expanded', 'false');
  };
  const updateActive = () => {
    $$('.picker-item', menuEl).forEach((el, i) => el.classList.toggle('active', i === activeIndex));
    const activeEl = $$('.picker-item', menuEl)[activeIndex];
    if (activeEl) activeEl.scrollIntoView({ block: 'nearest' });
  };
  const renderMenu = (query) => {
    suggestions = searchUniverse(query);
    activeIndex = -1;
    menuEl.innerHTML = pickerMenuHtml(suggestions, String(query || '').trim() ? undefined : '输入名称或代码，例如：贵州茅台、600519、腾讯控股、00700');
    menuEl.hidden = false;
    open = true;
    inputEl.setAttribute('aria-expanded', 'true');
  };
  const select = (pick) => {
    selected = pick;
    inputEl.value = `${pick.name} (${pick.code})`;
    close();
    if (sharesEl) sharesEl.focus();
  };

  inputEl.addEventListener('focus', () => { if (!selected) renderMenu(inputEl.value); }, opts);
  inputEl.addEventListener('input', () => { selected = null; renderMenu(inputEl.value); }, opts);
  inputEl.addEventListener('keydown', (e) => {
    if (!open) {
      if (e.key === 'ArrowDown') { renderMenu(inputEl.value); e.preventDefault(); }
      return;
    }
    if (e.key === 'ArrowDown' && suggestions.length) {
      activeIndex = (activeIndex + 1) % suggestions.length;
      updateActive();
      e.preventDefault();
    } else if (e.key === 'ArrowUp' && suggestions.length) {
      activeIndex = (activeIndex - 1 + suggestions.length) % suggestions.length;
      updateActive();
      e.preventDefault();
    } else if (e.key === 'Enter' && suggestions.length) {
      e.preventDefault();
      select(suggestions[activeIndex >= 0 ? activeIndex : 0]);
    } else if (e.key === 'Escape') {
      close();
    }
  }, opts);
  menuEl.addEventListener('mousedown', (e) => {
    const item = e.target.closest('.picker-item');
    if (!item) return;
    e.preventDefault();
    const pick = state.universeMap.get(item.dataset.code);
    if (pick) select(pick);
  }, opts);
  document.addEventListener('click', (e) => {
    if (open && !pickerEl.contains(e.target)) close();
  }, opts);

  formEl.addEventListener('submit', (e) => {
    e.preventDefault();
    const pick = selected || resolveExactStock(inputEl.value);
    if (!pick) {
      toast('请先从下拉列表中选择一只股票（支持 A 股与港股）', 'error');
      inputEl.focus();
      renderMenu(inputEl.value);
      return;
    }
    const shares = Math.round(Number(sharesEl.value));
    if (!Number.isFinite(shares) || shares <= 0) {
      toast('请输入大于 0 的持股数量', 'error');
      sharesEl.focus();
      return;
    }
    const rawCost = costEl.value.trim();
    let cost = null;
    if (rawCost !== '') {
      cost = Number(rawCost);
      if (!Number.isFinite(cost) || cost < 0) {
        toast('成本价格式不正确', 'error');
        costEl.focus();
        return;
      }
      if (cost === 0) cost = null;
    }
    selected = null;
    inputEl.value = '';
    sharesEl.value = '';
    costEl.value = '';
    close();
    onAdded(pick, shares, cost);
  }, opts);
}

/* ============ 持仓增删改 ============ */
function mergeHolding(walletId, code, shares, cost) {
  const wallet = walletById(walletId) || targetWallet();
  if (!wallet) return null;
  const addShares = Math.max(1, Math.round(Number(shares)));
  const addCost = Number(cost) > 0 ? Number(cost) : null;
  const existing = wallet.holdings.find((h) => h.code === code);
  if (existing) {
    const oldShares = existing.shares;
    const total = oldShares + addShares;
    if (addCost != null && existing.cost != null) {
      existing.cost = Number(((oldShares * existing.cost + addShares * addCost) / total).toFixed(4));
    } else if (addCost != null) {
      existing.cost = addCost;
    }
    existing.shares = total;
    saveWallets();
    return { merged: true, shares: total, name: stockNameFallback(code), walletName: wallet.name, walletId: wallet.id };
  }
  wallet.holdings.push({ code, shares: addShares, cost: addCost });
  saveWallets();
  return { merged: false, shares: addShares, name: stockNameFallback(code), walletName: wallet.name, walletId: wallet.id };
}

function handleInlineAdd(pick, shares, cost) {
  const wallet = targetWallet();
  if (!wallet) return;
  const res = mergeHolding(wallet.id, pick.code, shares, cost);
  if (!res) return;
  render();
  loadStocks([pick.code]);
  window.scrollTo({ top: 0, behavior: 'smooth' });
  toast(res.merged
    ? `${pick.name} 已合并到「${res.walletName}」，当前共 ${res.shares} 股`
    : `已添加 ${pick.name}（${pick.code}）到「${res.walletName}」`, 'success');
}

function handleModalAdd(pick, shares, cost) {
  const wallet = (state.modal && walletById(state.modal.walletId)) || targetWallet();
  if (!wallet) return;
  const res = mergeHolding(wallet.id, pick.code, shares, cost);
  if (!res) return;
  closeModal();
  render();
  loadStocks([pick.code]);
  window.scrollTo({ top: 0, behavior: 'smooth' });
  toast(res.merged
    ? `${pick.name} 已合并到「${res.walletName}」，当前共 ${res.shares} 股`
    : `已添加 ${pick.name}（${pick.code}）到「${res.walletName}」`, 'success');
}

function removeHolding(walletId, code) {
  const wallet = walletById(walletId) || targetWallet();
  if (!wallet) return;
  const name = stockNameFallback(code);
  wallet.holdings = wallet.holdings.filter((h) => h.code !== code);
  state.expanded.delete(`${wallet.id}:${code}`);
  saveWallets();
  render();
  toast(`已从「${wallet.name}」移除 ${name}`, '');
}

function loadDemo() {
  const wallet = targetWallet();
  if (!wallet || wallet.holdings.length) return;
  wallet.holdings = DEMO_HOLDINGS.map((item) => ({ ...item }));
  saveWallets();
  render();
  loadStocks(wallet.holdings.map((h) => h.code));
  toast(`已载入示例组合到「${wallet.name}」：3 只 A 股 + 3 只港股`, 'success');
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

async function refreshAll() {
  if (state.refreshing) return;
  state.refreshing = true;
  renderHeader();
  const codes = allWalletCodes();
  try {
    await Promise.all([loadMeta(true), codes.length ? loadStocks(codes, { refresh: true }) : Promise.resolve()]);
    const failed = codes.filter((code) => state.stocks[code] && state.stocks[code].status === 'error').length;
    if (failed) toast(`已刷新，仍有 ${failed} 只持仓获取失败`, 'error');
    else toast('行情、分红与汇率已刷新', 'success');
  } finally {
    state.refreshing = false;
    renderHeader();
  }
}

/* ============ 事件委托 ============ */
function handleGlobalClick(e) {
  if (state.modal && state.modal.type === 'upload' && state.ocr && state.ocr.step === 'review') {
    const insidePicker = e.target.closest && e.target.closest('#ocrRows .picker');
    if (!insidePicker) closeOcrMenus();
  }
  if (e.target.classList && e.target.classList.contains('modal-overlay')) {
    closeModal();
    return;
  }
  const target = e.target.closest('[data-action]');
  if (!target || target.disabled) return;
  const action = target.dataset.action;
  if (action === 'open-upload') { e.preventDefault(); openUploadModal(); }
  else if (action === 'open-manual') { e.preventDefault(); openManualModal(); }
  else if (action === 'open-tax') { e.preventDefault(); openTaxModal(); }
  else if (action === 'open-wallets') { e.preventDefault(); openWalletsModal(); }
  else if (action === 'select-wallet') { e.preventDefault(); selectWallet(target.dataset.id); }
  else if (action === 'delete-wallet') { e.preventDefault(); askDeleteWallet(target.dataset.id); }
  else if (action === 'cancel-delete-wallet') { e.preventDefault(); if (state.modal) { state.modal.confirmDeleteId = null; renderModal(); } }
  else if (action === 'confirm-delete-wallet') { e.preventDefault(); deleteWallet(target.dataset.id); }
  else if (action === 'close-modal') { e.preventDefault(); closeModal(); }
  else if (action === 'load-demo') { e.preventDefault(); loadDemo(); }
  else if (action === 'refresh') { e.preventDefault(); refreshAll(); }
  else if (action === 'export-data') { e.preventDefault(); exportData(); }
  else if (action === 'import-data') {
    e.preventDefault();
    const input = $('#importFileInput');
    if (input) { input.value = ''; input.click(); }
  }
  else if (action === 'toggle-detail') {
    const key = target.dataset.key;
    if (state.expanded.has(key)) state.expanded.delete(key); else state.expanded.add(key);
    render();
  } else if (action === 'remove-holding') {
    removeHolding(target.dataset.wallet, target.dataset.code);
  } else if (action === 'retry-stock') {
    const code = target.dataset.code;
    if (code) loadStocks([code], { refresh: true });
  } else if (action === 'run-sample') {
    e.preventDefault();
    const sample = target.dataset.sample;
    if (!state.modal || state.modal.type !== 'upload') openUploadModal();
    runOcrSample(sample, target.dataset.name || '示例截图');
  } else if (action === 'ocr-reupload') {
    e.preventDefault();
    resetOcrToIdle();
  } else if (action === 'ocr-to-manual') {
    e.preventDefault();
    openManualModal();
  } else if (action === 'ocr-confirm') {
    e.preventDefault();
    confirmOcrImport();
  } else if (action === 'ocr-remove-row') {
    e.preventDefault();
    removePreviewRow(Number(target.dataset.idx));
  } else if (action === 'ocr-alt-pick') {
    e.preventDefault();
    selectPreviewStock(Number(target.dataset.idx), target.dataset.code);
  }
}

function handleChange(e) {
  const el = e.target;
  if (!el || !el.dataset) return;
  // 弹窗/表单里的账户下拉
  if (el.dataset.role === 'wallet-select') {
    const value = el.value;
    if (el.id === 'taxWalletSelect' && state.modal && state.modal.type === 'tax') {
      state.modal.walletId = value;
      renderModal();
    } else if (el.id === 'manualWallet' && state.modal && state.modal.type === 'manual') {
      state.modal.walletId = value;
    } else if (el.id === 'ocrWalletSelect' && state.ocr) {
      state.ocr.walletId = value;
      updateOcrFooter();
    }
    return;
  }
  // 账户重命名
  if (el.matches && el.matches('[data-wallet-name]')) {
    const wallet = walletById(el.dataset.id);
    if (!wallet) return;
    const name = String(el.value || '').trim().slice(0, 24);
    if (!name) { toast('账户名称不能为空', 'error'); el.value = wallet.name; return; }
    if (state.wallets.some((w) => w.id !== wallet.id && w.name === name)) {
      toast('已有同名账户，请换一个名称', 'error');
      el.value = wallet.name;
      return;
    }
    if (name !== wallet.name) {
      wallet.name = name;
      saveWallets();
      render();
      toast('账户名称已更新', 'success');
    }
    return;
  }
  const input = el.closest('#holdingsList [data-field]');
  if (!input) return;
  const wallet = walletById(input.dataset.wallet) || targetWallet();
  if (!wallet) return;
  const code = input.dataset.code;
  const field = input.dataset.field;
  const holding = wallet.holdings.find((h) => h.code === code);
  if (!holding) return;
  if (field === 'shares') {
    const value = Math.round(Number(input.value));
    if (!Number.isFinite(value) || value <= 0) {
      toast('持股数量需为大于 0 的整数', 'error');
      render();
      return;
    }
    holding.shares = value;
  } else if (field === 'cost') {
    const raw = String(input.value || '').trim();
    if (raw === '') {
      holding.cost = null;
    } else {
      const value = Number(raw);
      if (!Number.isFinite(value) || value < 0) {
        toast('成本价格式不正确', 'error');
        render();
        return;
      }
      holding.cost = value > 0 ? value : null;
    }
  }
  saveWallets();
  render();
}

function handleSubmit(e) {
  if (!e.target) return;
  if (e.target.id === 'walletCreateForm') {
    e.preventDefault();
    const fd = new FormData(e.target);
    const wallet = createWallet(fd.get('walletName'));
    if (!wallet) return;
    render();
    renderModal();
    toast(`已新建账户「${wallet.name}」，现在添加的持仓会保存到该账户`, 'success');
    const input = $('#walletNewName');
    if (input) input.focus();
    return;
  }
  if (e.target.id === 'taxForm') {
    e.preventDefault();
    const wallet = walletById(state.modal && state.modal.walletId) || targetWallet();
    if (!wallet) return;
    const fd = new FormData(e.target);
    const a = Number(fd.get('aTax'));
    const hk = Number(fd.get('hkTax'));
    wallet.tax = normalizeTax({ a, hk }, wallet.tax);
    saveWallets();
    closeModal();
    render();
    toast(`「${wallet.name}」的税率假设已更新，金额已按新税率重算`, 'success');
  }
}

function exportData() {
  const target = targetWallet();
  const wallets = state.wallets.map((w) => ({
    id: w.id,
    name: w.name,
    holdings: w.holdings,
    tax: w.tax,
  }));
  const totalHoldings = wallets.reduce((sum, w) => sum + w.holdings.length, 0);
  const payload = {
    app: '股息簿',
    version: 2,
    exportedAt: new Date().toISOString(),
    activeWalletId: state.activeWalletId,
    wallets,
    // 兼容旧版备份结构
    holdings: target ? target.holdings : [],
    tax: target ? target.tax : { ...DEFAULT_TAX },
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const now = new Date();
  const stamp = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, '0')}${String(now.getDate()).padStart(2, '0')}`;
  const link = document.createElement('a');
  link.href = url;
  link.download = `股息簿持仓备份-${stamp}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
  toast(`已导出 ${wallets.length} 个账户、${totalHoldings} 条持仓备份`, 'success');
}

function normalizeImportCode(raw) {
  const q = normText(raw || '').replace(/\.HK$/, '').replace(/^HK/, '');
  if (!/^\d{1,6}$/.test(q)) return '';
  if (state.universeMap.has(q)) return q;
  if (q.length <= 5 && state.universeMap.has(q.padStart(5, '0'))) return q.padStart(5, '0');
  if (state.universeMap.has(q.padStart(6, '0'))) return q.padStart(6, '0');
  return '';
}

function normalizeImportedHoldings(rawHoldings, onSkip) {
  const holdings = [];
  const seen = new Set();
  (Array.isArray(rawHoldings) ? rawHoldings : []).forEach((item) => {
    const code = normalizeImportCode(item && item.code);
    const shares = Math.round(Number(item && item.shares));
    const rawCost = item && item.cost != null && item.cost !== '' ? Number(item.cost) : null;
    if (!code || !Number.isFinite(shares) || shares <= 0 || seen.has(code)) {
      if (onSkip) onSkip();
      return;
    }
    seen.add(code);
    holdings.push({ code, shares, cost: rawCost != null && Number.isFinite(rawCost) && rawCost > 0 ? rawCost : null });
  });
  return holdings;
}

function uniqueWalletName(base, used) {
  const clean = String(base || '').trim().slice(0, 24) || '账户';
  let name = clean;
  let n = 2;
  while (used.has(name)) {
    const suffix = ` (${n})`;
    name = clean.slice(0, 24 - suffix.length) + suffix;
    n += 1;
  }
  used.add(name);
  return name;
}

async function handleImportFile(e) {
  const input = e.target;
  const file = input.files && input.files[0];
  input.value = '';
  if (!file) return;
  if (!state.universeReady) { toast('股票列表还在加载，请稍候再导入备份', 'error'); return; }
  if (file.size > 1024 * 1024) { toast('备份文件过大，无法导入', 'error'); return; }
  try {
    const parsed = JSON.parse(await file.text());
    const fallbackTax = (targetWallet() && targetWallet().tax) || { ...DEFAULT_TAX };
    const usedNames = new Set();
    const importedWallets = [];
    let skipped = 0;
    const countSkip = () => { skipped += 1; };

    if (parsed && Array.isArray(parsed.wallets)) {
      parsed.wallets.forEach((rawWallet) => {
        if (!rawWallet) return;
        const holdings = normalizeImportedHoldings(rawWallet.holdings, countSkip);
        importedWallets.push({
          id: genWalletId(),
          name: uniqueWalletName(rawWallet.name, usedNames),
          holdings,
          tax: normalizeTax(rawWallet.tax, fallbackTax),
        });
      });
    } else {
      const rawHoldings = Array.isArray(parsed) ? parsed : (parsed && parsed.holdings);
      if (!Array.isArray(rawHoldings)) throw new Error('文件里没有持仓数据');
      const holdings = normalizeImportedHoldings(rawHoldings, countSkip);
      importedWallets.push({
        id: genWalletId(),
        name: uniqueWalletName('默认账户', usedNames),
        holdings,
        tax: normalizeTax(parsed && parsed.tax, fallbackTax),
      });
    }

    const totalHoldings = importedWallets.reduce((sum, w) => sum + w.holdings.length, 0);
    if (!importedWallets.length || !totalHoldings) throw new Error('没有找到可导入的有效持仓');

    state.wallets = importedWallets;
    state.activeWalletId = 'all';
    state.lastWalletId = importedWallets[0].id;
    state.expanded.clear();
    state.stocks = {};
    saveWallets();
    render();
    loadStocks(allWalletCodes());
    window.scrollTo({ top: 0, behavior: 'smooth' });
    toast(`已导入 ${importedWallets.length} 个账户、${totalHoldings} 条持仓备份${skipped ? `，忽略 ${skipped} 条无效记录` : ''}`, 'success');
  } catch (err) {
    toast(`导入失败：${err && err.message ? err.message : '备份文件格式不正确'}`, 'error');
  }
}

function bindGlobalEvents() {
  document.addEventListener('click', handleGlobalClick);
  document.addEventListener('change', handleChange);
  const importInput = $('#importFileInput');
  if (importInput) importInput.addEventListener('change', handleImportFile);
  document.addEventListener('submit', handleSubmit);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && state.modal) closeModal();
  });
  window.addEventListener('paste', handlePaste);
}

/* ============ 弹窗通用 ============ */
function closeModal() {
  if (state.manualAbort) {
    try { state.manualAbort.abort(); } catch (err) { /* ignore */ }
    state.manualAbort = null;
  }
  if (state.ocr && state.ocr.imageUrl && state.ocr.imageUrl.startsWith('blob:')) {
    try { URL.revokeObjectURL(state.ocr.imageUrl); } catch (err) { /* ignore */ }
  }
  state.modal = null;
  state.ocr = null;
  renderModal();
}

function renderModal() {
  const root = $('#modalRoot');
  if (!root) return;
  if (!state.modal) {
    root.innerHTML = '';
    document.body.classList.remove('modal-open');
    return;
  }
  document.body.classList.add('modal-open');
  if (state.modal.type === 'upload') {
    root.innerHTML = buildUploadModalHtml();
    bindUploadModal();
  } else if (state.modal.type === 'manual') {
    root.innerHTML = buildManualModalHtml();
    bindManualModal();
  } else if (state.modal.type === 'tax') {
    root.innerHTML = buildTaxModalHtml();
  } else if (state.modal.type === 'wallets') {
    root.innerHTML = buildWalletsModalHtml();
  }
}

function modalCloseBtn() {
  return `<button class="modal-close" type="button" data-action="close-modal" aria-label="关闭弹窗"><svg class="icon"><use href="#i-close"></use></svg></button>`;
}

function walletSelectHtml(id, selectedId, attrs = '') {
  const selected = walletById(selectedId) ? selectedId : (targetWallet() ? targetWallet().id : '');
  return `<select id="${id}" class="wallet-select" data-role="wallet-select" ${attrs}>${state.wallets.map((w) => `<option value="${esc(w.id)}"${w.id === selected ? ' selected' : ''}>${esc(w.name)}</option>`).join('')}</select>`;
}

function openUploadModal() {
  const wallet = targetWallet();
  state.modal = { type: 'upload' };
  state.ocr = { step: 'idle', imageUrl: '', imageName: '', rows: [], error: '', pickerIdx: null, activeIndex: -1, suggestions: [], walletId: wallet ? wallet.id : '' };
  renderModal();
  if (!state.universeReady && !state.universeLoading) loadUniverse();
}

function openManualModal() {
  const wallet = targetWallet();
  state.modal = { type: 'manual', walletId: wallet ? wallet.id : '' };
  renderModal();
  if (!state.universeReady && !state.universeLoading) loadUniverse();
}

function openTaxModal() {
  const wallet = targetWallet();
  state.modal = { type: 'tax', walletId: wallet ? wallet.id : '' };
  renderModal();
}

function openWalletsModal() {
  state.modal = { type: 'wallets', confirmDeleteId: null };
  renderModal();
  setTimeout(() => { const input = $('#walletNewName'); if (input) input.focus(); }, 30);
}

function selectWallet(id) {
  if (id !== 'all' && !walletById(id)) return;
  state.activeWalletId = id;
  if (id !== 'all') state.lastWalletId = id;
  saveWallets();
  if (state.modal && state.modal.type === 'wallets') closeModal();
  render();
}

function createWallet(rawName) {
  const name = String(rawName || '').trim().slice(0, 24);
  if (!name) { toast('请输入账户名称', 'error'); return null; }
  if (state.wallets.some((w) => w.name === name)) { toast('已有同名账户，请换一个名称', 'error'); return null; }
  const base = targetWallet();
  const wallet = {
    id: genWalletId(),
    name,
    holdings: [],
    tax: base ? { ...base.tax } : { ...DEFAULT_TAX },
  };
  state.wallets.push(wallet);
  state.activeWalletId = wallet.id;
  state.lastWalletId = wallet.id;
  saveWallets();
  return wallet;
}

function askDeleteWallet(id) {
  const wallet = walletById(id);
  if (!wallet) return;
  if (state.wallets.length <= 1) { toast('至少需要保留一个账户', 'error'); return; }
  if (!state.modal || state.modal.type !== 'wallets') return;
  state.modal.confirmDeleteId = id;
  renderModal();
}

function deleteWallet(id) {
  if (state.wallets.length <= 1) { toast('至少需要保留一个账户', 'error'); return; }
  const wallet = walletById(id);
  if (!wallet) return;
  state.wallets = state.wallets.filter((w) => w.id !== id);
  if (state.activeWalletId === id) state.activeWalletId = 'all';
  if (state.lastWalletId === id) state.lastWalletId = '';
  Array.from(state.expanded).forEach((key) => { if (key.startsWith(`${id}:`)) state.expanded.delete(key); });
  saveWallets();
  if (state.modal && state.modal.type === 'wallets') state.modal.confirmDeleteId = null;
  renderModal();
  render();
  toast(`已删除账户「${wallet.name}」${wallet.holdings.length ? `及其 ${wallet.holdings.length} 条持仓` : ''}`);
}

function buildWalletsModalHtml() {
  const rows = state.wallets.map((wallet) => {
    const confirming = state.modal && state.modal.confirmDeleteId === wallet.id;
    const active = state.activeWalletId === wallet.id;
    const canDelete = state.wallets.length > 1;
    return `<div class="wallet-manage-row${active ? ' is-active' : ''}">
      <span class="wallet-avatar">${esc((wallet.name || '账').slice(0, 1))}</span>
      <div class="wallet-manage-main">
        <input class="wallet-name-input" type="text" maxlength="24" value="${esc(wallet.name)}" data-wallet-name data-id="${esc(wallet.id)}" aria-label="账户名称" placeholder="账户名称">
        <div class="wallet-manage-meta">${wallet.holdings.length} 条持仓 · ${esc(taxSummaryTextFor(wallet.tax))}</div>
      </div>
      <div class="wallet-manage-actions">
        ${active
          ? '<span class="wallet-current-tag">当前账户</span>'
          : `<button class="btn btn-ghost btn-sm" type="button" data-action="select-wallet" data-id="${esc(wallet.id)}">查看</button>`}
        ${confirming
          ? `<button class="btn btn-danger-soft btn-sm" type="button" data-action="confirm-delete-wallet" data-id="${esc(wallet.id)}">确认删除</button>
             <button class="btn btn-ghost btn-sm" type="button" data-action="cancel-delete-wallet">取消</button>`
          : `<button class="icon-btn danger" type="button" data-action="delete-wallet" data-id="${esc(wallet.id)}" title="${canDelete ? '删除账户' : '至少保留一个账户'}" aria-label="删除账户 ${esc(wallet.name)}" ${canDelete ? '' : 'disabled'}><svg class="icon"><use href="#i-trash"></use></svg></button>`}
      </div>
    </div>`;
  }).join('');
  return `<div class="modal-overlay">
    <div class="modal modal-md" role="dialog" aria-modal="true" aria-labelledby="walletsModalTitle">
      <div class="modal-head">
        <div class="modal-title-wrap">
          <h2 class="modal-title" id="walletsModalTitle">管理账户</h2>
          <p class="modal-sub">每个账户可以有不同的持仓和税率假设（例如 A 股账户、港股通、香港券商）。顶部「全部账户」可查看跨账户汇总。</p>
        </div>
        ${modalCloseBtn()}
      </div>
      <div class="modal-body">
        <form id="walletCreateForm" class="wallet-create" autocomplete="off">
          <div class="field">
            <label for="walletNewName">新建账户</label>
            <div class="wallet-create-row">
              <input id="walletNewName" name="walletName" type="text" maxlength="24" placeholder="例如：A 股主账户、港股通、富途" autocomplete="off">
              <button class="btn btn-primary" type="submit"><svg class="icon"><use href="#i-plus"></use></svg>新建</button>
            </div>
          </div>
        </form>
        <div class="wallet-manage-list">${rows}</div>
        <p class="tax-note">删除账户会同时移除该账户下的持仓；账户名称可直接点击修改，修改后自动保存。新账户默认沿用当前账户的税率假设，可在「税负假设」中单独调整。</p>
      </div>
      <div class="modal-foot">
        <span class="foot-note">持仓只保存在当前浏览器本地。</span>
        <div class="foot-actions"><button class="btn btn-ghost" type="button" data-action="close-modal">关闭</button></div>
      </div>
    </div>
  </div>`;
}

/* ============ 手动添加弹窗 / 税率弹窗 ============ */
function buildManualModalHtml() {
  return `<div class="modal-overlay">
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="manualModalTitle">
      <div class="modal-head">
        <div class="modal-title-wrap">
          <h2 class="modal-title" id="manualModalTitle">手动添加持仓</h2>
          <p class="modal-sub">输入股票名称或代码，支持 A 股（6 位代码）与港股（5 位代码）。</p>
        </div>
        ${modalCloseBtn()}
      </div>
      <div class="modal-body">
        <form id="manualModalForm" class="modal-form" autocomplete="off" novalidate>
          <div class="field">
            <label for="manualStock">股票名称或代码</label>
            <div class="picker" data-picker="modal">
              <svg class="icon picker-icon"><use href="#i-search"></use></svg>
              <input id="manualStock" class="picker-input" type="text" placeholder="例如：贵州茅台、600519、腾讯控股、00700" autocomplete="off" spellcheck="false" role="combobox" aria-expanded="false">
              <div class="picker-menu" role="listbox" hidden></div>
            </div>
          </div>
          <div class="field-row">
            <div class="field"><label for="manualShares">持股数量（股）</label><input id="manualShares" type="number" min="1" step="1" inputmode="numeric" placeholder="例如 1000"></div>
            <div class="field"><label for="manualCost">成本价（选填）</label><input id="manualCost" type="number" min="0" step="0.001" inputmode="decimal" placeholder="用于计算成本股息率"></div>
          </div>
          <div class="field">
            <label for="manualWallet">归属账户</label>
            ${walletSelectHtml('manualWallet', state.modal && state.modal.walletId)}
          </div>
          <div class="modal-foot" style="padding:8px 0 0;border:none;background:transparent">
            <span class="foot-note">重复添加同一只股票会自动合并股数，并按成本加权。</span>
            <div class="foot-actions">
              <button class="btn btn-ghost" type="button" data-action="close-modal">取消</button>
              <button class="btn btn-primary" type="submit"><svg class="icon"><use href="#i-plus"></use></svg>添加持仓</button>
            </div>
          </div>
        </form>
      </div>
    </div>
  </div>`;
}

function bindManualModal() {
  const formEl = $('#manualModalForm');
  if (!formEl) return;
  if (state.manualAbort) {
    try { state.manualAbort.abort(); } catch (err) { /* ignore */ }
  }
  state.manualAbort = new AbortController();
  setupManualForm({
    formEl,
    pickerEl: $('.picker', formEl),
    inputEl: $('#manualStock'),
    sharesEl: $('#manualShares'),
    costEl: $('#manualCost'),
    onAdded: handleModalAdd,
    signal: state.manualAbort.signal,
  });
  setTimeout(() => { const input = $('#manualStock'); if (input) input.focus(); }, 30);
}

function buildTaxModalHtml() {
  const wallet = (state.modal && walletById(state.modal.walletId)) || targetWallet();
  const tax = wallet ? wallet.tax : DEFAULT_TAX;
  const optionHtml = (type, opt) => `<label class="tax-option">
    <input type="radio" name="${type}Tax" value="${opt.value}" ${Math.abs(opt.value - Number(tax[type])) < 1e-9 ? 'checked' : ''}>
    <span class="radio-mark"></span>
    <span class="tax-option-main">
      <span class="tax-option-title"><span>${esc(opt.label)}</span><span class="tax-option-rate">${esc(opt.rateText)}</span></span>
      <span class="tax-option-desc">${esc(opt.desc)}</span>
    </span>
  </label>`;
  return `<div class="modal-overlay">
    <div class="modal modal-md" role="dialog" aria-modal="true" aria-labelledby="taxModalTitle">
      <div class="modal-head">
        <div class="modal-title-wrap">
          <h2 class="modal-title" id="taxModalTitle">税率假设</h2>
          <p class="modal-sub">每个账户可单独设置 A 股 / 港股税率假设，税后年度股息会按各账户的税率重算。</p>
        </div>
        ${modalCloseBtn()}
      </div>
      <div class="modal-body">
        <form id="taxForm">
          <div class="tax-wallet-bar">
            <div class="tax-wallet-copy"><strong>调整账户</strong><span>切换账户可分别设置不同税率</span></div>
            ${walletSelectHtml('taxWalletSelect', wallet ? wallet.id : '')}
          </div>
          <div class="tax-section">
            <div class="tax-section-head"><h3>A 股现金分红 · 个人所得税</h3><span>按持股期限（先进先出）</span></div>
            <div class="tax-options">${TAX_OPTIONS.a.map((opt) => optionHtml('a', opt)).join('')}</div>
          </div>
          <div class="tax-section">
            <div class="tax-section-head"><h3>港股现金分红 · 红利税</h3><span>按投资渠道</span></div>
            <div class="tax-options">${TAX_OPTIONS.hk.map((opt) => optionHtml('hk', opt)).join('')}</div>
          </div>
          <p class="tax-note">说明：A 股红利税在卖出时按实际持股期限计算，持股超过 1 年暂免；本工具为年度估算，统一按所选档位测算。港股通股息红利按 20% 代扣个人所得税；通过香港券商直接持有，香港不代扣股息税。实际税额以券商扣款及税务机关口径为准。</p>
          <div class="modal-foot" style="padding:14px 0 0;border:none;background:transparent">
            <span class="foot-note">${wallet ? `将保存到账户「${esc(wallet.name)}」` : '修改后立即保存到本机浏览器。'}</span>
            <div class="foot-actions">
              <button class="btn btn-ghost" type="button" data-action="close-modal">取消</button>
              <button class="btn btn-primary" type="submit"><svg class="icon"><use href="#i-check"></use></svg>保存并应用</button>
            </div>
          </div>
        </form>
      </div>
    </div>
  </div>`;
}

/* ============ 截图导入弹窗 ============ */
function buildUploadModalHtml() {
  const ocr = state.ocr || { step: 'idle' };
  const head = (sub) => `<div class="modal-head">
    <div class="modal-title-wrap">
      <h2 class="modal-title" id="uploadModalTitle">截图导入持仓
        <span class="step-dots" aria-hidden="true"><i class="${ocr.step === 'idle' ? 'on' : ''}"></i><i class="${ocr.step === 'scanning' ? 'on' : ''}"></i><i class="${ocr.step === 'review' ? 'on' : ''}"></i></span>
      </h2>
      <p class="modal-sub">${sub}</p>
    </div>
    ${modalCloseBtn()}
  </div>`;

  if (ocr.step === 'idle') {
    return `<div class="modal-overlay">
      <div class="modal modal-lg" role="dialog" aria-modal="true" aria-labelledby="uploadModalTitle">
        ${head('上传券商 App 的持仓页面截图，自动识别股票、持股数量与成本价，支持 A 股与港股。')}
        <div class="modal-body">
          <div class="dropzone modal-drop" id="ocrDropzone" role="button" tabindex="0" aria-label="选择或拖入持仓截图">
            <div class="drop-icon"><svg class="icon"><use href="#i-image"></use></svg></div>
            <div class="drop-title">拖入持仓截图，或点击选择文件</div>
            <div class="drop-sub">支持 PNG / JPG / WebP，单张不超过 10MB · 也可以直接 Ctrl + V 粘贴</div>
          </div>
          <input type="file" id="ocrFileInput" accept="image/png,image/jpeg,image/webp" hidden>
          <div class="ocr-wallet-row">
            <span>导入到账户</span>
            ${walletSelectHtml('ocrWalletSelect', ocr.walletId)}
          </div>
          <div class="ocr-samples">
            <span>没有截图？试试</span>
            <button class="btn btn-ghost btn-sm" type="button" data-action="run-sample" data-sample="sample-holdings.png" data-name="A 股示例截图"><svg class="icon"><use href="#i-image"></use></svg>A 股示例</button>
            <button class="btn btn-ghost btn-sm" type="button" data-action="run-sample" data-sample="sample-holdings-hk.png" data-name="港股示例截图"><svg class="icon"><use href="#i-image"></use></svg>港股示例</button>
          </div>
          <p class="fineprint" style="justify-content:center;margin-top:16px"><svg class="icon"><use href="#i-shield"></use></svg>识别在本机完成；A 股与港股可以混合识别，识别后可逐条核对与修改。</p>
        </div>
        <div class="modal-foot">
          <span class="foot-note">建议上传完整、清晰的持仓列表截图；不要包含敏感的个人信息。</span>
          <div class="foot-actions"><button class="btn btn-ghost" type="button" data-action="close-modal">取消</button></div>
        </div>
      </div>
    </div>`;
  }

  if (ocr.step === 'scanning') {
    return `<div class="modal-overlay">
      <div class="modal modal-lg" role="dialog" aria-modal="true" aria-labelledby="uploadModalTitle">
        ${head('正在本机识别截图内容，请稍候。')}
        <div class="modal-body">
          <div class="ocr-scan">
            <div class="scan-preview">
              <img src="${esc(ocr.imageUrl)}" alt="持仓截图预览">
              <div class="scan-line"></div>
            </div>
            <div class="scan-status">
              <span class="scan-badge"><span class="spinner"></span>正在识别截图</span>
              <h3>正在读取持仓信息…</h3>
              <p>先识别图片中的文字，再匹配股票名称、代码与持股数量，并核对成本价。首次识别会稍慢一些，通常只需几秒钟。</p>
              <div class="scan-steps">
                <div class="scan-step"><svg class="icon"><use href="#i-check"></use></svg>文字识别（RapidOCR 中文模型）</div>
                <div class="scan-step"><svg class="icon"><use href="#i-check"></use></svg>匹配 A 股 / 港股股票名称与代码</div>
                <div class="scan-step"><svg class="icon"><use href="#i-check"></use></svg>解析持股数、成本价并用实时行情交叉核对</div>
              </div>
            </div>
          </div>
        </div>
        <div class="modal-foot">
          <span class="foot-note">${esc(ocr.imageName || '持仓截图')} · 识别期间可以取消，稍后重新上传。</span>
          <div class="foot-actions"><button class="btn btn-ghost" type="button" data-action="close-modal">取消</button></div>
        </div>
      </div>
    </div>`;
  }

  if (ocr.step === 'error') {
    return `<div class="modal-overlay">
      <div class="modal modal-md" role="dialog" aria-modal="true" aria-labelledby="uploadModalTitle">
        ${head('识别没有成功，别担心，可以重试或改为手动录入。')}
        <div class="modal-body">
          <div class="modal-error">
            <div class="error-icon"><svg class="icon"><use href="#i-alert"></use></svg></div>
            <h3>没能识别这张截图</h3>
            <p>${esc(ocr.error || '请换一张更清晰的持仓截图重试，或直接手动录入持仓。')}</p>
            <div class="error-actions">
              <button class="btn btn-primary" type="button" data-action="ocr-reupload"><svg class="icon"><use href="#i-upload"></use></svg>重新上传</button>
              <button class="btn btn-ghost" type="button" data-action="ocr-to-manual"><svg class="icon"><use href="#i-plus"></use></svg>改为手动录入</button>
            </div>
          </div>
        </div>
        <div class="modal-foot">
          <span class="foot-note">识别服务在本机运行；若提示组件缺失，请先安装 requirements.txt 中的依赖。</span>
          <div class="foot-actions"><button class="btn btn-ghost" type="button" data-action="close-modal">关闭</button></div>
        </div>
      </div>
    </div>`;
  }

  // review
  const rows = ocr.rows || [];
  const emptyHtml = `<div class="ocr-empty">
    <svg class="icon"><use href="#i-search"></use></svg>
    <h3>没有识别到完整的持仓行</h3>
    <p>可能是截图不够清晰、不是持仓页面，或列表中包含暂不支持的产品。可以查看左侧原始识别文字，换一张截图，或改为手动录入。</p>
    <div class="error-actions" style="margin-top:14px">
      <button class="btn btn-primary btn-sm" type="button" data-action="ocr-reupload"><svg class="icon"><use href="#i-upload"></use></svg>换一张截图</button>
      <button class="btn btn-ghost btn-sm" type="button" data-action="ocr-to-manual"><svg class="icon"><use href="#i-plus"></use></svg>手动录入</button>
    </div>
  </div>`;
  return `<div class="modal-overlay">
    <div class="modal modal-lg" role="dialog" aria-modal="true" aria-labelledby="uploadModalTitle">
      ${head('请核对识别结果。黄色标记为需要留意的条目，其余条目可以直接修改。')}
      <div class="modal-body">
        <div class="ocr-review">
          <div class="ocr-image-pane">
            <div class="ocr-image-frame"><img src="${esc(ocr.imageUrl)}" alt="持仓截图"></div>
            <div class="ocr-side-actions">
              <button class="btn btn-ghost" type="button" data-action="ocr-reupload"><svg class="icon"><use href="#i-upload"></use></svg>重新上传</button>
            </div>
            <details class="raw-details">
              <summary>查看原始识别文字（${(ocr.result && ocr.result.lines_count) || 0} 行）</summary>
              <pre class="raw-pre">${esc((ocr.result && ocr.result.raw_text) || '')}</pre>
            </details>
          </div>
          <div class="ocr-rows-pane">
            <div class="preview-head">
              <div class="preview-count">识别到 <b>${rows.length}</b> 条持仓</div>
              <label class="ocr-wallet-pick"><span>导入到</span>${walletSelectHtml('ocrWalletSelect', ocr.walletId)}</label>
              <button class="link-btn" type="button" data-action="ocr-reupload">换一张截图</button>
            </div>
            <p class="preview-note" id="ocrExistingNote"></p>
            ${rows.length ? `<div class="preview-cols"><div></div><div>股票（名称 / 代码）</div><div>持股数</div><div>成本价（选填）</div><div></div></div>
            <div class="preview-rows" id="ocrRows">${rows.map(previewRowHtml).join('')}</div>` : emptyHtml}
          </div>
        </div>
      </div>
      <div class="modal-foot">
        <span class="foot-note" id="ocrFootNote"></span>
        <div class="foot-actions">
          <button class="btn btn-ghost" type="button" data-action="close-modal">取消</button>
          <button class="btn btn-primary" type="button" id="ocrConfirmBtn" data-action="ocr-confirm">确认导入</button>
        </div>
      </div>
    </div>
  </div>`;
}

function previewRowHtml(row, idx) {
  const invalid = !row.code || !(Number(row.shares) > 0);
  const needs = row.confidence === 'review' || (row.review_reasons && row.review_reasons.length > 0);
  const display = row.code ? `${row.name} (${row.code})` : '';
  const reasonsHtml = (row.review_reasons || []).map((reason) => `<span class="review-reason"><svg class="icon"><use href="#i-alert"></use></svg>${esc(reason)}</span>`).join('');
  const alts = (row.alternatives || []).filter((alt) => alt.code !== row.code);
  const altHtml = alts.length
    ? `<span class="alt-chips">${alts.slice(0, 2).map((alt) => `<button type="button" class="chip-btn" data-action="ocr-alt-pick" data-idx="${idx}" data-code="${esc(alt.code)}">切换为 ${esc(alt.name)}（${esc(alt.code)} · ${esc(MARKET_LABEL[alt.market] || alt.market)}）</button>`).join('')}</span>`
    : '';
  const notes = (reasonsHtml || altHtml) ? `<div class="preview-notes">${reasonsHtml}${altHtml}</div>` : '';
  return `<div class="preview-row${invalid ? ' invalid' : (needs ? ' needs-review' : '')}" data-idx="${idx}">
    <div class="pr-status"><span class="status-dot" title="${invalid ? '信息不完整' : (needs ? '建议核对' : '已匹配')}"></span></div>
    <div class="pr-field pr-stock-field">
      <div class="picker" data-picker="ocr-${idx}">
        <svg class="icon picker-icon"><use href="#i-search"></use></svg>
        <input class="picker-input ocr-picker-input" type="text" data-idx="${idx}" value="${esc(display)}" placeholder="搜索名称或代码" autocomplete="off" spellcheck="false" aria-label="第 ${idx + 1} 行股票">
        <div class="picker-menu" data-menu-idx="${idx}" hidden></div>
      </div>
    </div>
    <div class="pr-field pr-shares-field"><input class="ocr-shares-input" type="number" min="1" step="1" inputmode="numeric" data-idx="${idx}" value="${row.shares != null ? esc(row.shares) : ''}" placeholder="股数" aria-label="第 ${idx + 1} 行持股数量"></div>
    <div class="pr-field pr-cost-field"><input class="ocr-cost-input" type="number" min="0" step="0.001" inputmode="decimal" data-idx="${idx}" value="${row.cost != null ? esc(row.cost) : ''}" placeholder="选填" aria-label="第 ${idx + 1} 行成本价"></div>
    <button class="icon-btn danger" type="button" data-action="ocr-remove-row" data-idx="${idx}" title="移除这一行" aria-label="移除第 ${idx + 1} 行"><svg class="icon"><use href="#i-trash"></use></svg></button>
    ${notes}
  </div>`;
}

function bindUploadModal() {
  const ocr = state.ocr;
  if (!ocr) return;
  if (ocr.step === 'idle') {
    const drop = $('#ocrDropzone');
    const fileInput = $('#ocrFileInput');
    if (!drop || !fileInput) return;
    drop.addEventListener('click', () => fileInput.click());
    drop.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); }
    });
    fileInput.addEventListener('change', () => {
      const file = fileInput.files && fileInput.files[0];
      if (file) runOcrFile(file);
    });
    ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('dragover'); }));
    ['dragleave', 'dragend'].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove('dragover')));
    drop.addEventListener('drop', (e) => {
      e.preventDefault();
      drop.classList.remove('dragover');
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (file) runOcrFile(file);
    });
  } else if (ocr.step === 'review') {
    updateOcrFooter();
  }
}

function updateOcrFooter() {
  const ocr = state.ocr;
  if (!ocr) return;
  const rows = ocr.rows || [];
  const valid = rows.filter((row) => row.code && Number(row.shares) > 0);
  const btn = $('#ocrConfirmBtn');
  if (btn) {
    btn.disabled = valid.length === 0;
    btn.innerHTML = `<svg class="icon"><use href="#i-check"></use></svg>确认导入 ${valid.length} 条持仓`;
  }
  const footNote = $('#ocrFootNote');
  if (footNote) {
    if (!rows.length) footNote.textContent = '没有可导入的持仓';
    else if (valid.length < rows.length) footNote.textContent = `有 ${rows.length - valid.length} 条缺少股票或持股数，导入时会自动跳过`;
    else footNote.textContent = '导入后可随时在页面上修改持股数与成本价';
  }
  const existingNote = $('#ocrExistingNote');
  if (existingNote) {
    const wallet = walletById(ocr.walletId) || targetWallet();
    const existingCodes = new Set((wallet ? wallet.holdings : []).map((h) => h.code));
    const dup = rows.filter((row) => row.code && existingCodes.has(row.code)).length;
    existingNote.textContent = dup
      ? `其中 ${dup} 只已在「${wallet ? wallet.name : ''}」持仓中，导入后会合并股数并按成本加权。请同时核对黄点标记的条目。`
      : `将导入到「${wallet ? wallet.name : ''}」；请核对股票名称、市场（A 股 / 港股）、持股数与成本价，黄色标记为需要留意的条目。`;
  }
}

function updatePreviewRowDom(idx) {
  const ocr = state.ocr;
  if (!ocr) return;
  const row = ocr.rows[idx];
  const el = $(`#ocrRows .preview-row[data-idx="${idx}"]`);
  if (!row || !el) return;
  const invalid = !row.code || !(Number(row.shares) > 0);
  const needs = row.confidence === 'review' || (row.review_reasons && row.review_reasons.length > 0);
  el.classList.toggle('invalid', invalid);
  el.classList.toggle('needs-review', !invalid && needs);
  const dot = $('.status-dot', el);
  if (dot) dot.title = invalid ? '信息不完整' : (needs ? '建议核对' : '已匹配');
  updateOcrFooter();
}

function renderPreviewRows() {
  const ocr = state.ocr;
  if (!ocr) return;
  const rows = ocr.rows || [];
  if (!rows.length) { renderModal(); return; }
  const container = $('#ocrRows');
  if (!container) { renderModal(); return; }
  container.innerHTML = rows.map(previewRowHtml).join('');
  const countEl = $('.preview-count b');
  if (countEl) countEl.textContent = String(rows.length);
  updateOcrFooter();
}

function closeOcrMenus(exceptIdx = null) {
  $$('#ocrRows .picker-menu').forEach((menu) => {
    if (exceptIdx != null && Number(menu.dataset.menuIdx) === exceptIdx) return;
    menu.hidden = true;
    menu.innerHTML = '';
  });
  if (state.ocr && state.ocr.rows) {
    state.ocr.rows.forEach((row) => { if (row && exceptIdx != null && Number(exceptIdx) !== state.ocr.rows.indexOf(row)) row._activeIndex = -1; });
  }
}

function selectPreviewStock(idx, code) {
  const ocr = state.ocr;
  if (!ocr || !ocr.rows[idx]) return;
  const entry = state.universeMap.get(code);
  if (!entry) return;
  const row = ocr.rows[idx];
  row.code = entry.code;
  row.name = entry.name;
  row.market = entry.market;
  row.currency = curOf(entry.market);
  row.match_type = 'manual';
  row.alternatives = [];
  row.review_reasons = (row.review_reasons || []).filter((reason) => !/同名|名称/.test(reason));
  row.confidence = row.review_reasons.length ? 'review' : 'high';
  row._activeIndex = -1;
  renderPreviewRows();
}

function removePreviewRow(idx) {
  const ocr = state.ocr;
  if (!ocr || !ocr.rows[idx]) return;
  ocr.rows.splice(idx, 1);
  renderPreviewRows();
}

function handleOcrInput(e) {
  const ocr = state.ocr;
  if (!ocr || ocr.step !== 'review' || !e.target) return;
  const target = e.target;
  if (target.classList.contains('ocr-picker-input')) {
    const idx = Number(target.dataset.idx);
    const row = ocr.rows[idx];
    if (!row) return;
    const display = row.code ? `${row.name} (${row.code})` : '';
    if (target.value !== display) {
      row.code = '';
      row.name = '';
      row.market = '';
      row.currency = '';
    }
    row._activeIndex = -1;
    const menu = $(`#ocrRows .picker-menu[data-menu-idx="${idx}"]`);
    if (menu) {
      const suggestions = searchUniverse(target.value);
      row._suggestions = suggestions;
      menu.innerHTML = pickerMenuHtml(suggestions, target.value.trim() ? undefined : '输入名称或代码搜索 A 股 / 港股');
      menu.hidden = false;
    }
    updatePreviewRowDom(idx);
  } else if (target.classList.contains('ocr-shares-input')) {
    const idx = Number(target.dataset.idx);
    const row = ocr.rows[idx];
    if (!row) return;
    const raw = target.value.trim();
    const value = Number(raw);
    row.shares = raw === '' || !Number.isFinite(value) ? null : Math.round(value);
    updatePreviewRowDom(idx);
  } else if (target.classList.contains('ocr-cost-input')) {
    const idx = Number(target.dataset.idx);
    const row = ocr.rows[idx];
    if (!row) return;
    const raw = target.value.trim();
    const value = Number(raw);
    row.cost = raw === '' || !Number.isFinite(value) || value <= 0 ? null : value;
  }
}

function handleOcrFocusIn(e) {
  const ocr = state.ocr;
  if (!ocr || ocr.step !== 'review') return;
  const target = e.target;
  if (!target.classList || !target.classList.contains('ocr-picker-input')) return;
  const idx = Number(target.dataset.idx);
  const row = ocr.rows[idx];
  if (!row || row.code) return;
  const menu = $(`#ocrRows .picker-menu[data-menu-idx="${idx}"]`);
  if (menu) {
    const suggestions = searchUniverse(target.value);
    row._suggestions = suggestions;
    menu.innerHTML = pickerMenuHtml(suggestions, target.value.trim() ? undefined : '输入名称或代码搜索 A 股 / 港股');
    menu.hidden = false;
  }
}

function handleOcrMouseDown(e) {
  const ocr = state.ocr;
  if (!ocr || ocr.step !== 'review' || !e.target.closest) return;
  const item = e.target.closest('#ocrRows .picker-item');
  if (!item) return;
  e.preventDefault();
  const menu = item.closest('.picker-menu');
  if (!menu) return;
  selectPreviewStock(Number(menu.dataset.menuIdx), item.dataset.code);
}

function handleOcrKeyDown(e) {
  const ocr = state.ocr;
  if (!ocr || ocr.step !== 'review' || !e.target.classList || !e.target.classList.contains('ocr-picker-input')) return;
  const idx = Number(e.target.dataset.idx);
  const row = ocr.rows[idx];
  const menu = $(`#ocrRows .picker-menu[data-menu-idx="${idx}"]`);
  if (!row || !menu || menu.hidden) return;
  const suggestions = row._suggestions || [];
  if (e.key === 'ArrowDown' && suggestions.length) {
    e.preventDefault();
    row._activeIndex = ((row._activeIndex == null ? -1 : row._activeIndex) + 1) % suggestions.length;
    $$('.picker-item', menu).forEach((el, i) => el.classList.toggle('active', i === row._activeIndex));
    const activeEl = $$('.picker-item', menu)[row._activeIndex];
    if (activeEl) activeEl.scrollIntoView({ block: 'nearest' });
  } else if (e.key === 'ArrowUp' && suggestions.length) {
    e.preventDefault();
    row._activeIndex = ((row._activeIndex == null ? 0 : row._activeIndex) - 1 + suggestions.length) % suggestions.length;
    $$('.picker-item', menu).forEach((el, i) => el.classList.toggle('active', i === row._activeIndex));
    const activeEl = $$('.picker-item', menu)[row._activeIndex];
    if (activeEl) activeEl.scrollIntoView({ block: 'nearest' });
  } else if (e.key === 'Enter' && suggestions.length) {
    e.preventDefault();
    const pick = suggestions[row._activeIndex >= 0 ? row._activeIndex : 0];
    selectPreviewStock(idx, pick.code);
  } else if (e.key === 'Escape') {
    e.preventDefault();
    menu.hidden = true;
  }
}

function resetOcrToIdle() {
  if (state.ocr && state.ocr.imageUrl && state.ocr.imageUrl.startsWith('blob:')) {
    try { URL.revokeObjectURL(state.ocr.imageUrl); } catch (err) { /* ignore */ }
  }
  const keepWalletId = state.ocr && state.ocr.walletId;
  const wallet = walletById(keepWalletId) || targetWallet();
  state.ocr = { step: 'idle', imageUrl: '', imageName: '', rows: [], error: '', pickerIdx: null, activeIndex: -1, suggestions: [], walletId: wallet ? wallet.id : '' };
  renderModal();
}

function blobToDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('读取图片失败'));
    reader.readAsDataURL(blob);
  });
}

function validateImageFile(file) {
  if (!file) return '没有选择图片';
  const typeOk = /^image\/(png|jpe?g|webp)$/i.test(file.type || '') || /\.(png|jpe?g|webp)$/i.test(file.name || '');
  if (!typeOk) return '仅支持 PNG / JPG / WebP 格式的截图';
  if (file.size > 10 * 1024 * 1024) return '图片超过 10MB，请压缩后再试';
  return '';
}

function handleOcrError(err) {
  if (!state.modal || state.modal.type !== 'upload' || !state.ocr) return;
  state.ocr.step = 'error';
  state.ocr.error = (err && err.message) || '识别失败，请稍后重试';
  renderModal();
}

async function sendOcrRequest(dataUrl) {
  let data;
  try {
    data = await api('/api/ocr', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image: dataUrl }),
    });
  } catch (err) {
    handleOcrError(err);
    return;
  }
  if (!state.modal || state.modal.type !== 'upload' || !state.ocr) return;
  state.ocr.step = 'review';
  state.ocr.result = data;
  state.ocr.rows = (data.rows || []).map((row, i) => ({
    idx: i,
    code: row.code || '',
    name: row.name || '',
    market: row.market || '',
    currency: row.currency || curOf(row.market || ''),
    shares: row.shares != null ? Number(row.shares) : null,
    cost: row.cost != null ? Number(row.cost) : null,
    confidence: row.confidence || 'review',
    review_reasons: row.review_reasons || [],
    alternatives: row.alternatives || [],
    raw_text: row.raw_text || '',
    _activeIndex: -1,
    _suggestions: [],
  }));
  renderModal();
}

async function runOcrFile(file) {
  const error = validateImageFile(file);
  if (error) { toast(error, 'error'); return; }
  if (!state.modal || state.modal.type !== 'upload') openUploadModal();
  if (state.ocr && state.ocr.imageUrl && state.ocr.imageUrl.startsWith('blob:')) {
    try { URL.revokeObjectURL(state.ocr.imageUrl); } catch (err) { /* ignore */ }
  }
  let imageUrl = '';
  try { imageUrl = URL.createObjectURL(file); } catch (err) { imageUrl = ''; }
  const keepWalletId = state.ocr && state.ocr.walletId;
  const wallet = walletById(keepWalletId) || targetWallet();
  state.ocr = { step: 'scanning', imageUrl, imageName: file.name || '持仓截图', rows: [], error: '', walletId: wallet ? wallet.id : '' };
  renderModal();
  try {
    const dataUrl = await blobToDataUrl(file);
    await sendOcrRequest(dataUrl);
  } catch (err) {
    handleOcrError(err);
  }
}

async function runOcrSample(sample, name) {
  if (!state.modal || state.modal.type !== 'upload') openUploadModal();
  if (state.ocr && state.ocr.imageUrl && state.ocr.imageUrl.startsWith('blob:')) {
    try { URL.revokeObjectURL(state.ocr.imageUrl); } catch (err) { /* ignore */ }
  }
  const keepWalletId = state.ocr && state.ocr.walletId;
  const wallet = walletById(keepWalletId) || targetWallet();
  state.ocr = { step: 'scanning', imageUrl: `/${sample}`, imageName: name || '示例截图', rows: [], error: '', walletId: wallet ? wallet.id : '' };
  renderModal();
  try {
    const res = await fetch(`/${sample}`);
    if (!res.ok) throw new Error('示例截图加载失败，请上传自己的持仓截图');
    const blob = await res.blob();
    const dataUrl = await blobToDataUrl(blob);
    await sendOcrRequest(dataUrl);
  } catch (err) {
    handleOcrError(err);
  }
}

function confirmOcrImport() {
  const ocr = state.ocr;
  if (!ocr) return;
  const rows = ocr.rows || [];
  const validRows = rows.filter((row) => row.code && Number(row.shares) > 0 && (row.cost == null || Number.isFinite(Number(row.cost))));
  if (!validRows.length) {
    toast('请至少补全一条持仓的股票与持股数量', 'error');
    return;
  }
  const skipped = rows.length - validRows.length;
  const wallet = walletById(ocr.walletId) || targetWallet();
  if (!wallet) return;
  const codes = [];
  validRows.forEach((row) => {
    mergeHolding(wallet.id, row.code, row.shares, row.cost);
    codes.push(row.code);
  });
  closeModal();
  render();
  loadStocks(codes);
  window.scrollTo({ top: 0, behavior: 'smooth' });
  toast(`已导入 ${validRows.length} 条持仓到「${wallet.name}」${skipped ? `，跳过 ${skipped} 条不完整记录` : ''}`, skipped ? '' : 'success');
}

function handlePaste(e) {
  const items = (e.clipboardData && e.clipboardData.items) || [];
  let file = null;
  for (const item of items) {
    if (item.kind === 'file' && item.type && item.type.indexOf('image/') === 0) {
      file = item.getAsFile();
      break;
    }
  }
  if (!file) return;
  e.preventDefault();
  if (state.modal && state.modal.type === 'upload' && state.ocr && state.ocr.step === 'scanning') return;
  if (!state.modal || state.modal.type !== 'upload') openUploadModal();
  runOcrFile(file);
}

/* ============ 初始化 ============ */
function bindInlineArea() {
  const formEl = $('#inlineManualForm');
  if (formEl) {
    setupManualForm({
      formEl,
      pickerEl: $('.picker', formEl),
      inputEl: $('#inlineStock'),
      sharesEl: $('#inlineShares'),
      costEl: $('#inlineCost'),
      onAdded: handleInlineAdd,
    });
  }
  const drop = $('#inlineDropzone');
  const fileInput = $('#inlineFileInput');
  if (drop && fileInput) {
    drop.addEventListener('click', () => fileInput.click());
    drop.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); }
    });
    fileInput.addEventListener('change', () => {
      const file = fileInput.files && fileInput.files[0];
      fileInput.value = '';
      if (!file) return;
      if (!state.modal || state.modal.type !== 'upload') openUploadModal();
      runOcrFile(file);
    });
    ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('dragover'); }));
    ['dragleave', 'dragend'].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove('dragover')));
    drop.addEventListener('drop', (e) => {
      e.preventDefault();
      drop.classList.remove('dragover');
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!file) return;
      if (!state.modal || state.modal.type !== 'upload') openUploadModal();
      runOcrFile(file);
    });
  }
}

function init() {
  loadLocal();
  bindGlobalEvents();
  bindInlineArea();
  document.addEventListener('input', handleOcrInput);
  document.addEventListener('focusin', handleOcrFocusIn);
  document.addEventListener('mousedown', handleOcrMouseDown);
  document.addEventListener('keydown', handleOcrKeyDown);
  render();
  loadMeta();
  loadUniverse();
  const codes = allWalletCodes();
  if (codes.length) loadStocks(codes);
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
else init();

