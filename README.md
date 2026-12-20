# 股息簿 · Dividend Ledger

一个本地运行的 **A 股 + 港股** 持仓年度股息计算器：给出持仓截图或手动录入持仓，自动拉取公开行情与近 12 个月已实施现金分红，折算人民币并扣除红利税后，算清每年能拿到多少股息。

![股息簿界面](docs/screenshot.jpg)

## 功能

- **截图导入**：上传、拖拽或粘贴持仓截图，本地 OCR 识别股票名称/代码、持股数、成本；导入前可核对、修改、切换 A/H 市场或删除。
- **手动录入**：按股票名称或代码搜索添加，自动合并同一股票。
- **A 股 + 港股 + 基金**：A 股 6 位代码、港股 5 位代码，支持沪深 ETF / LOF 与港股 ETF 的搜索、截图识别、行情和分红；港股股息与市值自动按实时汇率折算人民币；同名 A/H 股提示确认市场。
- **红利税口径**：默认 A 股持股 1 个月至 1 年 10%、港股通 20%，可切换 A 股 0% / 20% 或港股直接持有 0%；A 股 ETF 基金分红按个人暂免个税（0%）计；汇总、明细、图表全部即时按税后口径重算。
- **基金持有费**：A 股 ETF / LOF 自动抓取天天基金 F10 的管理费、托管费、销售服务费（年化综合费率），按「持仓市值 × 综合费率」估算年度持有费，给出扣费后净到手与扣费后股息率；港股 ETF 或抓取失败时可在展开明细中手动填写/覆盖年化费率。
- **年度股息看板**：展示税后年度股息、税前金额、预估红利税、综合税负、税后组合股息率、总市值、月均税后股息；单只股票/ETF 显示持仓市值、成本、TTM 每股分红、税后股息率与税后年度股息，可展开查看分红明细、历年派息与 1/3/5/10 年历史分位（股息率、PE、PB、价格）。
- **选股筛选**：顶部「选股筛选」可按市场范围（A 股股票、港股股票、A 股 ETF/LOF、港股 ETF/REITs、全部）动态筛选；支持当前股息率、PE、PB、市值区间，以及近 1/3/5/10 年股息率/PE/PB 历史分位条件与排序；结果可直接「加入持仓」。为控制耗时，分位筛选会先按当前指标初筛排序，再对前 N 只计算历史分位（可选前 30/60/100 只），全市场快照缓存 12 小时。
- **持仓直接编辑**：表格内可直接改持股数、成本价与持仓市值（单位：万）；改持仓市值会按现价折算持股数并取整到股，便于按资金金额快速搭配仓位。
- **本地数据**：持仓与税率保存在本机，无需注册登录；页脚支持「导出持仓备份 / 导入备份」。
- **Windows / macOS / Android 客户端**：Windows 使用 WebView2、macOS 使用系统 WebKit、Android 使用系统 WebView（内置 Python 本地服务，无需安装依赖）；自动启动本地服务，关闭窗口/退出 App 自动停止服务。
- **移动端适配**：窄屏下顶栏、汇总卡片、持仓卡片、明细与弹窗均针对手机重新排布，支持 Android 返回键关闭弹窗、导出备份到「下载」目录与系统文件选择器导入备份；Android App 暂不支持持仓截图 OCR，请使用手动添加。

## 下载安装（Android）

