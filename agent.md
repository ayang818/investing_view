# 股息簿 · 开发交接与更新指南

本文档面向后续接手开发的 Agent / 开发者。开始修改前请先读完本文件，重点是「更新 App 的标准流程」与「不要破坏用户数据」两节。

## 1. 项目是什么

「股息簿」是一个本地运行的 A 股 + 港股持仓年度股息计算器：

- 录入方式：上传 / 拖拽 / 粘贴持仓截图（本地 OCR 识别，核对后导入）或手动搜索股票录入。
- 多账户（钱包）：可新建多个账户分别保存持仓与税率假设（如 A 股账户、港股通、香港券商）；顶部账户栏可切换单账户，或选择「全部账户」查看跨账户聚合汇总（汇总卡片、账户总览卡片、分账户持仓分组、跨账户合并的股息构成）。
- 计算口径：近 12 个月已实施现金分红（TTM）× 持股数，折算为人民币；默认扣除红利税（A 股 10%、港股通 20%，可在页面「税负假设」中切换），默认展示税后口径。
- 展示：汇总卡片（税后年度股息、税前、预估红利税、综合税负、税后组合股息率、总市值、月均税后股息）、持仓明细（含单股市值、成本、TTM 每股分红、税后股息率、税后年度股息，可展开明细）、年度股息构成图、历年股息图。
- 桌面 App：原生窗口（Windows 用 pywebview + Edge WebView2，macOS 用 pywebview + Cocoa/WKWebView），自动启动本机 HTTP 服务，关闭窗口自动停止服务。

## 2. 文件地图

| 路径 | 作用 |
| --- | --- |
| `server.py` | Python 标准库 `ThreadingHTTPServer`；接口 `/api/meta`、`/api/universe`、`/api/stock?code=&refresh=1`、`/api/screener`、`POST /api/ocr`；托管 `static/` 静态文件。`QuietHTTPServer` 为去噪子类。`BASE_DIR` / `STATIC_DIR` 为全局变量，桌面版会重写。 |
| `market.py` | 股票列表、行情、汇率、A/港股分红抓取与 TTM/年度股息计算、选股筛选快照/历史分位、缓存。 |
| `ocr_holdings.py` | RapidOCR 持仓截图识别：识别股票名称/代码/股数/成本，返回预览行。 |
| `static/index.html` | 页面骨架：顶栏、空状态引导、示例按钮、页脚（含导出/导入备份）。 |
| `static/app.js` | 全部前端逻辑：状态、本地存储、接口调用、组合计算、渲染、弹窗、OCR 预览编辑、备份导出/导入。无构建步骤。 |
| `static/styles.css` | 全部样式与响应式断点（1279 / 960 / 800 / 520px）。 |
| `static/sample-holdings.png`、`sample-holdings-hk.png` | A 股、港股示例持仓截图，用于 OCR 自测与空状态示例。 |
| `desktop.py` | 桌面版入口（Windows / macOS）：单实例、本地服务、pywebview 窗口、数据目录、日志、关闭清理。 |
| `android/` | Android 工程（Chaquopy + 系统 WebView + 本地 Python 服务）：`app/src/main/java/.../MainActivity.java` 启动服务并加载 `http://127.0.0.1:8000/`；`app/src/main/python/android_boot.py` 配置 `DIVIDEND_PLATFORM=android` 并启动/停止 `server.py`；`app/build.gradle` 配置 Python 3.11、ABI（arm64-v8a / armeabi-v7a）与发布签名；`app/src/main/res` 为图标/主题/网络安全配置；`sync_python.sh` / `sync_python.ps1` 把根目录 `server.py`、`market.py`、`static/` 同步到 `android/app/src/main/python/`（生成文件不入库）。 |
| `.github/workflows/build-android.yml` | Android 自动构建流水线：同步 Python 源 → Gradle 构建 release APK → 上传 `DividendLedger-Android` artifact；推送 `v*` 标签时自动创建/更新 GitHub Release 并上传 `DividendLedger-<版本>-android.apk`。 |
| `build_app.ps1` | Windows 一键打包（PyInstaller onedir）并可 `-Install` 安装到本机 + 创建桌面/开始菜单快捷方式。 |
| `build_mac.sh` | macOS 一键打包脚本（仅能在 macOS 上运行）：生成 `dist/DividendLedger.app`、ad-hoc 签名与 `dist/release/DividendLedger-<版本>-macOS-<arch>.dmg`。 |
| `.github/workflows/build-desktop.yml` | GitHub Actions 桌面端流水线：`prepare` 统一计算版本号与发布标签 → `build-windows` 生成 Inno Setup 安装包、`build-macos` 生成 DMG，分别上传 `DividendLedger-Windows` / `DividendLedger-macOS` artifact → `publish-release` 在 `v*` 标签或手动 `release_tag` 时把 exe + dmg 上传到同一 GitHub Release → `record-status` 把结果写入 `ci-status` 分支的 `desktop-ci-<run_id>.json`。推送到 `main` 命中 paths 触发构建但不发布。 |
| `packaging/make_icon.py` | 用 Pillow 生成 `assets/app.ico`、`assets/app.icns`、`assets/app-icon.png`、`assets/app-preview.png` 以及 Android `mipmap-*/ic_launcher.png`。 |
| `requirements.txt` | OCR + 桌面版运行/打包依赖。 |
| `build/`、`dist/`、`__pycache__/` | 构建产物/缓存，不要手改，可由 `build_app.ps1` 重新生成。 |

