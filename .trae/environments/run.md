# OfficerTools 桌面启动

## desktop

[启动配置](run.json)调用项目既有 `python -m officertools` 入口，Tk创建真实桌面窗口。此动作已在macOS、Python 3.13.16 / Tk 9.1验证，使用系统缓存中的独立环境。

此环境约88MiB，保留用于打开窗口；不属于完整发布包。需Homebrew Python 3.13与对应Tk支持，缓存环境需已安装Pillow 10.4.0、PyMuPDF 1.24.11、pypdf 4.3.1、qrcode 7.4.2和numpy 2.2.6。其他工具的运行依赖以项目requirements为准。

若清理系统缓存后找不到解释器，先用Homebrew Python 3.13重新创建 `$HOME/Library/Caches/officertools-apple-ui-venv` 并安装上述依赖，再点击运行；启动动作不会自动下载依赖。

实际窗口已核验工具目录、搜索和清空；最终UI测试10项全部通过，包含浅深色、紧凑宽度、键盘收藏、滚动及PDF导航。Windows/Linux启动动作未验证。