- 前往 [Releases](https://github.com/ayang818/investing_view/releases) 下载最新版本的 `DividendLedger-<版本>-android.apk`（约 32 MB，支持 Android 7.0+，arm64-v8a / armeabi-v7a）。
- 在手机上打开 APK 安装；首次安装需允许「安装未知来源应用」。
- App 内置本地服务与页面，无需预装 Python；持仓、税率与账户保存在 App 内，卸载会清除，建议在页脚「导出持仓备份」保存到手机「下载/DividendLedger」目录。
- Android 版暂不支持截图 OCR，使用「手动添加」按名称或代码搜索录入持仓。

## 下载安装（Windows）

1. 前往 [Releases](https://github.com/ayang818/investing_view/releases) 下载最新版本的 `DividendLedger-Setup-<版本>.exe`。
2. 双击安装（按用户安装，**无需管理员权限，无需预装 Python**；支持 Windows 10/11 x64）。
3. 安装完成后从桌面或开始菜单打开「股息簿」。

## 下载安装（macOS）

- 推送到 `main`（改动源码、`static/`、`assets/`、依赖或打包脚本时）或推送 `v*` 标签会自动触发云端构建（**Windows 安装包与 macOS DMG 一起打包**），也可以在 GitHub 仓库的 **Actions → Build Desktop Apps → Run workflow** 手动触发（可填 `release_tag` 指定要发布到的 Release 标签）。
- 构建完成后在运行记录的 Artifacts 中下载：
  - `DividendLedger-Windows`：内含 `DividendLedger-Setup-<版本>.exe`；
  - `DividendLedger-macOS`：内含 `DividendLedger-<版本>-macOS-arm64.dmg`。
- Android APK 由独立流水线 **Actions → Build Android APK** 构建：推送到 `main`（命中路径）或推送 `v*` 标签自动触发；也可以在 Artifacts 中下载 `DividendLedger-Android`。
- **推送 `v*` 标签时三端统一自动发布到同一个 GitHub Release**：Android 流水线上传 `DividendLedger-<版本>-android.apk`，桌面流水线等待 Windows / macOS 构建完成后上传 `DividendLedger-Setup-<版本>.exe` 与 `DividendLedger-<版本>-macOS-arm64.dmg`，发布说明使用仓库根目录的 `RELEASE_NOTES.md`。
- 有 Mac 时也可在源码目录执行 `./build_mac.sh <版本>` 本地构建（见下文）。
- 打开 DMG 后将「股息簿」拖入 Applications，**无需预装 Python**。
- 安装包为 ad-hoc 签名、未做 Apple 公证，首次启动请在 Finder 中右键应用选择「打开」，或执行：
  `xattr -dr com.apple.quarantine /Applications/DividendLedger.app`。

也可以下载源码后自行构建（见下文）。

## 数据与隐私

- 持仓、税率假设保存在 `%LOCALAPPDATA%\DividendLedger\webview\`（macOS 为 `~/Library/Application Support/DividendLedger/webview/`，Android 为 App 内部存储），不会上传到云端。
- 行情、分红方案、汇率与股票列表来自新浪、东方财富等公开数据接口；查询时只发送股票代码，不发送完整持仓或截图。
- 截图 OCR 使用本地 RapidOCR 模型推理。
- 卸载默认保留用户数据；清理 `%LOCALAPPDATA%\DividendLedger`（macOS 为 `~/Library/Application Support/DividendLedger`）或重装系统会丢失本地持仓，建议定期导出备份。

## 开发与构建

```powershell
# 安装依赖（Python 3.10+，当前使用 3.14）
python -m pip install -r requirements.txt

# 浏览器开发模式：http://127.0.0.1:8000
python server.py

# 桌面版开发模式：原生窗口
python desktop.py

# 打包桌面版（输出到 dist\DividendLedger）
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_app.ps1

# 打包并安装到本机 + 创建快捷方式
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_app.ps1 -Install

# 生成 Windows 独立安装程序（需要 Inno Setup 6）
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_installer.ps1 -Version 1.0.0

# macOS 打包（只能在 Mac 上执行；生成 dist/DividendLedger.app 与 DMG）
python -m pip install -r requirements.txt
./build_mac.sh 1.0.0

# Android APK 构建（需要 JDK 17、Android SDK、Python 3.11；使用仓库自带 Gradle Wrapper）
# CI 会自动完成；本地构建先同步 Python 源，再执行 Gradle：
bash android/sync_python.sh
cd android && ./gradlew assembleRelease -PVERSION_NAME=1.1.0 -PVERSION_CODE=10100
# 产物：android/app/build/outputs/apk/release/app-release.apk
```

给后续 Agent / 开发者的完整交接说明（架构、数据位置、更新与发版流程）见 [agent.md](agent.md)。

## 免责声明

页面中的股息与税额为基于公开数据和税率假设的估算值，实际派息、除权除息日与扣税以公司公告、券商扣款及税务机关口径为准。本项目不构成任何投资建议。
