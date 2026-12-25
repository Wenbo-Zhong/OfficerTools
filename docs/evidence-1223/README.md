# 12月23日核验证据

主结论见[本轮核验](../照片DICOM水印对齐核验-2026-12-23.md)。文件均为本地合成样本核验结果，无原版程序或用户文档。

| 文件 | 内容 |
| --- | --- |
| `before.json` / `after.json` | 两批DICOM97输入的改前拒绝、改后112输出像素对照 |
| `photo-scores.json` | 10组原版x86分数、新亮度差分数及原结构分数；100先排序时两种模式的分组差异 |
| `watermark-stream-report.txt` | 同流异对象号/矩阵、重压缩、其他图片与嵌套对象的原始流MD5记录 |
| `source-final.log` | 最终源码69项通过，0失败/报错/跳过 |
| `catalog-tests.log` / `duplicate-cleanup.log` | 额外3项目录卡片、4项备份保护通过，源码独立项合计76 |
| `frozen-final.log` | 最终最小冻结69项通过，0失败/报错/跳过 |
| `frozen-source-check.json` | 11个本轮产品模块与实际冻结代码的递归字段、常量及字节码一致性，全通过 |
| `freeze-build-final.log` | 最后一次冻结构建完整stdout/stderr；仅最小组件，不是完整发布包 |
| `freeze_check.py` | 共用复验入口，加载同一8组测试，原版样本从指定项目目录读取 |
| `attempts/` | 保留首轮未通过记录，不计入最终通过项 |

首轮记录的差异：旧测试要求拒绝无符号16位，随新证据改为支持；输出总数先误写114，实际核验为112；GUI测试先调用不存在的 `opts()`，已改为真实 `values()`；源码复验入口首次缺少项目 `PYTHONPATH`，最后使用下列命令成功。产品DICOM改前97次拒绝属于真实改前证据。冻结源码对照按递归代码字段比较，避免把 `marshal` 的对象引用/字符串驻留差异误当字节码变更。

最终源码专项可在项目根目录运行：

```bash
PYTHONPATH="$PWD:$PWD/tests" PYTHONDONTWRITEBYTECODE=1 \
  /Users/bytedance/Library/Caches/officertools-apple-ui-venv/bin/python \
  docs/evidence-1223/freeze_check.py "$PWD"
```

额外7项分别用 `python -m unittest discover -s tests -p test_ui_catalog.py` 与 `test_duplicate_cleanup.py` 运行，使用同一解释器。Tk检查需要登录的macOS桌面会话。

最小冻结使用 PyInstaller 6.14.2、arm64、onedir、优化级别0，在项目之外设置 `--distpath`、`--workpath`、`--specpath`；添加项目根及tests为 `--paths`，`--collect-submodules officertools`、`--collect-data pydicom`，将 `freeze_check.py` 中8个测试模块列入 `--hidden-import`。冻结后实际执行 `Alignment1223 <项目绝对目录>`，严格代码签名检查通过。组件与构建缓存在验收后清理，不保留为正式交付包。
