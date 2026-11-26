"""Workflow pieces: image names, looks, sheet layout, picks. Fast; no AI models needed."""

import numpy as np

from kaleido import params as pm
from kaleido.cli import apply_look
from kaleido.explore import compose_sheet, sample, slug


def test_slug_is_short_and_unique():
    a = slug("02877-1700903147-photograph of (ink) dropped into water")
    b = slug("02877-3094834501-photograph of (ink) dropped into water")
    assert a == "ink_02877_3147" and b == "ink_02877_4501" and a != b
    assert slug("experimance_#2_example1_4k") == "experimance_2_example1_4k"


def test_looks():
    p = pm.load_preset(None)
    assert p["grade"]["calm_mode"] == "none"  # art is the default: least processing
    apply_look(p, "slide")
    g = p["grade"]
    assert g["calm_mode"] == "range" and g["ambient"] > 0 and g["edge_sat"] > 0
    apply_look(p, "art")
    assert p["grade"]["calm_mode"] == "none"


def test_sheet_padding_and_size():
    tiles = [np.full((9, 16, 3), 200, np.uint8) for _ in range(5)]
    s = compose_sheet(tiles, cols=2, pad=3)
    assert s.shape == (3 * 9 + 4 * 3, 2 * 16 + 3 * 3, 3)  # 3 rows (5 tiles, last row padded)
    assert (s[:3] == 0).all() and (s[:, :3] == 0).all()  # black padding all round


def test_explore_recipes_are_reproducible_and_area_override_keeps_the_rest():
    p1, s1, _ = sample(5, 1)
    p2, s2, _ = sample(5, 1)
    assert p1 == p2 and s1 == s2
    p3, _, _ = sample(5, 1, area="centre")
    assert p3["safe"]["area"] == "centre"
    p3["safe"]["area"] = p1["safe"]["area"]
    assert p3 == p1  # forcing the zone changes nothing else


def test_config_groups_by_file_name(tmp_path):
    from kaleido import config

    f = tmp_path / "kaleido.yaml"
    f.write_text('groups:\n  - match: ["experimance_*"]\n    art: {sample: {warp.amp: [0.03, 0.12]}}\n')
    s = config.settings_for("x/experimance_cross_1.jpg", "art", str(f))
    assert s["sample"] == {"warp.amp": [0.03, 0.12]}
    assert config.settings_for("x/02923-ink.webp", "art", str(f))["sample"] == {}  # other images: untouched
    assert config.settings_for("x/experimance_cross_1.jpg", "slide", str(f))["sample"] == {}  # art-only rule
    p = pm.load_preset(None)
    config.apply(p, 7, s)
    assert 0.03 <= p["warp"]["amp"] <= 0.12


def test_pyramid_levels_are_registered():
    """A horizontal/vertical ramp must read the same position at every level of detail (even for non-square sources)."""
    import numpy as np
    from kaleido.render_cpu import Pyramid, _trilinear
    h, w = 768, 1025
    x = np.tile(np.arange(w, dtype=np.float32), (h, 1))
    y = np.tile(np.arange(h, dtype=np.float32)[:, None], (1, w))
    pyr = Pyramid(np.stack([x, y, x], axis=2) / 1000.0)
    for lod in (0.0, 1.0, 2.0, 3.0, 4.0, 5.0):
        r, g, _ = _trilinear(pyr.flat, pyr.offs, pyr.ws, pyr.hs, pyr.n, 500.0, 300.0, lod)
        assert abs(r * 1000 - 500) < 1.0 and abs(g * 1000 - 300) < 1.0, (lod, r * 1000, g * 1000)


def test_vulkan_backend_matches_torch():
    """The ncnn conversion of a 1x model agrees with torch (needs ncnn, a hardware Vulkan device and the model file)."""
    import pytest
    pytest.importorskip("ncnn")
    pytest.importorskip("spandrel")
    from kaleido import models, vk
    try:
        path = models.find_model("1x_ArtClarity_strong")
        vk._device_index(vk._ncnn())
    except SystemExit:
        pytest.skip("no model file or no hardware Vulkan device")
    srgb = np.random.default_rng(0).random((200, 170, 3), dtype=np.float32)
    ref = models.run(srgb, str(path), 128, 8, "cpu", "t")
    got = models.run(srgb, str(path), 128, 8, "cpu", "t", backend="vulkan", fp16=True)
    assert np.abs(got - ref).max() < 0.05 and np.abs(got - ref).mean() < 0.005