## 3. 运行方式

```powershell
# 安装依赖（已有环境可跳过）
python -m pip install -r requirements.txt

# 浏览器开发模式（默认 http://127.0.0.1:8000）
python server.py

# 桌面版开发模式（直接弹出原生窗口；支持 --port / --debug）
python desktop.py
```

## 4. 用户数据在哪里（非常重要）

### 桌面版
- 数据目录：Windows 为 `%LOCALAPPDATA%\DividendLedger\`，macOS 为 `~/Library/Application Support/DividendLedger/`（日志、缓存、WebView 存储、端口设置结构相同）。以下以 Windows 路径为例：
  - `webview\EBWebView\`：App 的 WebView2 本地存储（**持仓、税率、股票列表缓存都在这里**）。
  - `cache\`：后端行情/股票列表缓存（桌面版通过环境变量 `DIVIDEND_CACHE_DIR` 指向这里；浏览器开发模式默认在 `%TEMP%\stock_dividend_cache`）。
  - `logs\app.log`：桌面版日志，排查启动失败先看这里。
  - `settings.json`：App 记住的本地端口（默认 `8000`）。
- 安装目录：`%LOCALAPPDATA%\Programs\DividendLedger\`（`DividendLedger.exe` + 依赖，约 232 MB）。
- 快捷方式：桌面 `股息簿.lnk`、开始菜单 `股息簿.lnk`，指向安装目录的 exe。

### 浏览器开发模式
数据在该浏览器访问 `http://127.0.0.1:8000` 的 localStorage 里，与桌面版独立。两边可通过页脚「导出持仓备份 / 导入备份」迁移（新版 JSON：`{app, version: 2, exportedAt, activeWalletId, wallets: [{id, name, holdings, tax}], holdings, tax}`，其中顶层 `holdings`/`tax` 为兼容旧版的当前账户镜像；导入同时兼容旧版 v1 备份）。

### localStorage 键名与结构（`static/app.js` 顶部）
- `dividend_wallets_v1`：`{ version: 1, activeId: "all" | "<walletId>", wallets: [{ id, name, holdings: [{ code, shares, cost, fee }], tax: { a, hk } }] }`（多账户主存储；`fee` 为可选的手动覆盖年化持有费率 %，null/缺省则用后端自动费率；首次启动若不存在，会从旧键 `dividend_holdings_v1` + `dividend_tax_v1` 自动迁移为「默认账户」，旧键保留不删）
- `dividend_holdings_v1` / `dividend_tax_v1`：旧版单钱包数据，仅用于迁移兼容，不再写入
- `dividend_universe_v2`：股票列表缓存（带日期，当天有效）
- 税率：小数；A 股可选 0 / 0.10 / 0.20；港股可选 0 / 0.20；每个账户独立保存。

### 更新 App 时的数据安全规则
1. **不要删除或清空 `%LOCALAPPDATA%\DividendLedger\webview`**；重装/更新只覆盖 `Programs\DividendLedger`，用户数据会自动保留。
2. **不要随意修改默认端口 `8000` 或改变访问 origin**（`http://127.0.0.1:8000`）。localStorage 按 origin 隔离，换端口会导致旧持仓「消失」。如确需迁移，必须在前端加导入/兼容逻辑。
3. 修改 localStorage 键名/数据结构时，必须写兼容读取或迁移逻辑；不要直接丢弃旧数据。
4. `desktop.py` 启动时若发现 `8000–8019` 端口上有 `Server: DividendDesk/` 开头的本程序服务，会直接复用该端口；这套复用逻辑依赖 `/api/meta` 的 `Server` 头与返回结构，不要随意改动。
5. 备份导出/导入功能不要删；这是用户数据迁移和防丢的唯一内置通道。

