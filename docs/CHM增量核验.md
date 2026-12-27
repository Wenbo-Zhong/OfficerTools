# CHM 折叠问答与跨章链接

原版历史证据和已有异步正文测试见[上一轮核验](CHM后续核验.md)。本轮用合成资料检查 OfficerTools。没有运行原版，也没有取得原版对同一组折叠问答的输出。

## 问题与结果

自建两章 CHM，第一章链接指向第二章折叠问答中的分页段落，HHC 也引用这一段。第二章有两个同名、互斥展开的问答，其中第一项嵌套子问答。另有显式隐藏的内容、无脚本后备文字和 100 毫秒后插入的第三个问答。

| 渲染设置 | 修复前 | 修复后 |
|---|---|---|
| 内置，默认 | 子问题摘要排到了上一级答案前面，还打印了显式隐藏的小节 | 摘要、答案、子摘要、子答案顺序正确，隐藏小节不出现 |
| Chromium，脚本关闭 | 闭合问答的两段答案消失，答疑书签退到第 3 页，第一章的链接被跳过 | 两段答案均保留。答疑书签、可点击目录和第一章正文链接都到第 4 页。保留后备文字 |
| Chromium，脚本开启，等待 1 秒 | 同样丢失静态答案，延迟生成的问答也只剩摘要 | 三个问答均有答案。脚本在打印前读到第一项仍为闭合状态。后备文字不出现 |

## 实现范围

[章节渲染器](../officertools/engine/chm.py)继续使用 PyMuPDF 和可选的 Chromium。内置渲染对折叠框及其摘要采用块排版，排除显式隐藏的折叠框与隐藏子项。Chromium 在临时打印页展开原生折叠框，移除同名分组约束，以便所有答案同时可见。脚本关闭时仅处理静态 HTML，开启时在打印前处理当前文档中已有的折叠框。

PDF 保留文字和可跳转的目标，没有可再次折叠的控件。依赖折叠框 name 属性的自定义样式可能有变化。未模拟点击、自定义控件、浏览器插件或远程内容，也不保证等待预算之外才生成的正文。脚本默认关闭，已有本地资源限制不变。

## 复验

Windows、Python 3.12、PyMuPDF 1.24.11、Chromium 162.0.8240.0。将 Chromium 加入 PATH 后运行以下三组，17 项均通过，无跳过。新增的[三项测试](../tests/test_chm_details.py)还核对隐藏父级、隐藏子项、行内隐藏样式、动态锚点和解包文件字节恢复。没有可用浏览器时，浏览器专属测试会跳过。

~~~powershell
python -m unittest discover -s tests -p test_chm_details.py -v
python -m unittest discover -s tests -p test_chm_contents.py -v
python -m unittest discover -s tests -p test_document_conversion.py -k chm -v
~~~

另用[自建 CHM 写入器](../tools/candidate_chm.py)生成上述两章样本，通过 7-Zip 和 [chm_to_pdf](../officertools/engine/chm_tool.py) 源码入口执行三次，用 PyMuPDF 重开。三份结果均为 4 页，三个书签依次指向 2、3、4 页，正文链接指向第 4 页，原 CHM 字节不变。这一轮未重新打包。
