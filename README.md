# 股息簿 · Dividend Ledger

一个本地运行的 **A 股 + 港股** 持仓年度股息计算器：给出持仓截图或手动录入持仓，自动拉取公开行情与近 12 个月已实施现金分红，折算人民币并扣除红利税后，算清每年能拿到多少股息。

![股息簿界面](docs/screenshot.jpg)

## 功能

- **截图导入**：上传、拖拽或粘贴持仓截图，本地 OCR 识别股票名称/代码、持股数、成本；导入前可核对、修改、切换 A/H 市场或删除。
- **手动录入**：按股票名称或代码搜索添加，自动合并同一股票。
- **A 股 + 港股**：A 股 6 位代码、港股 5 位代码；港股股息与市值自动按实时汇率折算人民币；同名 A/H 股提示确认市场。
- **红利税口径**：默认 A 股持股 1 个月至 1 年 10%、港股通 20%，可切换 A 股 0% / 20% 或港股直接持有 0%；汇总、明细、图表全部即时按税后口径重算。
- **年度股息看板**：展示税后年度股息、税前金额、预估红利税、综合税负、税后组合股息率、总市值、月均税后股息；单只股票显示持仓市值、成本、TTM 每股分红、税后股息率与税后年度股息，可展开查看分红明细与历年派息。
- **本地数据**：持仓与税率保存在本机，无需注册登录；页脚支持「导出持仓备份 / 导入备份」。
- **Windows 桌面版**：原生窗口（WebView2），自动启动本地服务，关闭窗口自动退出。

## 下载安装（Windows）

1. 前往 [Releases](https://github.com/ayang818/investing_view/releases) 下载最新版本的 `DividendLedger-Setup-<版本>.exe`。
2. 双击安装（按用户安装，**无需管理员权限，无需预装 Python**；支持 Windows 10/11 x64）。
3. 安装完成后从桌面或开始菜单打开「股息簿」。

也可以下载源码后自行构建（见下文）。

## 数据与隐私

- 持仓、税率假设保存在 `%LOCALAPPDATA%\DividendLedger\webview\`，不会上传到云端。
- 行情、分红方案、汇率与股票列表来自新浪、东方财富等公开数据接口；查询时只发送股票代码，不发送完整持仓或截图。
- 截图 OCR 使用本地 RapidOCR 模型推理。
- 卸载默认保留用户数据；清理 `%LOCALAPPDATA%\DividendLedger` 或重装系统会丢失本地持仓，建议定期导出备份。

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
```

给后续 Agent / 开发者的完整交接说明（架构、数据位置、更新与发版流程）见 [agent.md](agent.md)。

## 免责声明

页面中的股息与税额为基于公开数据和税率假设的估算值，实际派息、除权除息日与扣税以公司公告、券商扣款及税务机关口径为准。本项目不构成任何投资建议。