## 5. 更新并重新安装 App 的标准流程

> 修改代码后必须重新打包安装，桌面快捷方式启动的才是新版本。

1. **关闭正在运行的「股息簿」窗口**（任务栏/窗口右上角关闭即可；关闭后本地服务会自动停止）。不要留着旧进程，否则安装目录的 exe/依赖可能被占用导致复制失败。
2. 开发阶段可先用 `python server.py` 或 `python desktop.py` 验证功能。
3. 重新打包并安装（在项目根目录执行）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_app.ps1 -Install
```

- 只打包不安装：去掉 `-Install`，产物在 `dist\DividendLedger\`。
- 脚本会：PyInstaller 打包 → `robocopy /MIR` 覆盖 `%LOCALAPPDATA%\Programs\DividendLedger` → 重建桌面和开始菜单快捷方式「股息簿」。
- 用户数据目录 `%LOCALAPPDATA%\DividendLedger` 不受影响。

4. 从桌面快捷方式启动，做一次回归检查：空状态、加载示例、添加持仓、切换税率、展开明细、OCR 示例图、导出/导入备份、关闭窗口后服务停止（端口释放）。

### macOS 打包（`build_mac.sh`）

- **PyInstaller 不支持跨平台**：macOS 的 `.app` / DMG 必须在 macOS 上构建（本机 Mac 或 GitHub Actions 的 `macos-latest` Apple Silicon runner；`macos-14` 标签在当前托管环境已不可用，不要改回去）。
- 本机构建：`python3 -m pip install -r requirements.txt && ./build_mac.sh 1.0.0`（`PYTHON=/path/to/python3` 可指定解释器）。
- 云端构建（Windows + macOS 一起打包）：推送到 `main`（命中 workflow 的 paths 过滤）或推送 `v*` 标签会自动触发；也可在 GitHub 仓库 Actions 中手动运行 `Build Desktop Apps`。完成后从运行记录的 Artifacts 下载 `DividendLedger-Windows`（Setup exe）与 `DividendLedger-macOS`（DMG）。Windows 任务运行在 `windows-latest`，会重新执行 `build_app.ps1` 与 `build_installer.ps1`，若 runner 未预装 Inno Setup 会自动 `choco install innosetup`。
- 脚本使用 `--windowed --name DividendLedger --icon assets/app.icns --hidden-import webview.platforms.cocoa`，把 Info.plist 的显示名改为「股息簿」，并做 ad-hoc 签名（`codesign --sign -`）；首次打开需右键「打开」或移除 quarantine 属性。
- macOS 用户数据在 `~/Library/Application Support/DividendLedger/`，覆盖升级 `.app` 不影响该目录。
- 改动依赖或新增静态资源时，同步更新 `build_mac.sh` 的 `--hidden-import` / `--add-data` 与 `build_app.ps1`。

### Android 构建与发布（`android/`）

- **架构**：Android 不是重写前端，而是用 Chaquopy 在 App 内运行同一份 `server.py` + `market.py`，系统 WebView 加载 `http://127.0.0.1:8000/`；页面数据（localStorage）保存在 App 内部 WebView 存储中，卸载 App 会清除，需通过页脚导出备份。
- **能力差异**：Android 未打包 OCR/ONNX 依赖，`server.py` 导入 `ocr_holdings` 失败会自动降级；`/api/meta` 返回 `platform: "android"` 与 `capabilities.ocr: false`，前端据此通过 `body.no-ocr` 隐藏截图上传入口并改写引导文案。WebView User-Agent 带 `DividendLedgerAndroid/<版本>`，前端 `isAndroidApp()` 可提前识别。
- **原生桥接**：`MainActivity` 通过 `addJavascriptInterface` 暴露 `window.DividendAndroid.saveBackup(filename, content)`，前端 `exportData()` 优先调用它把备份写入系统「下载/DividendLedger」；导入备份依赖 `WebChromeClient.onShowFileChooser`（系统文件选择器）。返回键调用 `window.__androidBack()`，有弹窗时先关闭弹窗。
- **同步源码**：`android/app/src/main/python/` 下的 `server.py`、`market.py`、`static/` 是由 `android/sync_python.sh`（CI）或 `sync_python.ps1`（Windows）从仓库根目录复制生成的，**不要手改或提交**（已在 `.gitignore` 排除）。改动根目录 Python 或 `static/` 后，记得重新同步再构建。
- **签名与数据保留**：发布签名使用仓库内 `android/app/dividendledger-release.p12`（PKCS12，别名 `dividendledger`，密码默认值见 `android/app/build.gradle`，可用 `RELEASE_STORE_PASSWORD` / `RELEASE_KEY_ALIAS` / `RELEASE_KEY_PASSWORD` 覆盖）。**不要更换签名文件**，否则无法覆盖安装，用户的本地持仓会丢失。
- **构建**：需要 JDK 17、Android SDK（platform 35、build-tools 35.0.0/34.0.0）、Python 3.11（Chaquopy 编译字节码用）；Gradle 使用仓库自带 Wrapper（`android/gradlew`，8.9）。CI 由 `.github/workflows/build-android.yml` 自动完成。本机 Windows 可设置 `JAVA_HOME`、`ANDROID_HOME` 后执行 `android\sync_python.ps1`，再用 `android\gradlew.bat assembleRelease -PBUILD_PYTHON=<python3.11 路径>`（本机 `py -3.11` 不在 PATH 时）构建；产物为 `android/app/build/outputs/apk/release/app-release.apk`。
- **CI 状态**：Android 流水线运行结束（成功或失败）会把状态 JSON 推送到 `ci-status` 分支的 `android-ci-<run_id>.json`（含 `status`、`releaseOutcome` 等）；桌面流水线 `record-status` 写入 `desktop-ci-<run_id>.json`（含 `windows`、`macos`、`publish` 结果）。可用 `git fetch origin ci-status` 后用 `git show origin/ci-status:<文件名>` 查看，便于在没有 GitHub API 凭据时核对构建/发布结果。两个流水线并发写 `ci-status` 时靠 fetch+rebase 重试合并。
- **发版**：推送 `v*` 标签会同时触发 Android 与桌面两条流水线并自动创建/更新同一个 GitHub Release：APK 由 Android 流水线上传，Windows exe 与 macOS DMG 由桌面流水线在两端构建完成后通过 `publish-release` 作业上传（`RELEASE_NOTES.md` 作为发布说明）。`workflow_dispatch` 两条流水线均可手动指定 `version` 与 `release_tag`。Android 版本号通过 `-PVERSION_NAME` / `-PVERSION_CODE` 传入，由 `prepare`/计算步骤从标签统一解析。
- **改动依赖/前端时**：修改根目录 `server.py`、`market.py`、`static/` 后无需改 Android 工程，同步脚本会自动带入；新增根目录 Python 模块时需同步更新 `android/sync_python.sh` 与 `sync_python.ps1` 的复制列表。

