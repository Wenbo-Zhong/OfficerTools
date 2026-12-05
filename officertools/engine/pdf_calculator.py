"""Bounded ISO 32000 Type 4 calculator, never a general PostScript interpreter."""
import math
import re
from dataclasses import dataclass


_MIN, _MAX, _MASK = -(1 << 31), (1 << 31)-1, (1 << 32)-1
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\Z")
_OPERATORS = frozenset("""
abs add atan ceiling cos cvi cvr div exp floor idiv ln log mod mul neg
round sin sqrt sub truncate and bitshift eq false ge gt le lt ne not or true xor
copy dup exch index pop roll
""".split())


@dataclass(frozen=True)
class _Conditional:
    yes: tuple
    no: tuple = ()


def _parse(data):
    if len(data) > 262144:
        raise ValueError("PDF calculator code limit")
    # PDF whitespace, PDF decimal numbers, comments, and syntactic braces.
    # Strings, names, exponent/radix syntax, variables and procedures are absent.
    text = re.sub(rb"%[^\r\n]*", b" ", data).decode("ascii")
    tokens = re.findall(r"[{}]|[^\x00\t\n\f\r {}]+", text)
    if len(tokens) > 16384:
        raise ValueError("PDF calculator instruction limit")
    cursor, sensitive = 0, False

    def block(depth):
        nonlocal cursor, sensitive
        if depth > 32 or cursor >= len(tokens) or tokens[cursor] != "{":
            raise ValueError("Invalid PDF calculator expression")
        cursor += 1
        code = []
        while cursor < len(tokens) and tokens[cursor] != "}":
            token = tokens[cursor]
            if token == "{":
                yes, no = block(depth+1), ()
                conditional = "if"
                if cursor < len(tokens) and tokens[cursor] == "{":
                    no, conditional = block(depth+1), "ifelse"
                if cursor >= len(tokens) or tokens[cursor] != conditional:
                    raise ValueError("PDF calculator braces need if/ifelse")
                code.append(_Conditional(yes, no))
                cursor += 1
                continue
            cursor += 1
            if token in _OPERATORS:
                code.append(token)
                sensitive |= token in ("round", "bitshift")
            elif len(token) <= 128 and _NUMBER.fullmatch(token):
                number = float(token) if "." in token else int(token)
                if type(number) is int and not _MIN <= number <= _MAX:
                    number = float(number)
                if not math.isfinite(number):
                    raise ValueError("Non-finite PDF calculator literal")
                code.append(number)
            else:
                raise ValueError("Invalid PDF calculator token")
        if cursor >= len(tokens):
            raise ValueError("Unclosed PDF calculator expression")
        cursor += 1
        return tuple(code)

    program = block(0)
    if cursor != len(tokens):
        raise ValueError("Trailing PDF calculator expression")
    return program, sensitive


def _signed(value):
    value &= _MASK
    return value if value <= _MAX else value-(1 << 32)


