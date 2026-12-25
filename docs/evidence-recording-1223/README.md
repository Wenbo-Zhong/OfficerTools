# 录屏专项证据

本轮范围、操作及未验收项见[录屏混音核验](../录屏混音对齐核验-2026-12-23.md)。

- `recording-tests.log`：15项源码专项。
- `shared-tests.log` / `runtime-tests.log`：61项共享回归及7项运行时回归。
- `freeze-tests.log`：15项最小冻结检查及随包helper设备检测。
- `gui_check.py` / `gui-results.json`：6项真实Tk按钮与原生采集流程；只录受控画布，含暂停前后颜色和音画时长。
- `native-results.json`：静音、系统声音、两路混音实录的完整FFprobe信息。
- `freeze_check.py`：最小冻结组件核验入口。构建时添加 `tests` 与项目根为导入路径，原生helper以文件名 `officertools-capture` 加入 `vendor/Library/bin`，使用 `--windowed` 的Mac应用包布局。

原版依据仍为 `docs/evidence-1221/mixer.py` / `.log` 及十项取证文档。本轮实录、失败输出与中间冻结产物位于 `/Users/bytedance/Library/Caches/officertools-recording-1223`；收尾清除冻结目录及重复测试视频，只保留精选受控输出和文本证据。未改动上一轮 `docs/evidence-1223`。
