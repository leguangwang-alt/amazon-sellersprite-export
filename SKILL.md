---
name: amazon-sellersprite-export
description: 在亚马逊搜索页通过卖家精灵（SellerSprite）插件批量加载商品数据并导出 Excel。This skill should be used when the user asks to search Amazon keywords and download SellerSprite plugin results, including requests such as 卖家精灵导出、加载更多、批量下载关键词数据、亚马逊关键词数据下载。Requires Windows, Microsoft Edge or Google Chrome at 1920x1080, a logged-in Amazon account, and the SellerSprite extension.
agent_created: true
---

# 亚马逊卖家精灵批量导出

## Overview

把「亚马逊搜索关键词 → 卖家精灵加载全部结果 → 导出 Excel」这条流程封装成可重复执行的脚本和检查清单。核心是保证数据加载完整、导出按钮点对了、翻译选项不被误改，并且不干扰用户已经打开的浏览器标签页。

## 触发场景

- 用户给出一批关键词，要求在亚马逊搜索并下载卖家精灵数据
- 用户说「加载更多」「导出」「批量下载」「卖家精灵」

## 前置条件

- Windows，Microsoft Edge **或 Google Chrome**。**分辨率不固定**：脚本以 1920×1080 为基准，运行时按实际屏幕等比换算；实测 1536×864 正常。浏览器窗口必须保持最大化——窗口缩小时插件按钮会从 UIA 树消失
- 亚马逊美国站已登录，卖家精灵插件已安装**且已登录**
  - 插件掉登录时脚本会打印 `BLOCKED: SellerSprite login required`，此时必须让用户在浏览器里扫码重新登录，再重跑
  - 登录判断只认卖家精灵自己的文字；亚马逊页面上的「请先登录亚马逊买家账号」不会误触发 BLOCKED
- Python 依赖：`pip install pywinauto pywin32 pillow openpyxl`
- 浏览器自动检测：默认优先选正在运行且开着 Amazon 页面的浏览器；可用 `SELLERSPRITE_BROWSER=chrome`（或 `edge`）强制指定
- 默认复用现有浏览器窗口（通常已登录）；设 `SELLERSPRITE_USE_DEDICATED=1` 启动独立配置文件窗口，首次需在里面登录并装插件
- 下载目录自动从浏览器 Preferences 读取（不假设 `~/Downloads`）；用户可能设在 D 盘等自定义路径
- **不要用会中断对话的方式跑批量任务**：对话被中断会杀掉后台脚本，已下载的词要重跑

## 工作流

### Step 0：先给用户过一遍操作清单

执行前列出并确认：关键词列表、每个词的处理顺序、是否保留翻译选项、输出位置。关键词中的中文注释去掉，只保留英文搜索词，原文不翻译。不要直接改用户现有文件或标签页。

### Step 1：整理关键词

从用户消息里逐行提取英文关键词。调用脚本（在本 skill 目录下执行）：

```bash
SELLERSPRITE_USE_DEDICATED=0 python "scripts/batch_export.py" "Crayons" "Oil Pastels" "Gel Pens"
```

脚本参数：第一个参数如果是纯数字会被当作起始下标（当前仅忽略），其余都是关键词；不传关键词直接退出。

### Step 2：后台执行

用后台任务方式运行脚本，再用任务输出轮询进度，不要长时间阻塞等待。脚本会自动逐个完成：

1. 新建标签页打开 `https://www.amazon.com/s?k=<关键词>`
2. 遇到人机验证直接点掉（勾选 I am human → Continue shopping）
3. 打开卖家精灵面板，读取「加载数据 N 条」
4. 反复点「加载更多」，**只要按钮还在就一直点**，条数滞后不影响判定；按钮消失才结束
5. 点插件左侧「导出」，保持「翻译商品标题及亮点」勾选；若卡在「翻译中」会等待恢复，超时则明确报阻塞
6. 等下载文件落盘且大小稳定，再进入下一个关键词

### Step 3：校验并汇报

- 文件名格式：`Search(关键词)-条数-US-日期.xlsx`
- 用 `openpyxl` 打开确认工作表和数据行数
- **条数以导出文件名和 US 表行数为准**：脚本日志里的条数是插件控件读数，会滞后，不等于实际条数
- 按关键词逐条汇报：条数、文件名、大小；失败词单独列出
- 用户要求打包时，把 xlsx 复制到一个文件夹并可压缩成 zip

## 关键规则（不要违反）

- 只点左侧「导出」，不点「导出明细」
- 不取消「翻译商品标题及亮点」；若发现未勾选，恢复勾选后再点导出
- 「加载更多」按钮还在时绝不导出，即使条数暂时不涨（插件标签更新滞后是常态）
- 不关闭、不复用用户已有标签页；脚本自行新建标签
- 遇到人机验证要点掉，不能跳过或当作加载失败
- 只在输入和点击时置前浏览器窗口；轮询和等待下载期间不抢焦点。置前时窗口必须保持最大化，绝不能用 SW_RESTORE 还原窗口
- 识别浏览器窗口必须按进程名（msedge.exe / chrome.exe）过滤，不能只靠窗口类名——WorkBuddy、飞书等 Electron 应用类名相同，会被误认
- 按钮定位优先用 UIA 文字/控件类型；像素识别只作兜底，且坐标按实际屏幕等比换算
- 导出前按 Home 回到页面顶部，避免底栏按钮随面板折叠而消失

## 异常处理

遇到异常先读 `references/workflow.md` 里的故障对照表。常见问题：

- **`no plugin count`**：先看面板到底开没开。若面板开着、只是亚马逊顶部有「请先登录亚马逊买家账号」提示，那是误判，已修复；若真打印 BLOCKED 才是卖家精灵掉登录，让用户扫码。否则检查人机验证或右侧悬浮图标
- **窗口反复变小 / 按钮找不到**：`activate()` 若用 SW_RESTORE 会把最大化窗口还原，面板按钮从 UIA 树消失；已改用 SW_MAXIMIZE 并保持最大化
- **条数看起来停住**：不一定真停了。脚本会继续点按钮直到按钮消失；若日志出现 `count flat #N` 后条数又涨，属正常
- **`export button missing`**：加载更多后页面滚到底部，面板折叠。已加导出前按 Home 回顶部 + 面板折叠时点悬浮图标恢复
- **卡在「翻译中」**：脚本会等 120 秒；仍不恢复则让用户手动刷新页面重跑该词
- **点了导出没下载**：确认下载目录是否正确（脚本启动时会打印 `download_dir`）；其次查浏览器是否拦截多文件下载
- **窗口识别错**：确认 `SELLERSPRITE_BROWSER` 设对了；复用现有窗口时不要同时开着多个浏览器
- **坐标失效**：确认窗口已最大化；坐标按实际屏幕换算，一般无需手动校准

## 资源

- `scripts/batch_export.py`：批量执行脚本，含浏览器检测、焦点处理、人机验证、加载判定、导出与下载检测
- `references/workflow.md`：逐步操作说明、坐标表、失败原因和对策、已验证案例
