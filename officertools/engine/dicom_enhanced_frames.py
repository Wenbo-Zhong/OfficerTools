"""Associate Enhanced US frames using PS3.3 C.8.24.3.3 dimensions."""
import math

from pydicom.multival import MultiValue
from pydicom.uid import EnhancedUSVolumeStorage

def one(sequence, label):
    if sequence is None or len(sequence) != 1:
        raise ValueError("DICOM 增强调色板的{}必须包含且仅包含一个项目。".format(label))
    return sequence[0]


def functional(ds, frame, key):
    """A functional group cannot be both shared and per-frame."""
    found = []
    for name, index in (("PerFrameFunctionalGroupsSequence", frame),
                        ("SharedFunctionalGroupsSequence", 0)):
        groups = ds.get(name)
        if groups is None or not groups:
            continue
        if index >= len(groups):
            raise ValueError("DICOM 增强调色板逐帧功能组数量不足。")
        if key in groups[index]:
            found.append(one(groups[index][key].value, str(key)))
    if len(found) > 1:
        raise ValueError("DICOM 增强调色板功能组同时存在于共享与逐帧设置，维度冲突。")
    if not found:
        raise ValueError("DICOM 增强调色板缺少功能组：" + str(key))
    return found[0]


def value(item, key, length=None):
    if key not in item or item[key].value is None:
        raise ValueError("DICOM 增强调色板缺少维度属性：" + str(key))
    result = item[key].value
    values = tuple(result) if isinstance(result, (list, tuple, MultiValue)) else (result,)
    if length is not None and len(values) != length:
        raise ValueError("DICOM 增强调色板维度属性长度不一致：" + str(key))
    if not values or any(not math.isfinite(float(entry)) for entry in values):
        raise ValueError("DICOM 增强调色板维度属性必须为有限数值：" + str(key))
    return tuple(float(entry) for entry in values)