def _execute(program, value, renderer=False):
    stack, promoted = [float(value)], False

    def push(value):
        if len(stack) >= 100:
            raise ValueError("PDF calculator stack overflow")
        if type(value) in (int, float) and not math.isfinite(value):
            raise ValueError("Non-finite PDF calculator result")
        stack.append(value)

    def pop(kind=None):
        if not stack:
            raise ValueError("PDF calculator stack underflow")
        value = stack.pop()
        valid = (kind is None or kind == "number" and type(value) in (int, float)
                 or kind is int and type(value) is int or kind is bool and type(value) is bool)
        if not valid:
            raise ValueError("PDF calculator operand type")
        return value

    def integer(value):
        nonlocal promoted
        if _MIN <= value <= _MAX:
            return value
        promoted = True
        return float(value)

    def count(value, maximum):
        if not 0 <= value <= maximum:
            raise ValueError("PDF calculator stack index/count")
        return value

    def execute(code):
        for op in code:
            if isinstance(op, _Conditional):
                execute(op.yes if pop(bool) else op.no)
            elif not isinstance(op, str):
                push(op)
            elif op in ("true", "false"):
                push(op == "true")
            elif op == "pop":
                pop()
            elif op == "dup":
                a = pop()
                push(a)
                push(a)
            elif op == "exch":
                b, a = pop(), pop()
                push(b)
                push(a)
            elif op == "copy":
                n = count(pop(int), len(stack))
                for a in stack[-n:] if n else ():
                    push(a)
            elif op == "index":
                n = count(pop(int), len(stack)-1)
                push(stack[-n-1])
            elif op == "roll":
                j, n = pop(int), pop(int)
                count(n, len(stack))
                if n and j % n:
                    j %= n
                    stack[-n:] = stack[-j:]+stack[-n:-j]
            elif op in ("eq", "ne"):
                b, a = pop(), pop()
                same = (type(a) is type(b) or type(a) in (int, float) and type(b) in (int, float))
                equal = same and a == b
                push(equal if op == "eq" else not equal)
            elif op in ("and", "or", "xor"):
                b, a = pop(), pop()
                if type(a) is not type(b) or type(a) not in (bool, int):
                    raise ValueError("PDF calculator boolean/bitwise operand type")
                result = a & b if op == "and" else a | b if op == "or" else a ^ b
                push(bool(result) if type(a) is bool else result)
            elif op == "not":
                a = pop()
                if type(a) is bool:
                    push(not a)
                elif type(a) is int:
                    push(~a)
                else:
                    raise ValueError("PDF calculator not operand type")
            elif op == "bitshift":
                shift, a = pop(int), pop(int)
                if abs(shift) >= 32:
                    push(a if renderer else 0)
                else:
                    push(_signed((a & _MASK) << shift if shift >= 0 else (a & _MASK) >> -shift))
            elif op in ("idiv", "mod"):
                b, a = pop(int), pop(int)
                if b == 0:
                    raise ValueError("Undefined PDF calculator integer division")
                quotient = (abs(a)//abs(b))*(-1 if (a < 0) != (b < 0) else 1)
                if op == "idiv" and not _MIN <= quotient <= _MAX:
                    raise ValueError("PDF calculator integer division range")
                push(quotient if op == "idiv" else a-quotient*b)
            elif op in ("add", "sub", "mul", "div", "exp", "atan", "ge", "gt", "le", "lt"):
                b, a = pop("number"), pop("number")
                if op in ("add", "sub", "mul"):
                    result = a+b if op == "add" else a-b if op == "sub" else a*b
                    push(integer(result) if type(a) is type(b) is int else float(result))
                elif op == "div":
                    push(a/b)
                elif op == "exp":
                    push(math.pow(a, b))
                elif op == "atan":
                    if a == b == 0:
                        raise ValueError("Undefined PDF calculator atan")
                    push(math.degrees(math.atan2(a, b)) % 360)
                else:
                    push(a >= b if op == "ge" else a > b if op == "gt" else a <= b if op == "le" else a < b)
            else:
                a = pop("number")
                if op in ("abs", "neg"):
                    result = abs(a) if op == "abs" else -a
                    push(integer(result) if type(a) is int else result)
                elif op in ("ceiling", "floor", "round", "truncate"):
                    if type(a) is int:
                        push(a)
                    else:
                        result = (math.ceil(a) if op == "ceiling" else math.floor(a) if op == "floor"
                                  else math.trunc(a) if op == "truncate"
                                  else math.ceil(a-.5) if renderer and a < 0 else math.floor(a+.5))
                        push(float(result))
                elif op == "cvi":
                    result = math.trunc(a)
                    if not _MIN <= result <= _MAX:
                        raise ValueError("PDF calculator cvi range")
                    push(result)
                elif op == "cvr":
                    push(float(a))
                elif op == "sqrt":
                    push(math.sqrt(a))
                elif op in ("sin", "cos"):
                    push((math.sin if op == "sin" else math.cos)(math.radians(a % 360)))
                elif op in ("ln", "log"):
                    push((math.log if op == "ln" else math.log10)(a))
                else:
                    raise ValueError("Unknown PDF calculator operator")

    execute(program)
    if any(type(value) not in (int, float) for value in stack):
        raise ValueError("PDF calculator output must be numeric")
    return tuple(stack), promoted


def compile_calculator(data, ranges):
    """Compile conditional syntax once and require exactly Range's outputs."""
    try:
        program, sensitive = _parse(data)
    except UnicodeError as error:
        raise ValueError("Invalid PDF calculator encoding") from error

    def raw(value, office):
        try:
            result, promoted = _execute(program, value)
            if len(result) != len(ranges):
                raise ValueError("PDF calculator output count")
            if office and promoted:
                # Native renderers do not consistently promote overflowing
                # integers. Retain this paint rather than invent its appearance.
                raise ValueError("Calculator integer promotion differs from source renderer")
            if office and sensitive:
                reference, _ = _execute(program, value, renderer=True)
                clip = lambda values: tuple(min(b, max(a, v)) for v, (a, b) in zip(values, ranges))
                if len(reference) != len(result) or clip(reference) != clip(result):
                    raise ValueError("Calculator operation differs from source renderer")
            return result
        except ArithmeticError as error:
            raise ValueError("Undefined PDF calculator result") from error
    return raw
