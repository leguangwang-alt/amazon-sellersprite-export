# 亚马逊卖家精灵批量导出

一个给 WorkBuddy 用的 skill：在亚马逊搜索页通过卖家精灵插件批量加载商品数据，导出 Excel。

## 它能做什么

在 WorkBuddy 里说一句「下载这几个关键词的卖家精灵数据」，它会自动打开亚马逊、加载全部结果、导出 Excel 并校验行数，不需要你手动点「加载更多」。

## 安装

1. 克隆到 WorkBuddy 的 skills 目录（目录不存在就先建）：

```bat
cd %USERPROFILE%\.workbuddy\skills
git clone https://github.com/leguangwang-alt/amazon-sellersprite-export.git
```

2. 装 Python 依赖：

```bat
pip install pywinauto pywin32 pillow openpyxl
```

## 前置条件

- Windows。分辨率不限（以 1920×1080 为基准自动换算，实测 1536×864 可用），但浏览器窗口要保持最大化——缩小后插件按钮会消失
- Edge 或 Chrome，已登录亚马逊美国站，且装好卖家精灵插件**并登录**
- 插件掉登录时会报 `BLOCKED: SellerSprite login required`，在浏览器里扫码重登后重跑即可
- 下载目录自动从浏览器设置读取，不需要改脚本

## 用法

在 WorkBuddy 里直接说：

> 下载 mica powder、chameleon powder 的卖家精灵数据

关键词里的中文注释会被自动去掉，只保留英文词。执行前它会先跟你确认关键词和输出位置。

## 注意

- 脚本运行时会操作浏览器窗口，**别动键盘鼠标，也别中断对话**——中断会杀掉后台任务，已经跑完的词要重来
- 导出的条数以文件名和 Excel 里 US 表的行数为准，脚本日志里的数字可能滞后
- 只点左侧「导出」，不点「导出明细」；「翻译商品标题及亮点」保持勾选
- 出问题先看 `references/workflow.md` 里的故障对照表

## 文件说明

- `SKILL.md` — skill 定义和工作流
- `scripts/batch_export.py` — 批量执行脚本
- `references/workflow.md` — 操作步骤、坐标表、故障排查