def groups(ds, count, assignments):
    if str(ds.get("SOPClassUID", "")) != str(EnhancedUSVolumeStorage):
        raise ValueError("DICOM 增强调色板目前需要具有明确空间、时间维度的增强超声影像。")
    if (str(ds.PhotometricInterpretation) != "MONOCHROME2" or int(ds.SamplesPerPixel) != 1
            or int(ds.BitsAllocated) not in (8, 16) or int(ds.BitsStored) != int(ds.BitsAllocated)
            or int(ds.PixelRepresentation) != 0 or "PixelData" not in ds):
        raise ValueError("DICOM 增强调色板需要增强超声的单通道无符号 8/16 位 MONOCHROME2 像素。")
    if ds.get("DimensionOrganizationType") not in ("3D", "3D_TEMPORAL"):
        raise ValueError("DICOM 增强调色板缺少明确的 3D 或 3D_TEMPORAL 维度组织。")
    dimensions = ds.get("DimensionIndexSequence") or []
    if len(dimensions) != 3:
        raise ValueError("DICOM 增强调色板需要时间、空间、数据类型三个维度。")
    pointers = []
    for dimension in dimensions:
        if "DimensionIndexPointer" not in dimension or "FunctionalGroupPointer" not in dimension:
            raise ValueError("DICOM 增强调色板缺少维度指针或功能组指针。")
        pointers.append((int(dimension.DimensionIndexPointer), int(dimension.FunctionalGroupPointer)))
    if pointers[1:] != [(0x00209301, 0x0020930E), (0x00189808, 0x00189807)]:
        raise ValueError("DICOM 增强调色板空间或数据类型维度指针不一致。")
    if pointers[0][0] in (0x00209301, 0x00189808):
        raise ValueError("DICOM 增强调色板时间维度指针重复。")
    per_frame = ds.get("PerFrameFunctionalGroupsSequence") or []
    if len(per_frame) != count:
        raise ValueError("DICOM 增强调色板逐帧功能组数量与声明帧数不一致。")
    shared = ds.get("SharedFunctionalGroupsSequence")
    if shared is not None:
        one(shared, "共享功能组")
    result, type_indices, type_values = [], {}, {}
    dimension_values = ({}, {})
    indexed, geometries = {}, {}
    for frame in range(count):
        content = functional(ds, frame, "FrameContentSequence")
        indices = value(content, "DimensionIndexValues", 3)
        if any(index < 1 or index != int(index) for index in indices):
            raise ValueError("DICOM 增强调色板维度索引必须是正整数。")
        kind_item = functional(ds, frame, "ImageDataTypeSequence")
        kind = str(kind_item.get("DataType", ""))
        if kind not in assignments:
            raise ValueError("DICOM 增强调色板数据类型缺少路径分派：" + kind)
        if type_indices.setdefault(indices[2], kind) != kind or type_values.setdefault(kind, indices[2]) != indices[2]:
            raise ValueError("DICOM 增强调色板数据类型与维度索引不一致。")
        position = value(functional(ds, frame, "PlanePositionVolumeSequence"), "ImagePositionVolume", 3)
        orientation = value(functional(ds, frame, "PlaneOrientationVolumeSequence"), "ImageOrientationVolume", 6)
        time = value(functional(ds, frame, pointers[0][1]), pointers[0][0])
        for dimension, actual in enumerate((time, position)):
            if dimension_values[dimension].setdefault(indices[dimension], actual) != actual:
                raise ValueError("DICOM 增强调色板同一维度索引对应不同空间或时间值，维度冲突。")
        key, geometry = indices[:2], (position, orientation, time)
        if key not in indexed:
            indexed[key] = len(result)
            result.append({})
            geometries[key] = geometry
        elif geometry != geometries[key]:
            raise ValueError("DICOM 增强调色板同组帧的空间位置、朝向或时间不一致。")
        group_index = indexed[key]
        if kind in result[group_index]:
            raise ValueError("DICOM 增强调色板同一空间时间位置存在重复数据类型帧：" + kind)
        result[group_index][kind] = frame
    expected = set(assignments)
    if ds.DimensionOrganizationType == "3D" and len(dimension_values[0]) != 1:
        raise ValueError("DICOM 增强调色板 3D 组织中出现多个时间维度。")
    for group in result:
        missing = expected - set(group)
        if missing:
            raise ValueError("DICOM 增强调色板同组缺少数据帧：" + "、".join(sorted(missing)))
    return result


def combine(ds, frames, plan, job):
    """Buffer raw bytes, not Python pixel lists; never spool frames to disk."""
    pending, pending_bytes, read, next_group = {}, 0, 0, 0
    count = plan.count
    for frame, (data, _, photometric) in enumerate(frames):
        if frame >= count:
            raise ValueError("DICOM 增强调色板解码帧数超过声明数量。")
        if photometric != "MONOCHROME2":
            raise ValueError("DICOM 增强调色板解码后的颜色解释不是 MONOCHROME2。")
        job.checkpoint(frame * 100 / count, "组合第 {} / {} 个数据帧".format(frame + 1, count))
        pending[frame] = data
        pending_bytes += len(data)
        read += 1
        while next_group < len(plan.groups) and all(index in pending for index in plan.groups[next_group].values()):
            group = plan.groups[next_group]
            raw = {kind: pending[index] for kind, index in group.items()}
            expected = int(ds.Rows) * int(ds.Columns) * (int(ds.BitsAllocated) // 8)
            if any(len(data) != expected for data in raw.values()):
                raise ValueError("DICOM 增强调色板解码后的像素数量与行列不一致。")
            image = plan.render(raw, job)
            for index in group.values():
                pending_bytes -= len(pending.pop(index))
            yield image, tuple(sorted(group.values()))
            next_group += 1
        if pending_bytes > 256 * 1024 ** 2:
            raise ValueError("DICOM 增强调色板待配对帧超过 256 MiB；请按空间时间组重新排列或拆分影像后再导出。")
    if read != count or pending or next_group != len(plan.groups):
        raise ValueError("DICOM 增强调色板帧数据不完整，无法完成全部空间时间组。")
