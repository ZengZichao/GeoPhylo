"""iplotx 适配器（实验性）：从 ``TreeArtist`` 构造 ``CoordinateSpec``。

``spec_from_iplotx()`` 通过 ``artist.get_layout()`` 读取布局数据域，其余校验
逻辑与 Bio 侧一致，且同样**恒定产出 ``mode="root_distance"``**（iplotx
horizontal 布局的 x 同样是根距离）。它不接受 ``Axes``，因为 ``Axes`` 里没有
树的坐标信息。radial 布局被明确拒绝（4.8/6.2）。

宿主坐标的三种成分都进入返回的契约（A-003）：比例 ``data_per_ma = 1 /
age_conversion``、原点 ``data_origin = 根节点的时间维坐标``、方向（纵向布局根
在最大端时 ``data_per_ma`` 为负）。只接受能被该线性映射表达的换算；非线性
callable 被显式拒绝。

布局读取按 iplotx 1.8 的公开结构实现（``get_layout()`` 返回 pandas
``DataFrame``，列为 ``_ipx_layout_0/1``、索引为节点），同时保留对旧版
``{节点: (x, y)}`` 字典布局的兼容。根距离基线优先取自树根节点的坐标
（``_ipx_internal_data["root"]``），取不到时回退为时间维最小值（horizontal
/right 布局的根在最小端）；纵向布局（根在最大端）依赖根节点坐标才能得到
正确的符号，回退路径仅对根在最小端的布局成立。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Literal

from .._i18n import msg
from ..coordinate.spec import CoordinateSpec
from ..exceptions import AxesTypeError, CoordinateError
from ..validation import (
    require_linear_numeric_axes,
    require_time_axis,
    resolve_age_conversion_scale,
)

__all__ = ["spec_from_iplotx"]


def spec_from_iplotx(
    artist,
    *,
    time_axis: Literal["x", "y"],
    age_conversion: float | Callable[[float], float],
    root_age: float | None = None,
) -> CoordinateSpec:
    """从 iplotx ``TreeArtist`` 构造 ``mode="root_distance"`` 的 ``CoordinateSpec``（实验性）。"""
    require_time_axis(time_axis)
    if not hasattr(artist, "get_layout") or not hasattr(artist, "axes"):
        raise CoordinateError(
            msg(
                f"artist must be an iplotx TreeArtist (exposing .axes and get_layout()), got "
                f"{type(artist).__name__}",
                f"artist 必须是 iplotx 的 TreeArtist（暴露 .axes 与 get_layout()），"
                f"得到 {type(artist).__name__}",
            )
        )
    if root_age is None:
        raise CoordinateError(
            msg(
                "root_age is required (the root age comes from an external time calibration; this "
                "library does not accept assumptions such as 'branch lengths are probably Ma')",
                "root_age 必填（根年龄来自外部时间校准结果，本库不接受 branch length "
                "大概率是 Ma 这类假设）",
            )
        )
    if (
        isinstance(root_age, bool)
        or not isinstance(root_age, (int, float))
        or not math.isfinite(float(root_age))
        or float(root_age) < 0
    ):
        raise CoordinateError(
            msg(
                f"root_age must be a non-negative finite number, got {root_age!r}",
                f"root_age 必须是非负有限数值，得到 {root_age!r}",
            )
        )
    # 与 Bio 侧共用同一份解析与线性性探测。
    convert, data_per_ma_magnitude = resolve_age_conversion_scale(age_conversion)

    _reject_radial(artist)

    layout = artist.get_layout()
    positions = _layout_positions(layout)
    if positions is None:
        raise CoordinateError(
            msg(
                "could not read node coordinates from TreeArtist.get_layout(); check the layout "
                "object structure of the pinned iplotx version",
                "无法从 TreeArtist.get_layout() 读取节点坐标；"
                "请核对其锁定的 iplotx 版本的布局对象结构",
            )
        )
    # 旧版布局可能返回 {node: complex}，对 complex 迭代会抛 TypeError。
    # 先判 isinstance(pair, complex)，再判可迭代元素的复数。
    if any(
        isinstance(pair, complex)
        or (isinstance(pair, (tuple, list)) and any(isinstance(v, complex) for v in pair))
        for pair in positions.values()
    ):
        raise AxesTypeError(
            msg(
                "iplotx radial layout detected (polar-shaped layout data); the experimental API "
                "does not promise to adapt iplotx radial through "
                "add_geo_ring()/spec_from_iplotx(); draw the circular tree yourself on a native "
                "polar Axes following spec 6.3; see user-guide.en.md FAQ Q13",
                "检测到 iplotx radial 布局（极坐标形式的布局数据）；"
                "实验性 API 不承诺通过 add_geo_ring()/spec_from_iplotx() 适配 iplotx radial，"
                "环形树请按规范 6.3 的配方在原生极坐标 Axes 上自绘；"
                "见 docs/user-guide.zh.md FAQ Q13",
            )
        )
    ax = artist.axes
    if ax is not None:
        import matplotlib.projections.polar

        if isinstance(ax, matplotlib.projections.polar.PolarAxes):
            raise AxesTypeError(
                msg(
                    "iplotx radial layout is not supported: the host Axes is a polar Axes; draw "
                    "the circular tree yourself following 6.3",
                    "iplotx radial 布局不支持：宿主 Axes 是极坐标 Axes；环形树请按 6.3 配方自绘",
                )
            )
        require_linear_numeric_axes(ax, name="artist.axes")

    time_values = [pos[0] if time_axis == "x" else pos[1] for pos in positions.values()]
    root_time = _root_time(artist, positions, time_axis, fallback=min(time_values))
    # 布局的方向：所有节点应位于根的同一侧。纵向布局的根在最大端，
    # 此时 data_per_ma 取负号，宿主映射才是 data = root_time - 根距离。
    deltas = [float(value) - root_time for value in time_values]
    tolerance = 1e-9 * max(1.0, max(abs(delta) for delta in deltas))
    positive = [delta for delta in deltas if delta > tolerance]
    negative = [delta for delta in deltas if delta < -tolerance]
    if positive and negative:
        raise CoordinateError(
            msg(
                "the iplotx layout places nodes on both sides of the root along the time axis; "
                "a root-distance contract can only express a layout where every node lies on "
                "one side of the root",
                "iplotx 布局在时间维上把节点放在根的两侧；根距离契约只能表达所有节点位于"
                "根同一侧的布局",
            )
        )
    direction = -1.0 if negative else 1.0
    # age_conversion 必须作用在布局的根距离上（branch length 单位 → Ma）：
    # 省略换算会让 age_range 随单位缩放静默错位。换算比例与方向同时进入返回
    # 的契约，否则条带与树的宿主坐标不一致（A-003）。
    ma_distances: list[float] = []
    for value in time_values:
        distance = abs(float(value) - root_time)
        ma = float(convert(distance))
        if not math.isfinite(ma) or ma < 0:
            raise CoordinateError(
                msg(
                    f"age_conversion produced an invalid Ma distance {ma!r} (layout root distance "
                    f"{distance!r}); converted distances must be non-negative and finite",
                    f"age_conversion 产生了非法的 Ma 距离 {ma!r}（布局根距离 {distance!r}）；"
                    "换算结果必须非负且有限",
                )
            )
        ma_distances.append(ma)
    max_distance = max(ma_distances, default=0.0)
    root = float(root_age)
    min_age = root - max_distance
    if min_age < 0:
        raise CoordinateError(
            msg(
                f"the maximum root distance in the layout data is {max_distance!r}, exceeding "
                f"root_age={root}; re-check root_age or age_conversion",
                f"布局数据域的最大根距离为 {max_distance!r}，超过 root_age={root}；"
                "请核对 root_age 或 age_conversion",
            )
        )
    return CoordinateSpec.root_distance(
        time_axis=time_axis,
        age_range=(min_age, root),
        root_age=root,
        data_per_ma=direction * data_per_ma_magnitude,
        data_origin=root_time,
    )


def _reject_radial(artist) -> None:
    """iplotx 1.8 起可通过布局元数据直接识别 radial；旧版走复数坐标检测。"""
    internal = getattr(artist, "_ipx_internal_data", None)
    if isinstance(internal, dict):
        coord_system = internal.get("layout_coordinate_system")
        if coord_system == "polar":
            raise AxesTypeError(
                msg(
                    "iplotx radial layout detected (layout_coordinate_system='polar'); the "
                    "experimental API does not promise to adapt iplotx radial through "
                    "add_geo_ring()/spec_from_iplotx(); draw the circular tree yourself on a "
                    "native polar Axes following spec 6.3; see user-guide.en.md FAQ Q13",
                    "检测到 iplotx radial 布局（layout_coordinate_system='polar'）；"
                    "实验性 API 不承诺通过 add_geo_ring()/spec_from_iplotx() 适配 iplotx radial，"
                    "环形树请按规范 6.3 的配方在原生极坐标 Axes 上自绘；"
                    "见 docs/user-guide.zh.md FAQ Q13",
                )
            )
    get_layout_name = getattr(artist, "get_layout_name", None)
    if callable(get_layout_name):
        try:
            name = get_layout_name()
        except Exception:  # pragma: no cover - 元数据读取失败时交给后续检测
            name = None
        if name == "radial":
            raise AxesTypeError(
                msg(
                    "iplotx radial layout detected (get_layout_name() == 'radial'); the "
                    "experimental API does not promise to adapt iplotx radial through "
                    "add_geo_ring()/spec_from_iplotx(); draw the circular tree yourself on a "
                    "native polar Axes following spec 6.3; see user-guide.en.md FAQ Q13",
                    "检测到 iplotx radial 布局（get_layout_name() == 'radial'）；"
                    "实验性 API 不承诺通过 add_geo_ring()/spec_from_iplotx() 适配 iplotx radial，"
                    "环形树请按规范 6.3 的配方在原生极坐标 Axes 上自绘；"
                    "见 docs/user-guide.zh.md FAQ Q13",
                )
            )


def _root_time(artist, positions: dict, time_axis: str, *, fallback: float) -> float:
    """根节点在时间维上的坐标；取不到根节点时回退到调用方给定的基线。"""
    internal = getattr(artist, "_ipx_internal_data", None)
    root_node = internal.get("root") if isinstance(internal, dict) else None
    if root_node is not None:
        root_pos = positions.get(root_node)
        if root_pos is not None:
            return float(root_pos[0] if time_axis == "x" else root_pos[1])
    return fallback


def _layout_positions(layout) -> dict | None:
    """尽力读取 ``{节点: (x, y)}`` 布局数据（按锁定的 iplotx 版本核对）。

    iplotx >= 1.8：``get_layout()`` 返回 pandas ``DataFrame``（``_ipx_layout_0/1``
    两列，索引为节点）；旧版返回 ``{节点: (x, y)}`` 字典或带 ``.layout`` 等属性
    的对象。三种形态都归一化为字典。
    """
    if hasattr(layout, "to_numpy") and hasattr(layout, "columns"):
        # pandas DataFrame（duck-typing，避免硬依赖 pandas）。
        columns = [c for c in layout.columns if str(c).startswith("_ipx_layout_")]
        if len(columns) < 2:
            columns = list(layout.columns)
        if len(columns) < 2:
            return None
        try:
            values = layout[list(columns[:2])].to_numpy(dtype=float)
        except (TypeError, ValueError):  # pragma: no cover - 非数值布局
            return None
        if values.ndim != 2 or values.shape[1] < 2 or len(values) == 0:
            return None
        return {
            node: (float(row[0]), float(row[1]))
            for node, row in zip(layout.index, values, strict=True)
        }
    for attr in ("layout", "positions", "coords"):
        candidate = getattr(layout, attr, None)
        if isinstance(candidate, dict) and candidate:
            first = next(iter(candidate.values()))
            if isinstance(first, (tuple, list, complex)):
                return candidate
    if isinstance(layout, dict) and layout:
        first = next(iter(layout.values()))
        if isinstance(first, (tuple, list, complex)):
            return layout
    return None