### 修改类型对应的注意事项
- **改前端（`static/` 下已有文件）**：直接改，重新打包即可；无需构建工具。
- **新增静态文件**：必须放在 `static/` 内，`build_app.ps1` 已用 `--add-data` 整目录打包。
- **新增 Python 模块**：若未被自动分析到，需在 `build_app.ps1` 的 PyInstaller 命令里加 `--hidden-import`；新数据文件加 `--add-data`；新依赖同时加到 `requirements.txt`，并先在当前 Python 环境安装。
- **改了 `assets/app.ico` 的生成方式**：运行 `python packaging\make_icon.py` 重新生成，再打包。
- **改 `desktop.py` / pywebview 配置**：保持 `private_mode=False`、`storage_path=%LOCALAPPDATA%\DividendLedger\webview`（否则 localStorage 不持久化）；导出能弹「另存为」依赖 `webview.settings["ALLOW_DOWNLOADS"] = True` 和 pywebview 自带的 `DownloadStarting` 处理。
- **`build_app.ps1` 含中文**：PowerShell 5 读取无 BOM 的 UTF-8 脚本会乱码报错。当前文件已带 UTF-8 BOM；如重写请保留 BOM，或用 `-Encoding UTF8` 重写后加 BOM。

## 6. 关键实现与易踩坑点

