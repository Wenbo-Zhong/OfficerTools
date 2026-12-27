"""Bound the loss from byte compositing of opposing horizontal gray ramps."""
import fitz


def checked_ramp(page, fields, values):
    """Compare the continuous result to a single native gray scanline.

    This path only receives coextensive horizontal fields. Their luminance
    depends on x alone. Preserve every stop and the analytic slope, never
    substitute the scanline for the editable gradient.
    """
    if fields[0]["fill_opacity"] != 1:
        return None
    previous = 0
    for index, field in enumerate(fields):
        stops = field["gradient"]["stops"]
        start, end = stops[0][1][0], stops[-1][1][0]
        slope = end-start
        # Restrict the extension to opposing linear ramps. Accumulating
        # same-direction slopes and nonlinear tails can exceed the byte
        # budget after Office converts transparency to percentages.
        if (not slope or (index and (field["fill_opacity"] == 1 or previous*slope >= 0))
                or any(abs(gray-(start+x*slope)) > 1e-6 for x, (gray,) in stops)):
            return None
        previous = slope
    # Require at least four native sample intervals per gray level.
    if max(abs(a-b) for a, b in zip(values, values[1:])) > .25/255+1e-7:
        return None
    rect = fields[0]["rect"]
    if rect.width < 1 or rect.height < 2:
        return None
    y = (rect.y0+rect.y1)/2
    scale = 256/rect.width
    strip = page.get_pixmap(matrix=fitz.Matrix(scale, 0, 0, 1, -rect.x0*scale, -y),
                            clip=fitz.Rect(rect.x0, y, rect.x1, y+1),
                            colorspace=fitz.csGRAY, alpha=True)
    if (strip.width, strip.height, strip.n) != (256, 1, 2):
        return None
    samples = strip.samples
    if any(alpha != 255 for alpha in samples[1::2]):
        return None
    # Center the continuous and native means at whole-byte precision.
    # Reject disagreement instead of distorting the slope or clipping stops.
    error = [255*v-s for v, s in zip(values, samples[::2])]
    shift = round(sum(error)/(2*len(error)))
    if abs(shift) > 1 or any(abs(delta-shift) > 2.5 for delta in error):
        return None
    corrected = [v-shift/255 for v in values]
    return corrected if min(corrected) >= .2 and max(corrected) <= .8 else None
