# CHM 目录定位与异步正文核验

## 参照范围

[十项取证记录](OfficeBox十项取证-2026-12-22.md)中的 H1 属于静态线索，组件运行记录及[延迟测试](evidence-1221/chm/wait.log)显示，当时的特定配置输出了后备正文，没有提取到脚本写入的两段文字。不能据此推断原版对所有页面的等待策略。本轮没有运行原版。原版目录的页数及书签继续用仓库中已有的 [toc.pdf](evidence-1221/chm/toc.pdf) 比对。

## 修改及复现

使用 [chm_tool.py](../officertools/engine/chm_tool.py) 中的 `chm_to_pdf` 解包，再由 [chm.py](../officertools/engine/chm.py) 解析目录、渲染及合并。沿用已有渲染器和设置。

| 输入 | 修改前的现象 | 修改后的检查 |
|---|---|---|
| Chromium 开启章节脚本，等待 1 秒，150 毫秒时追加文字或替换整个正文 | 追加文字落到被裁去的定位页，替换正文导致定位标记消失并报错 | 在打印前通过 `beforeprint` 把定位页加到正文末尾。两章依次输出 Initial、LateAppend 和 ReplacedBody，10 秒的 AfterBudget 未出现。解包后的输入字节保持不变 |
| 同一个 `a.htm` 有章首、深层 `#sub%2D1` 和无效 `#absent` 三个目录项，另有一章 | 四个书签只剩两个 | 按文件渲染一次，另按文件和解码后的锚点保留目录顺序及层级。四项均保留，打印目录与侧栏书签定位到目标页和纵坐标。无效锚点回退到对应章首并单列提示 |
| 子目录中的 HHC 和正文引用 `/B.htm#topic`、`\A.htm` | 盘符根路径解释导致章节标题丢失，按文件名补入 | 单斜线按 CHM 根目录解析。保留目录顺序，正文链接可跳到第二页 |

目录里的锚点也会交给 Chromium 生成定位链接，因此本地 JS 延迟创建、初始 HTML 中没有的目标可以定位。对应测试把脚本存为独立的 `late.js`，目录与书签均指向第 3 页。

## 验证记录

Windows、Python 3.12、PyMuPDF 1.24.11、Chromium 162.0.8240.0。将开源 Chromium 加入 PATH 后，从项目根目录运行下列专项，本次 14 项通过，0 失败、0 错误、0 跳过。没有浏览器时会跳过相关项。

```powershell
python -m unittest discover -s tests -p test_chm_contents.py -v
python -m unittest discover -s tests -p test_document_conversion.py -k chm -v
```

另用 [自制 CHM 写入器](../tools/candidate_chm.py) 生成两份 CHM，经 7-Zip 和源码工具入口执行三次转换，再用 PyMuPDF 重开。没有重新打包。

- 默认任务生成 2 页、2 个书签、8 个链接。开启可点击目录和保留缺章后生成 4 页、3 个书签、11 个链接。缺章页空白，双向链接定位正确。
- 变体在第一章动态追加分页段落，第二章整体替换正文。目录依次指向第一章、第一章的动态段、第一章不存在的段、第二章。生成 4 页，目录与书签落在 2、3、2、4 页，正文依次为 Initial、DelayedTarget、Replaced。工具提示 `start.htm#missing`，输入 CHM 字节未变。

## 边界

默认内置渲染，脚本默认关闭，Chromium 在关闭脚本时保留 `noscript` 后备内容。仅可信 CHM 才应开启脚本。沿用 0～30 秒的虚拟时间预算，无法保证所有异步操作完成，也不模拟用户交互。

Chromium 临时页面移除 meta 刷新，使用内容安全策略限制网络子资源、插件、框架和表单。网页超链接可保留为 PDF 注释。失败测试拦截浏览器命令检查页面策略，模拟未生成 PDF 后核对文件恢复，未访问远程服务。这些措施不构成操作系统级网络隔离。未实现 ActiveX、IE 专用接口、远程登录或跨 CHM 文件合并。