### 数据源（`market.py`）
- A 股列表：新浪 `Market_Center.getHQNodeData`（node=hs_a，并行分页），东方财富为备；A 股基金列表：新浪同一接口 `node=etf_hq_fund`（ETF）与 `node=lof_hq_fund`（LOF），行内带 `isFund: true`、`type: "ETF"/"LOF"`；港股列表：新浪 `HK_StockService.getHKStockList` 取代码 + `hq.sinajs.cn` 批量取中文简称（过滤 `code < 10000` 且非 `04` 开头）。
- A 股基金分红：天天基金 F10 `https://fundf10.eastmoney.com/fhsp_{code}.html` 解析分红送配表格（每 10 份派现金 → 每股）；港股 ETF 分红：东方财富港股分红为空时回退 Yahoo Finance chart `events=div`，并按 `meta.instrumentType == "ETF"` 识别基金。
- A 股基金费率：天天基金 F10 基本概况 `https://fundf10.eastmoney.com/jbgk_{code}.html` 解析管理费率、托管费率、销售服务费率（年化 %），`get_fund_fee_cached` 内存 + 磁盘缓存（`fund_fees.json`，7 天），随 `/api/stock` 以 `fee: {management, custody, salesService, total, source}` 返回；港股 ETF 无自动费率（`fee: null`）。
- 历史分位：价格历史优先 Yahoo Finance 日线（A 股 / 港股 / ETF 通用），不足时依次回退新浪日线（约 1023 日，支持 LOF）、腾讯前复权日线、东方财富 K 线；A 股 PE/PB 取东方财富 `RPT_VALUEANALYSIS_DET` 每日估值（约 2018 年起）；港股 PE/PB 按 `RPT_HKF10_FN_MAININDICATOR` 的 `EPS_TTM`/`BPS` 与价格近似；股息率分位按 TTM 每股分红 / 收盘价滚动计算；基金 / ETF 不提供个股 PE/PB 分位，提供股息率与价格分位。
- 选股筛选：`market.get_screener_snapshot(scope)` 生成并磁盘缓存 12 小时全市场快照（`screener_*.json`，缓存带版本号 `_SCREENER_CACHE_VERSION`，改字段时递增）。A 股股票/基金价格、PE/PB、股息率来自腾讯批量行情 `qt.gtimg.cn`（A 股字段 39=PE、46=PB、44=市值亿、64=股息率%；港股 39=PE、47=股息率%、63=类型 GP/GP-FUND）；A 股基金 TTM 每份分红来自天天基金分红列表接口 `funddataIndex_Interface.aspx?dt=8&year=YYYY`（按除息日近 365 天累计）；港股 PE/PB 用 `RPT_HKF10_FN_MAININDICATOR` 批量取最近一期 EPS_TTM/BPS；港股 ETF/REITs 分红用 Yahoo chart（近 400 天）计算 TTM。`screen_stocks(params)` 先按当前指标过滤排序，再对前 `eval_limit` 只（默认 60，最大 120）调用 `get_stock` 计算历史分位，支持 1/3/5/10 年分位条件与排序；`scope=all` 会并行合并四类快照。
- 行情：新浪 `hq.sinajs.cn` 为主，东方财富 `push2.eastmoney.com/api/qt/stock/get` 为备（A 股 secid 前缀 `1.`/`0.`，港股 `116.`+5 位代码）。
- 汇率：新浪 `fx_shkdcnh` / `fx_susdcnh` 为主，东方财富 `133.HKDCNH` / `133.USDCNH` 为备，静态兜底 0.9 / 7.1。
- A 股分红：东方财富 `RPT_SHAREBONUS_DET`，`PRETAX_BONUS_RMB` 是每 10 股税前派现，`dps = /10`；按 `EX_DIVIDEND_DATE` 近 365 天计算 TTM。
- 港股分红：东方财富 `RPT_HKF10_MAIN_DIVBASIC`（`(SECURITY_CODE="00700")(IS_BFP="0")`），从 `PLAN_EXPLAIN` 解析每股现金股息。
  - 必须排除实物分派（如腾讯曾每 10 股派 1 股美团，不能把「相当于 18.13 港元」当成现金股息）；
  - 支持「每股派人民币 X 元（相当于港币 Y 元）」、美元/港元双币种、人民币/美元按汇率折算；
  - 无分红记录时接口可能返回 `success:false`，要返回空列表，不能报错。
