"""Convert tagged display pixels to a common sRGB comparison space."""
import io

from PIL import ImageCms


def srgb_transform(profile, mode):
    source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
    target = ImageCms.createProfile("sRGB")
    return ImageCms.buildTransform(source, target, mode, "RGB")


def srgb_image(image, profile, label):
    try:
        return ImageCms.applyTransform(image, srgb_transform(profile, image.mode))
    except (OSError, ValueError, TypeError, ImageCms.PyCMSError) as error:
        raise ValueError(f"{label}的 ICC 色彩配置无效或与像素格式不符。") from error
