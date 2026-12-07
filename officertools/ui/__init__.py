"""Public GUI entry points; implementations live in focused modules."""
from .app import App
from .tool_window import ToolWindow
from .widgets import ScrollArea, install_wheel, pill
from .viewers import ViewerTool, PdfViewerTool
from .editors import ColorTool, AnnotateTool, MagnifierTool

__all__ = ["App", "ToolWindow", "ScrollArea", "install_wheel", "pill",
           "ViewerTool", "PdfViewerTool", "ColorTool", "AnnotateTool", "MagnifierTool"]