- 缓存：`market.py` 内存 + 磁盘缓存（`DIVIDEND_CACHE_DIR`，默认 `%TEMP%\stock_dividend_cache`）；`refresh=1` 绕过缓存。A/H 列表独立失败时可合并旧缓存。
- HTTPS 证书：`market._ssl_context()` 会依次加载 `certifi` 证书包、打包目录内 `cacert.pem` 与 macOS/Linux 系统证书（如 `/etc/ssl/cert.pem`），避免 macOS 打包版报 `CERTIFICATE_VERIFY_FAILED`；打包脚本需保留 `--collect-data certifi`。
- 股票代码：A 股 6 位数字；港股 5 位数字（`normalize_code` 支持 `00700.HK`、`hk00700`、不足 5 位补零）。同名 A/H 股（招商银行、中国神华、中国移动、中国平安等）由前端/OCR 根据截图中的 `HK$`/港股字样提示确认市场。
- 前端搜索排序曾修过「搜 `00700` 先出 A 股 `000700`」：精确匹配必须排在补零匹配之前，改 `searchUniverse` 时注意保持。

### 截图 OCR（`ocr_holdings.py`）
- RapidOCR（`rapidocr_onnxruntime==1.2.3`）本地推理，首次加载约 2–5 秒；`server._warm_up()` 会预热。
- `recognize_holdings(image_bytes)` 返回 `{rows, raw_text, lines_count, image, elapsedMs}`；每行包含股票代码/名称/股数/成本/置信度/是否需复核等信息，前端在导入前弹窗供用户修改/删除/切换市场。
- 两张示例图自测：
  - `static/sample-holdings.png`：贵州茅台 600519(100@1420)、招商银行 600036(2000@35.2)、长江电力 600900(2000@24.8)、中国神华 601088(1000@36.5)、格力电器 000651(600@33.8)；
  - `static/sample-holdings-hk.png`：腾讯控股 00700(200@310.5)、汇丰控股 00005(400@105.2)、中国移动 00941(400@72.3)、美团-W 03690(200@80.1)、阿里巴巴-W 09988(100@76.2)。
- 识别依赖截图版式；改动解析逻辑后务必用这两张图及真实截图回归。

### 前端（`static/app.js`）
- 计算全在前端：`calcPortfolio()` 按当前视图（`activeWalletId === 'all'` 聚合全部账户，或单个账户）产出 `rows / totals / walletStats / walletGroups / yearTotals / composition`；行数据含 `key（walletId:code）、walletId、walletName、grossCny、taxCny、netCny、mvNative、mvCny、netYield、grossYield、costYieldNet、annualMap` 等。基金额外有 `feeRate（年化 %，手动 holding.fee 优先于 data.fee.total）、feeSource、annualFeeNative（市值 × 费率）、netAfterFeeNative / netAfterFeeCny / netAfterFeeYield`；`totals` 另含 `feeCny、netAfterFeeCny、netAfterFeeYield、fundFeeCount`。`expanded` 用 `key`，编辑/删除持仓通过 `data-wallet` + `data-code` 定位账户。
- 聚合视图下：汇总卡片为全部账户合计；`账户总览` 卡片展示每个账户的税后年度股息、市值、占比并可点击下钻；持仓明细按账户分组并显示分组小计；股息构成按股票代码跨账户合并；同一只股票可同时存在于多个账户。
- 主口径为税后人民币：汇总、构成图、历年图、明细合计全部用税后；表格内单只股票金额用本币（¥ / HK$），港股同时给折合人民币。
- 「持仓市值」列：行内输入框以「万」为单位直接编辑（`data-field="mv"`），提交后按现价折算持股数并四舍五入到整数股（不足 1 股报错），随后按新持股数重算市值、股息与成本股息率，toast 提示折算股数与实际市值；无现价时退化为纯文本展示。`fmtMarketValue(value, currency)` 在 ≥1 万时显示「x.xx 万」，否则精确到分；港股副行显示人民币折算；展开明细显示精确本币金额与人民币折算。
- 表格为 8 列（股票 / 持股数 / 现价·成本 / 持仓市值 / 近12月每股分红 / 税后股息率 / 年度股息（税后）/ 操作），桌面端列宽按 800px 内容宽度调过，调整列或文案时注意 1280px 宽度下不能溢出；≤800px 自动切换为卡片布局。
- 表格内持股数、成本价、持仓市值均可直接编辑（`data-field="shares"` / `data-field="cost"` / `data-field="mv"`，`handleChange` 处理）；成本与市值输入框不要削弱虚线可编辑提示。
- OCR 预览的股票下拉通过全局 `input`/`focusin`/`mousedown`/`keydown` 委托处理，改选择器时注意 `closeOcrMenus()` 在点击外部时关闭。
- 导出/导入：`exportData()` 用 Blob + `<a download>`；桌面版由 pywebview 弹「另存为」保存。`handleImportFile()` 读取 JSON，兼容多账户 v2 与旧版 v1 备份，校验/规范化代码、账户内去重，替换全部账户与税率（不弹 `confirm`，通过 toast 提示结果）。

