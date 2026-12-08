"""Exercise the same preview/video/player lifecycle on original speckle goldens."""
from tests import test_slideshow_uneven as uneven


class SlideshowSpeckleTests(uneven.SlideshowUnevenTests):
    fixture_name = "slideshow_original_speckle.json"
    continuous_sequences = 20
