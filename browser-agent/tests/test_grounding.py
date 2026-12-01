# SPDX-License-Identifier: AGPL-3.0-only
"""The coordinate arithmetic of the visual fallback (SPEC §223): pure, no browser."""
import pytest

from browser_agent import grounding as g

DESKTOP = {"vw": 1280, "vh": 800, "dpr": 1, "sx": 0, "sy": 0}


def test_rel1000_is_a_fraction_of_the_viewport():
    assert g.to_client(500, 500, "rel1000", DESKTOP) == (640, 400)
    assert g.to_client(0, 0, "rel1000", DESKTOP) == (0, 0)
    # the last pixel is still inside the viewport (elementFromPoint(1280, 800) would be outside)
    assert g.to_client(1000, 1000, "rel1000", DESKTOP) == (1279, 799)


@pytest.mark.parametrize("dpr", [1, 2, 3])
def test_rel1000_does_not_depend_on_the_device_pixel_ratio(dpr):
    # the picture covers the viewport: a 2560x1600 screenshot (DPR 2) and a 1280x800 one agree
    assert g.to_client(250, 750, "rel1000", {**DESKTOP, "dpr": dpr}) == (320, 600)


def test_px_uses_the_size_of_the_picture_the_model_saw():
    # brain-assist shrinks a 1280x800 shot to 896 px wide; a DPR 2 shot is 2560 wide before that
    assert g.to_client(448, 280, "px", DESKTOP, 896, 560) == (640, 400)
    assert g.to_client(1280, 800, "px", {**DESKTOP, "dpr": 2}, 2560, 1600) == (640, 400)


def test_mobile_viewport():
    phone = {"vw": 390, "vh": 844, "dpr": 3, "sx": 0, "sy": 0}
    assert g.to_client(500, 500, "rel1000", phone) == (195, 422)
    assert g.to_client(585, 1266, "px", phone, 1170, 2532) == (195, 422)


def test_the_point_follows_the_page_when_it_scrolled():
    then = {**DESKTOP, "sy": 0}
    now = {**DESKTOP, "sy": 100}
    # a spot 300 px from the top is now 200 px from the top
    assert g.to_current(640, 300, then, now) == (640, 200)
    # scrolled the other way
    assert g.to_current(640, 300, {**DESKTOP, "sy": 200}, {**DESKTOP, "sy": 100}) == (640, 400)


def test_a_spot_that_scrolled_out_or_a_resized_viewport_is_refused():
    assert g.to_current(640, 50, DESKTOP, {**DESKTOP, "sy": 500}) is None
    assert g.to_current(640, 400, DESKTOP, {**DESKTOP, "vw": 390}) is None
    assert g.to_current(640, 400, DESKTOP, DESKTOP) == (640, 400)


@pytest.mark.parametrize("args", [
    (1001, 0, "rel1000"), (-1, 0, "rel1000"), (float("nan"), 0, "rel1000"), ("x", 0, "rel1000"),
    (0, 0, "elsewhere"), (10, 10, "px"),     # px without the picture size
])
def test_nonsense_is_refused(args):
    with pytest.raises(ValueError):
        g.to_client(*args, DESKTOP)


def test_a_bad_view_is_refused():
    with pytest.raises(ValueError):
        g.to_client(1, 1, "rel1000", {"vw": 0, "vh": 800})
    with pytest.raises(ValueError):
        g.to_client(1, 1, "rel1000", None)