### 桌面壳（`desktop.py`）
- Windows：依赖 Edge WebView2 Runtime（Win10/11 通常自带），`gui="edgechromium"`，单实例用命名互斥体 `Local\DividendLedger.SingleInstance`，重复启动会尝试聚焦已打开窗口（按窗口标题 `股息簿`），窗口尺寸用 `SystemParametersInfoW(SPI_GETWORKAREA)`。
- macOS：使用系统 WebKit（pywebview Cocoa 后端，依赖 `requirements.txt` 里的 `pywebview` 自动拉取的 pyobjc），`gui="cocoa"`，单实例用 `~/Library/Application Support/DividendLedger/app.lock` 上的 `fcntl.flock` 文件锁，错误提示用 `osascript`，窗口尺寸用 `NSScreen.visibleFrame()`；数据目录为 `~/Library/Application Support/DividendLedger/`。
- 启动顺序：日志 → 数据目录/缓存 → 单实例检查 → 选端口/启服务 → 后台 `_warm_up()` → 创建窗口 → `webview.start(...)` 阻塞 → 窗口关闭后 `shutdown()` 服务并退出。
- 窗口尺寸取工作区 92%、上限 1480×940，并居中（按逻辑像素，避免超出屏幕）。
- 出错时会写入数据目录下的 `logs/app.log`，并尝试弹系统错误框。改平台相关代码时，Windows / macOS 分支都要保留，不要引入顶层 `ctypes.wintypes` 导入（非 Windows 平台会失败）。

## 7. 排查清单

- **App 打不开/白屏**：先看 `%LOCALAPPDATA%\DividendLedger\logs\app.log`；确认 `python desktop.py` 能启动；确认 WebView2 Runtime 存在；`dist\DividendLedger\_internal\static\index.html` 存在。
- **OCR 报 503/超时**：确认 `rapidocr_onnxruntime` 模型已打包（`--collect-all rapidocr_onnxruntime`）；首次请求慢属正常。
- **某股票提示取不到数据**：可能是公开接口限流；页面有「刷新」按钮（`refresh=1`），后端新浪失败会切东方财富；`999999` 这类不存在的代码返回 404 正常。
- **导出没反应**：确认 `desktop.py` 里已设置 `webview.settings["ALLOW_DOWNLOADS"] = True` 且重新打包；打包版会弹系统另存为窗口（可能在任务栏闪烁）。
- **打包失败**：检查 `build_app.ps1` 是否被以无 BOM 的 UTF-8 覆盖；检查是否有旧 `DividendLedger.exe` 占用安装目录；必要时删除 `build\` 重跑。
- **更新后持仓不见了**：检查是否改了端口、清空了 `%LOCALAPPDATA%\DividendLedger\webview`、或换了 Windows 用户；数据仍在本机对应目录中，可让用户用之前的备份 JSON 导入。

## 8. 交接给下一个 Agent 的建议

1. 交接时把整个项目目录（至少 `server.py`、`market.py`、`ocr_holdings.py`、`desktop.py`、`build_app.ps1`、`requirements.txt`、`static\`、`assets\`、`packaging\`、`agent.md`）一起交给对方；`build\`、`dist\` 可不交，由脚本重建。
2. 项目已初始化 Git，主分支 `main`，远程仓库 `origin` = `git@github.com:ayang818/investing_view.git`（私有仓库）。`.gitignore` 已排除 `build/`、`dist/`、`__pycache__/`、`.screenshots/` 等；**不要提交**用户数据、安装包产物或本机路径。每次改动前先 `git status`，改完按「上传与发版」流程提交、打标签、推送。
3. 给下一个 Agent 的指令可直接写成：

> 请先阅读项目根目录的 `agent.md`，了解股息簿的架构、用户数据位置与打包流程。本次需求是：<具体需求>。开发时先用 `python server.py`（或 `python desktop.py`）验证；完成后关闭正在运行的股息簿，运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\build_app.ps1 -Install` 重新打包安装，并确认桌面快捷方式「股息簿」可正常打开、原有用户数据未被清空。

4. 每次发版前建议跑一遍：`python -m py_compile market.py ocr_holdings.py server.py desktop.py`、`node --check static\app.js`，并用两张示例截图做 OCR 与导入回归。

