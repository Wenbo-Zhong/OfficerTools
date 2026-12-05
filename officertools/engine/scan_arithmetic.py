"""Bounded vector arithmetic for the original x87 64-bit significand.

Two binary64 components retain the extra significand bits while each original
operation is rounded. Explicit stores and truncation remain separate.
"""
import numpy as np


def _pair(value):
    return value if isinstance(value, tuple) else (np.asarray(value, dtype="float64"), 0.)


def _normalize(high, low):
    total = high+low
    virtual = total-high
    return total, (high-(total-virtual))+(low-virtual)


def _extended(high, low):
    high, low = _normalize(high, low)
    _, exponent = np.frexp(high)
    unit = np.ldexp(np.ones_like(high), exponent-64)
    remainder = np.rint(low/unit)*unit
    return _normalize(high, remainder)


def add(a, b):
    ah, al = _pair(a)
    bh, bl = _pair(b)
    high, low = _normalize(ah, bh)
    return _extended(high, low+al+bl)


def sub(a, b):
    high, low = _pair(b)
    return add(a, (-high, -low))


def mul(a, b):
    ah, al = _pair(a)
    bh, bl = _pair(b)
    high = ah*bh
    ac, bc = ah*134217729., bh*134217729.
    ahi, bhi = ac-(ac-ah), bc-(bc-bh)
    alo, blo = ah-ahi, bh-bhi
    low = ((ahi*bhi-high)+ahi*blo)+alo*bhi+alo*blo
    return _extended(high, low+ah*bl+al*bh+al*bl)


def store(value):
    return _pair(value)[0]


def trunc(value):
    high, low = _pair(value)
    result = np.trunc(high)
    exact_high = result == high
    return result-np.where(exact_high & (low < 0) & (high > 0), 1., 0.)+np.where(
        exact_high & (low > 0) & (high < 0), 1., 0.)
