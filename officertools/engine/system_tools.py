"""System_tools operations."""
from __future__ import annotations

import sys
from officertools.engine.common import Job, Result, find_tool, run_cmd


def speech(job: Job) -> Result:
    text = job.opt("text")
    if not text:
        raise RuntimeError("请输入文字。")
    dest = job.outdir / "speech.wav"
    if sys.platform == "win32":
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.SetOutputToWaveFile('{}'); $s.Speak(@'\n{}\n'@)".format(str(dest).replace("'", "''"), text.replace("'", "''"))
        )
        run_cmd(["powershell", "-NoProfile", "-Command", ps])
        return Result("已生成语音。", [dest])
    if sys.platform == "darwin":
        aiff = job.outdir / "speech.aiff"
        run_cmd(["say", "-o", str(aiff), text])
        return Result("已生成语音。", [aiff])
    espeak = find_tool(["espeak-ng", "espeak"])
    if not espeak:
        raise RuntimeError("Linux 需要安装 espeak-ng。")
    run_cmd([espeak, "-w", str(dest), text])
    return Result("已生成语音。", [dest])


def calc(job: Job) -> Result:
    import ast
    import math
    import operator
    import re
    expr = job.opt("expr")
    if not expr:
        raise RuntimeError("请输入表达式。")
    source = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", expr).replace("^", "**")
    operators={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,ast.Pow:operator.pow,ast.Mod:operator.mod}
    functions={name:getattr(math,name) for name in ("sin","cos","tan","asin","acos","atan","sqrt","log","log10","exp","floor","ceil","fabs")}
    functions.update(abs=abs,round=round)
    def evaluate(node):
        if isinstance(node,ast.Expression):
            return evaluate(node.body)
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):
            return node.value
        if isinstance(node,ast.Name) and node.id in ("pi","e","tau"):
            return getattr(math,node.id)
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
            return evaluate(node.operand)*(1 if isinstance(node.op,ast.UAdd) else -1)
        if isinstance(node,ast.BinOp) and type(node.op) in operators:
            a,b=evaluate(node.left),evaluate(node.right)
            if isinstance(node.op,ast.Pow) and (abs(b)>1000 or abs(a)>1e100):
                raise RuntimeError("乘方数值过大。")
            return operators[type(node.op)](a,b)
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in functions and not node.keywords:
            return functions[node.func.id](*[evaluate(arg) for arg in node.args])
        raise RuntimeError("不支持的表达式，请使用数字、运算符或科学函数。")
    if len(source)>1000:
        raise RuntimeError("表达式过长。")
    value = evaluate(ast.parse(source,mode="eval"))
    return Result("{} = {}".format(expr, value))


def shutdown(job: Job) -> Result:
    action = job.opt("action") or "shutdown"
    minutes = max(0, int(job.number("minutes", 30)))
    if action != "cancel" and not job.flag("confirm"):
        raise RuntimeError("请勾选「我确认执行」。")
    seconds = minutes * 60
    if sys.platform == "win32":
        if action == "cancel":
            run_cmd(["shutdown", "/a"])
            return Result("已取消关机计划。")
        flag = {"shutdown": "/s", "restart": "/r", "sleep": "/h"}[action]
        if action == "sleep":
            run_cmd(["shutdown", "/h"])
        else:
            run_cmd(["shutdown", flag, "/t", str(seconds)])
        return Result("已计划 {}，{} 分钟后执行。可用「取消」撤销。".format(action, minutes))
    if sys.platform == "darwin":
        if action == "cancel":
            run_cmd(["killall", "shutdown"])
            return Result("已尝试取消。")
        if action == "sleep":
            run_cmd(["pmset", "sleepnow"])
            return Result("正在休眠。")
        flag = "-h" if action == "shutdown" else "-r"
        run_cmd(["sudo", "shutdown", flag, "+{}".format(minutes)])
        return Result("已提交给 shutdown。macOS 可能要求输入管理员密码。")
    if action == "cancel":
        run_cmd(["shutdown", "-c"])
        return Result("已取消。")
    if action == "sleep":
        run_cmd(["systemctl", "suspend"])
        return Result("正在休眠。")
    flag = "-h" if action == "shutdown" else "-r"
    run_cmd(["shutdown", flag, "+{}".format(minutes)])
    return Result("已计划。")