## 9. GitHub 仓库、上传与发版（Agent 操作规范）

- 仓库：<https://github.com/ayang818/investing_view>（私有）。
- 主分支：`main`；远程：`origin`（`git@github.com:ayang818/investing_view.git`）。
- 版本号规则：`v主版本.次版本.修订号`，首个正式版为 `v1.0.0`。
- 发布产物（不要提交到 Git，只作为 Release 资产上传）：
  - `dist\release\DividendLedger-Setup-<version>.exe`（Inno Setup 独立安装程序，按用户安装，无需管理员权限，无需预装 Python）。
  - `dist/release/DividendLedger-<version>-macOS-<arch>.dmg`（macOS 应用镜像，需在 macOS 或 GitHub Actions 上构建）。
- 安装程序源码：`installer\DividendLedger.iss`；编译脚本：`build_installer.ps1 -Version 1.0.0`。
- 安装程序默认安装到 `%LOCALAPPDATA%\Programs\DividendLedger`（与 `build_app.ps1 -Install` 一致），因此覆盖升级不会丢用户数据；卸载默认保留 `%LOCALAPPDATA%\DividendLedger` 下的用户数据。

### 发版步骤（每次更新 App）
1. 关闭正在运行的「股息簿」窗口（`Get-Process DividendLedger` 确认退出）。
2. 运行语法检查与回归（见上一节第 4 条）。
3. 更新 `installer\DividendLedger.iss` 里的 `AppVersion`（或通过 `-Version` 参数传入）以及 README / `agent.md` 中必要说明。
4. 重新构建独立安装程序：
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\build_app.ps1
   powershell -NoProfile -ExecutionPolicy Bypass -File .\build_installer.ps1 -Version 1.0.0
   ```
   （`build_app.ps1` 会先打 `dist\DividendLedger`；`build_installer.ps1` 调用 Inno Setup 的 `ISCC.exe` 生成 `dist\release\DividendLedger-Setup-1.0.0.exe`。Inno Setup 未安装时：`winget install --id JRSoftware.InnoSetup -e --scope user`。）
5. 提交并推送源码，打标签并推送标签：
   ```powershell
   git add -A
   git commit -m "release: v1.0.0"
   git tag -a v1.0.0 -m "股息簿 v1.0.0"
   git push origin main
   git push origin v1.0.0
   ```
6. 创建 GitHub Release 并上传 `dist\release\DividendLedger-Setup-1.0.0.exe`：
   - 有 `gh` CLI 且已登录：`gh release create v1.0.0 "dist\release\DividendLedger-Setup-1.0.0.exe" --title "股息簿 v1.0.0" --notes-file RELEASE_NOTES.md`
   - 或用 GitHub REST API（需要 `GITHUB_TOKEN`，有 `repo` 权限）：
     - `POST https://api.github.com/repos/ayang818/investing_view/releases`（`tag_name: v1.0.0`，`name`，`body`，`draft: false`，`prerelease: false`）
     - 按返回的 `upload_url` 上传二进制资产（`Content-Type: application/octet-stream`，`?name=DividendLedger-Setup-1.0.0.exe`）。
   - 或由仓库管理员在 GitHub 网页 Releases 中手动上传安装包并附上发布说明。
7. 发版后从 Release 下载安装包，在干净 Windows 环境（或不同目录）验证：安装 → 启动 → 示例组合 → OCR → 关闭窗口后进程退出。

### Git 访问方式（本机）
- 本机使用专用 SSH key：`C:\Users\10042\.ssh\id_ed25519_investing_view`（公钥已添加到 GitHub 账号 `ayang818`）。
- 本仓库的 `git config core.sshCommand` 已指向该 key；如在新机器/新 Agent 环境克隆，请使用有仓库写权限的 SSH key 或 PAT，不要把任何 token/key 写入仓库文件。
- 只提交源码、文档、图标、安装脚本；**不要提交** `%LOCALAPPDATA%\DividendLedger` 下的用户数据、`build/`、`dist/`、截图临时文件或日志。
- **SSH key 只能推送 Git 源码和标签，不能直接创建 GitHub Release 或上传 Release 资产**。现在由 GitHub Actions 使用 `GITHUB_TOKEN`（作业级 `permissions: contents: write`）在 `v*` 标签推送时自动创建/更新 Release 并上传三端产物；如需绕过 CI 手动补传资产，仍需 GitHub 网页登录态、`gh` 登录态或有 `repo` 权限的 PAT。
