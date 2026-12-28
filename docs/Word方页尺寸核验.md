# Word 方页重开后的尺寸变化

**500 磅方纸仍未通过严格画布检查。** 源 PDF 的页面为 500 × 500 磅，按位置导出的 DOCX 每节均为 10000 × 10000 缇。实际读入 DOCX 后，在导出 PDF 之前，页面模型已经变成了 176 × 176 毫米。回转 PDF 为 498.897644 × 498.897644 磅，300 dpi 画布从 2084 × 2084 变成 2079 × 2079 像素。默认模式和增强编辑表现相同。

本次核验使用 Windows 本地开源转换程序 26.8.1.1，构建标识为 `bf6ef2662401c7d6dce671ab4deb26ee0af3a7c1`。结论只覆盖该构建和下面的输入。没有改变产品、原有验收脚本、渲染设置或输出文件。

## 尺寸在哪一步变化

1. **写入文档。** 每磅等于 20 缇，500 磅正好是整数 10000 缇。检查默认与增强文档中每一节的 `w:pgSz`，宽高均与原始 PDF 相符。
2. **解析页面设置。** 该构建在[读入页宽和页高](https://github.com/LibreOffice/core/blob/bf6ef2662401c7d6dce671ab4deb26ee0af3a7c1/sw/source/writerfilter/dmapper/DomainMapper.cxx#L770-L786)时，把两个值分别换算为百分之一毫米，再分别调用 `sloppyFitPageDimension`。纸张编号在这段代码中不参与计算，方向单独记录。[写入分节属性](https://github.com/LibreOffice/core/blob/bf6ef2662401c7d6dce671ab4deb26ee0af3a7c1/sw/source/writerfilter/dmapper/DomainMapper.cxx#L2736-L2757)时使用已处理的宽和高。
3. **匹配标准边长。** [标准纸张表](https://github.com/LibreOffice/core/blob/bf6ef2662401c7d6dce671ab4deb26ee0af3a7c1/i18nutil/source/utility/paper.cxx#L51-L77)中，ISO B5 的宽、B6 的高都是 176 毫米。[容差定义与匹配逻辑](https://github.com/LibreOffice/core/blob/bf6ef2662401c7d6dce671ab4deb26ee0af3a7c1/i18nutil/source/utility/paper.cxx#L158-L215)把 1.25 磅换算并取整为 44 个百分之一毫米。按表顺序返回首个差值严格小于 44 的边长，单边命中即可。10000 缇换算后是 17639，与 17600 相差 39，因此两边都命中。
4. **观察模型与回转。** 用独立配置和本机命名管道只读打开文档，在调用 PDF 导出前记录首个页面样式的宽、高和文档页数，导出后再次检查样式不变。六页样本还逐页检查回转纸张是否一致。直接生成的普通单页文档得到相同结果，排除了竖排字距、文字框和图形分组的影响。

## 非方纸和边界

| 输入宽 × 高，磅 | 导出前模型宽 × 高，毫米 | 回转 PDF 宽 × 高，磅 | 300 dpi，像素 |
| --- | --- | --- | --- |
| 500 × 500 | 176.00 × 176.00 | 498.897644 × 498.897644 | 2079 × 2079 |
| 500 × 700 | 176.00 × 246.94 | 498.897644 × 699.987427 | 2079 × 2917 |
| 700 × 500 | 246.94 × 176.00 | 699.987427 × 498.897644 | 2917 × 2079 |
| 700 × 700 | 246.94 × 246.94 | 699.987427 × 699.987427 | 2917 × 2917 |

固定高度为 700 磅，单独改变测试页宽度。下表列出临界值及原失败点。完整扫描值保存在复验结果中。

| 输入宽度，缇 | 换算值，毫米 | 与 176 毫米的差值 | 导出前模型宽度，毫米 |
| --- | --- | --- | --- |
| 9953 | 175.56 | 0.44 | 175.56 |
| 9954 | 175.58 | 0.42 | 176.00 |
| 10000 | 176.39 | 0.39 | 176.00 |
| 10002 | 176.42 | 0.42 | 176.00 |
| 10003 | 176.44 | 0.44 | 176.44 |

10003 缇的样本恰好也得到 2084 像素宽，但它的输入已经是 500.15 磅。用它替换原始纸张会改变用户文档，产品未采用。

## 是否存在保留原尺寸的设置

目前没有在该构建中找到可靠设置。自动选取和显式选择两种 DOCX 导入过滤器都会走同一解析服务，读到的模型均为 176 × 176 毫米。另建一份普通 DOCX，将宽高属性直接写成等值的 `500pt`，结果不变。该写法依据[页面尺寸属性类型](https://github.com/QtExcel/ecma-376-5th/blob/master/ECMA-376/OfficeOpenXML-XMLSchema-Transitional/wml.xsd#L1442-L1447)和[缇与带单位长度的类型定义](https://github.com/QtExcel/ecma-376-5th/blob/master/ECMA-376/OfficeOpenXML-XMLSchema-Transitional/shared-commonSimpleTypes.xsd#L103-L149)构造。

保留原始 DOCX 的精确尺寸及[竖排回转验收](Word竖排重叠核验.md)中的 500 磅独立失败。其他排版程序或新构建需要重新核验。

## 复现

在 Windows 项目测试环境中运行。第一条命令要求本地转换程序带有配套脚本解释器，第二条命令沿用独立的严格尺寸断言。

```powershell
python -B -m tools.verify_word_paper .toolchain/parity-cells/paper
python -B -m tools.verify_pdf_vertical_overlap - .toolchain/parity-cells/paper --diagnose-500
```

第一条命令核对 20 次读入模型与边界预测，包括 2 份项目直接导出的文档、15 个单页尺寸对照、2 次显式过滤器选择和 1 份等值单位对照。每次都使用新目录。`runtime.json` 记录构建标识和启动程序摘要，`source.json` 与 `cases.json` 保存合成输入摘要，`filters.json` 记录实际服务，`models.json` 保存导出前的观察值，`results.json` 比较原始设置、预测值和实际输出。第二条命令在当前构建上仍会报告尺寸失败，两者分开判定。
