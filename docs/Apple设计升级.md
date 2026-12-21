# OfficerTools · Apple Design 升级

已将 [dickwu/apple-design-skill](https://github.com/dickwu/apple-design-skill) 安装到当前工作区的 `.trae/skills/apple-design`。固定上游版本为 `eb3fb3a0dccdd957c53a48a28c258cd9163d942b`，133个文件内容哈希逐一核验一致，未执行上游脚本。这是社区 skill。

## 设计方向

OfficerTools 面向处理 PDF、图片和办公文件的人，首页的任务是快速找到并打开工具。设计采用“文件工作台”：以清晰的分类图标辨认工具，导航和控件保持原生习惯，内容区使用安静的灰白层次。

本轮选择属于项目设计判断，并非 Apple 强制样式：16px圆角卡片、32px内容边距、24/13/12/11pt字号层级；浅色页面 `#f5f5f7`、卡片 `#ffffff`、正文 `#1d1d1f`、辅助文字 `#626268`、操作色 `#0066cc`。深色分别为 `#1c1c1e`、`#2c2c2e`、`#f5f5f7`、`#aaaab2`、`#91c4ff`。实际尺寸随既有DPI规则缩放。

普通宽度使用侧栏与三列工具卡片，紧凑宽度变为两列；分类、搜索、收藏和最近使用始终保留。没有新增装饰动画或透明材质。

```text
普通：工作空间 / 工具分类 │ 标题             搜索
                         │ 卡片    卡片    卡片
紧凑：工作空间 / 工具分类 │ 标题       搜索
                         │ 卡片      卡片
```

## 已落地

| 范围 | 改动 | 采用的设计依据 |
| --- | --- | --- |
| 层级 | 系统中文字体、明确标题与正文尺度、增加内容留白 | `typography.md`、`layout.md` |
| 导航 | 工作空间与工具分类分组；选中、悬停及键盘焦点反馈 | `sidebars.md › Best practices`、`designing-for-macos.md` |
| 内容 | 共享圆角容器、自适应换行、同排卡片底部对齐；分类标签收敛为辅助文字 | 项目设计判断 |
| 操作 | 搜索框焦点描边；提示文字与查询分离；侧栏、收藏、清除及卡片支持键盘 | `accessibility.md › Speech`、`buttons.md` |
| 外观 | 跟随既有系统浅深色；原地换色保留打开窗口的输入、日志和滚动 | `dark-mode.md` |

浅深色主要文字和操作色14组对比度均达到4.5:1。正文与辅助文字最低5.56:1，导航选中态最低5.39:1；这些是按实际色值计算的结果。Apple的无障碍指南要求“Strive to meet color contrast minimum standards”。

## 改前与改后

![原界面](assets/apple-design/before.png)

![新版界面](assets/apple-design/after.png)

[真实搜索验证](assets/apple-design/search.png) · [测试与对比度明细](assets/apple-design/verification.json)

## 验证范围

最终真实Tk回归 **10/10通过，0失败、0报错、0跳过**，122.985秒。覆盖目录搜索、键盘导航与收藏、紧凑/普通宽度、浅深色圆角容器、滚动，以及既有工具表单换色保留和PDF预览/搜索/导航。实际窗口通过 `⌘F` 搜索“PDF 合并”并按Escape清空；不将上一轮OCR/PDF回归当作本轮UI验收。

本轮针对首页及共享字体、配色。Tk自绘控件的VoiceOver语义、完整菜单命令、系统文字放大与减少动态效果适配仍需专项工作；不宣称完整Apple HIG合规。Windows/Linux视觉实机未验收。

设计升级期间上一轮OCR/PDF代码保持原样；两轮成果分别提交交付，未重建完整发布包。工作区保留skill与截图；约88MiB的独立启动环境位于系统缓存中，未把依赖复制进项目。新版桌面窗口已打开，工作区运行配置已保存，后续可从运行入口再次启动。
