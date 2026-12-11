"""End-to-end: iplotx timetree with linear geological time axis (experimental).

Tests the experimental pipeline that requires ``iplotx`` + ``ete4``:
``ete4.Tree()`` → ``iplotx.tree()`` → ``spec_from_iplotx()`` →
``add_geo_axis()`` → ``GeoAxisResult.finalize()``.

Requires the optional dependency ``geophylo[iplotx]``.  When iplotx or ete4
is not installed, the entire module is skipped.
"""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pytest

ipx = pytest.importorskip("iplotx")
ete4 = pytest.importorskip("ete4")

from geophylo import add_geo_axis  # noqa: E402
from geophylo.adapter import spec_from_iplotx  # noqa: E402

pytestmark = pytest.mark.experimental

NEWICK = "((Nothosaurus:10.0, Placodus:5.0):10.0, (Ichthyosaurus:19.0, Ophthalmosaurus:60.0):30.0);"
ROOT_AGE = 245.0


class TestIplotxTimetreeE2E:
    """Full iplotx timetree → geo-axis pipeline."""

    def test_horizontal_layout_bottom_position(self):
        """Standard horizontal layout with bottom geo-axis."""
        t = ete4.Tree(NEWICK)
        fig, ax = plt.subplots(figsize=(10, 6))
        artist = ipx.tree(t, layout="horizontal", ax=ax, show=False)
        spec = spec_from_iplotx(artist, time_axis="x", age_conversion=1.0, root_age=ROOT_AGE)
        result = add_geo_axis(ax, spec=spec, position="bottom", ranks=["Period", "Epoch"])
        result.finalize()
        assert spec.mode == "root_distance"
        assert spec.root_age == ROOT_AGE
        rects = [a for a in result.artists if type(a).__name__ == "Rectangle"]
        assert len(rects) > 0
        plt.close(fig)

    def test_spec_age_range_from_layout(self):
        """age_range derived from the iplotx layout data domain."""
        t = ete4.Tree(NEWICK)
        fig, ax = plt.subplots(figsize=(10, 6))
        artist = ipx.tree(t, layout="horizontal", ax=ax, show=False)
        spec = spec_from_iplotx(artist, time_axis="x", age_conversion=1.0, root_age=ROOT_AGE)
        # Max root distance = 90 → min_age = 155
        assert spec.age_range[0] == pytest.approx(155.0, abs=1e-6)
        assert spec.age_range[1] == pytest.approx(245.0, abs=1e-6)
        plt.close(fig)

    def test_root_age_required(self):
        """root_age=None must raise CoordinateError."""
        t = ete4.Tree(NEWICK)
        fig, ax = plt.subplots(figsize=(10, 6))
        artist = ipx.tree(t, layout="horizontal", ax=ax, show=False)
        with pytest.raises(Exception, match="root_age"):
            spec_from_iplotx(artist, time_axis="x", age_conversion=1.0, root_age=None)
        plt.close(fig)

    def test_radial_layout_rejected(self):
        """Radial layout must be rejected (the linear pipeline does not support it)."""

        class _RadialArtist:
            """最小 TreeArtist 桩：暴露适配器用于拒绝的元数据。"""

            axes = None
            _ipx_internal_data = {"layout_coordinate_system": "polar"}

            def get_layout(self):  # pragma: no cover - 拒绝发生在读取布局之前
                raise AssertionError("拒绝分支不应读取布局")

        from geophylo.exceptions import AxesTypeError

        with pytest.raises(AxesTypeError, match="radial"):
            spec_from_iplotx(_RadialArtist(), time_axis="x", age_conversion=1.0, root_age=ROOT_AGE)
