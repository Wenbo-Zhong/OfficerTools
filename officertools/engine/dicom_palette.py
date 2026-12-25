"""Expand DICOM segmented palettes with byte-based indirect offsets."""
import struct


def expand_segments(raw, depth, little_endian, expected):
    if depth not in (8, 16):
        raise ValueError("DICOM 分段调色板只支持 8/16 位。")
    if not isinstance(raw, bytes):
        raise ValueError("DICOM 分段调色板缺少有效字节数据。")
    unit = depth // 8
    endian = "<" if little_endian else ">"
    if len(raw) % unit:
        raise ValueError("DICOM 分段调色板字节数不完整。")
    data = list(raw) if unit == 1 else list(struct.unpack(endian + str(len(raw) // 2) + "H", raw))
    nodes, positions = [], {}
    cursor = 0
    while cursor < len(data):
        if cursor == len(data) - 1 and unit == 1 and data[cursor] == 0:
            break  # even-length padding of an 8-bit LUT element
        start = cursor
        if cursor + 2 > len(data):
            raise ValueError("DICOM 分段调色板段头不完整。")
        opcode, length = data[cursor:cursor + 2]
        cursor += 2
        if length <= 0:
            raise ValueError("DICOM 分段调色板段长度必须为正数。")
        if opcode == 0:
            end = cursor + length
            payload = data[cursor:end]
        elif opcode == 1:
            end = cursor + 1
            payload = data[cursor:end]
        elif opcode == 2:
            end = cursor + 4 // unit
            pointer = raw[cursor * unit:end * unit]
            if len(pointer) != 4:
                raise ValueError("DICOM 分段调色板间接偏移不完整。")
            low, high = struct.unpack(endian + "HH", pointer)
            payload = low | high << 16
        else:
            raise ValueError("DICOM 分段调色板存在未知段类型：" + str(opcode))
        if end > len(data):
            raise ValueError("DICOM 分段调色板段数据不完整。")
        positions[start * unit] = len(nodes)
        nodes.append((opcode, length, payload))
        cursor = end

    output = []

    def append_direct(node):
        opcode, length, payload = node
        if len(output) + length > expected:
            raise ValueError("DICOM 分段调色板超过描述符声明的长度。")
        if opcode == 0:
            output.extend(payload)
        elif opcode == 1:
            if not output:
                raise ValueError("DICOM 分段调色板不能以线性段开始。")
            first, last = output[-1], payload[0]
            output.extend(round(first + (last - first) * n / length) for n in range(1, length + 1))
        else:
            raise ValueError("DICOM 分段调色板间接段不能引用其他间接段。")

    for opcode, length, payload in nodes:
        if opcode == 2:
            if not output or payload not in positions:
                raise ValueError("DICOM 分段调色板间接偏移没有指向有效段。")
            start = positions[payload]
            if start + length > len(nodes):
                raise ValueError("DICOM 分段调色板引用的段数不足。")
            for node in nodes[start:start + length]:
                append_direct(node)
        else:
            append_direct((opcode, length, payload))
    if len(output) != expected:
        raise ValueError("DICOM 分段调色板展开长度与描述符不符。")
    return output
