"""``CoordinateSpec``：线性布局的坐标语义唯一真值来源（规范 4.3）。

绘制函数不接受「你猜我的轴是什么」式的默认值；``from_data_limits()`` 是唯一
的范围推断入口，且默认拒绝执行。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from .._i18n import msg
from ..exceptions import CoordinateError, InvalidRangeError
from ..validation import (
    MODES,
    require_linear_numeric_axes,
    require_time_axis,
)
from .transform import age_to_data, data_to_age

if TYPE_CHECKING:  # pragma: no cover
    from matplotlib.axes import Axes

__all__ = ["CoordinateSpec"]


@dataclass(frozen=True)
class CoordinateSpec:
    """声明 ``time_axis``、``mode``、``age_range`` 与 ``root_age`` 的冻结契约。

    ``data_per_ma`` 给出宿主坐标的比例（宿主数据单位 / Ma，默认 1.0）与方向
    （根距离模式允许为负），``data_origin`` 给出宿主坐标的原点。适配器在
    branch length 单位不是 Ma 时（``age_conversion`` ≠ 1）用
    ``data_per_ma = 1 / age_conversion``、以及布局实际的根位置填写这两个字段；
    否则条带会画在错误的宿主坐标上。任意无法用比例表达的 callable 换算会被
    适配器拒绝。
    """

    time_axis: Literal["x", "y"]
    mode: Literal["absolute_age", "root_distance"]
    age_range: tuple[float, float]  # (min_age, max_age)，要求 0 <= min_age < max_age
    root_age: float | None = None  # mode == "root_distance" 时必填，否则必须为 None
    data_per_ma: float = 1.0  # 宿主数据单位 / Ma；根距离模式允许为负
    data_origin: float = 0.0  # 宿主坐标原点（根距离模式为根位置）

    def __post_init__(self) -> None:
        require_time_axis(self.time_axis)
        if self.mode not in MODES:
            raise CoordinateError(
                msg(
                    f'mode={self.mode!r} is not allowed; valid values are ["absolute_age", '
                    f'"root_distance"]',
                    f'mode={self.mode!r} 非法；合法取值为 ["absolute_age", "root_distance"]',
                )
            )
        lo, hi = self.age_range
        for name, value in (("age_range[0]", lo), ("age_range[1]", hi)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InvalidRangeError(
                    msg(
                        f"{name} must be a number, got {value!r}",
                        f"{name} 必须是数值，得到 {value!r}",
                    )
                )
            if not math.isfinite(float(value)):
                raise InvalidRangeError(
                    msg(
                        f"{name} must be finite, got {value!r}",
                        f"{name} 必须是有限值，得到 {value!r}",
                    )
                )
        lo, hi = float(lo), float(hi)
        if lo < 0:
            raise InvalidRangeError(
                msg(
                    f"age_range[0]={lo} must not be negative (ages are in Ma)",
                    f"age_range[0]={lo} 不能为负（年龄以 Ma 为单位）",
                )
            )
        if lo >= hi:
            raise InvalidRangeError(
                msg(
                    f"expected age_range to satisfy min < max, got ({lo}, {hi})",
                    f"要求 age_range 满足 min < max，得到 ({lo}, {hi})",
                )
            )
        object.__setattr__(self, "age_range", (lo, hi))
        if self.root_age is not None:
            if isinstance(self.root_age, bool) or not isinstance(self.root_age, (int, float)):
                raise CoordinateError(
                    msg(
                        f"root_age must be a number or None, got {self.root_age!r}",
                        f"root_age 必须是数值或 None，得到 {self.root_age!r}",
                    )
                )
            root = float(self.root_age)
            if not math.isfinite(root) or root < 0:
                raise CoordinateError(
                    msg(
                        f"root_age must be a non-negative finite value, got {self.root_age!r}",
                        f"root_age 必须是非负有限值，得到 {self.root_age!r}",
                    )
                )
            object.__setattr__(self, "root_age", root)
        if self.mode == "root_distance" and self.root_age is None:
            raise CoordinateError(
                msg(
                    'mode="root_distance" requires root_age (the root age comes from an external '
                    'time calibration; this library does not accept assumptions such as "branch '
                    'lengths are probably Ma")',
                    'mode="root_distance" 时 root_age 必填（根年龄来自外部时间校准结果，'
                    "本库不接受 branch length 大概率是 Ma 这类假设）",
                )
            )
        if self.mode == "absolute_age" and self.root_age is not None:
            raise CoordinateError(
                msg(
                    'mode="absolute_age" requires root_age to be None; the root age belongs '
                    "only to the root_distance mode",
                    'mode="absolute_age" 时 root_age 必须为 None；根年龄只属于 root_distance 模式',
                )
            )
        scale = self.data_per_ma
        if isinstance(scale, bool) or not isinstance(scale, (int, float)):
            raise CoordinateError(
                msg(
                    f"data_per_ma must be a number, got {scale!r}",
                    f"data_per_ma 必须是数值，得到 {scale!r}",
                )
            )
        scale = float(scale)
        if not math.isfinite(scale) or scale == 0:
            raise CoordinateError(
                msg(
                    f"data_per_ma must be a non-zero finite value, got {self.data_per_ma!r}",
                    f"data_per_ma 必须为非零有限值，得到 {self.data_per_ma!r}",
                )
            )
        if self.mode == "absolute_age" and scale < 0:
            raise CoordinateError(
                msg(
                    f"absolute_age mode requires data_per_ma > 0, got {self.data_per_ma!r}; "
                    f"axis direction belongs to the Matplotlib view transform",
                    f"absolute_age 模式要求 data_per_ma > 0，得到 {self.data_per_ma!r}；"
                    "轴方向由 Matplotlib 的视图变换负责",
                )
            )
        object.__setattr__(self, "data_per_ma", scale)
        origin = self.data_origin
        if isinstance(origin, bool) or not isinstance(origin, (int, float)):
            raise CoordinateError(
                msg(
                    f"data_origin must be a number, got {origin!r}",
                    f"data_origin 必须是数值，得到 {origin!r}",
                )
            )
        origin = float(origin)
        if not math.isfinite(origin):
            raise CoordinateError(
                msg(
                    f"data_origin must be finite, got {self.data_origin!r}",
                    f"data_origin 必须是有限值，得到 {self.data_origin!r}",
                )
            )
        object.__setattr__(self, "data_origin", origin)

    # -- 纯函数 -----------------------------------------------------------

    def age_to_data(self, age_ma: float) -> float:
        """年龄 → 数据坐标。不处理轴反向（视图变换已负责）。"""
        return age_to_data(
            age_ma,
            mode=self.mode,
            age_range=self.age_range,
            root_age=self.root_age,
            data_per_ma=self.data_per_ma,
            data_origin=self.data_origin,
        )

    def data_to_age(self, data_value: float) -> float:
        """数据坐标 → 年龄（``age_to_data`` 的精确逆；不施加 ``age_range`` 检查）。

        用于把宿主可见 limits 换算成年龄域（A-004 的可见域求交）；宿主 limits
        可以合法地落在 ``age_range`` 之外，因此这里不做域校验。
        """
        return data_to_age(
            data_value,
            mode=self.mode,
            root_age=self.root_age,
            data_per_ma=self.data_per_ma,
            data_origin=self.data_origin,
        )

    # -- 构造入口 ----------------------------------------------------------

    @classmethod
    def absolute(
        cls,
        *,
        time_axis: Literal["x", "y"],
        age_range: tuple[float, float],
        data_per_ma: float = 1.0,
        data_origin: float = 0.0,
    ) -> CoordinateSpec:
        """``absolute_age`` 模式的显式构造入口。"""
        return cls(
            time_axis=time_axis,
            mode="absolute_age",
            age_range=age_range,
            root_age=None,
            data_per_ma=data_per_ma,
            data_origin=data_origin,
        )

    @classmethod
    def root_distance(
        cls,
        *,
        time_axis: Literal["x", "y"],
        age_range: tuple[float, float],
        root_age: float,
        data_per_ma: float = 1.0,
        data_origin: float = 0.0,
    ) -> CoordinateSpec:
        """``root_distance`` 模式的显式构造入口。"""
        return cls(
            time_axis=time_axis,
            mode="root_distance",
            age_range=age_range,
            root_age=root_age,
            data_per_ma=data_per_ma,
            data_origin=data_origin,
        )

    @classmethod
    def from_data_limits(
        cls,
        ax: Axes,
        *,
        mode: Literal["absolute_age", "root_distance"],
        time_axis: Literal["x", "y"],
        root_age: float | None = None,
        data_per_ma: float = 1.0,
        data_origin: float = 0.0,
        acknowledge_inference: bool = False,
    ) -> CoordinateSpec:
        """唯一的范围推断入口，且默认拒绝执行。

        推断读取宿主 Axes 当前的 view limits（``get_xlim()``/``get_ylim()``）；
        轴被反向时返回的 ``(left, right)`` 可能 ``left > right``，入口统一按
        数值大小归一化为 ``(min, max)`` 后再构造。``data_per_ma`` /
        ``data_origin`` 与构造入口同义：前者的符号在根距离模式下表达方向。
        推断出的 ``age_range`` 始终以 Ma 表示。
        """
        if not acknowledge_inference:
            raise CoordinateError(
                msg(
                    "range inference is refused: inferring age_range from the Axes data limits "
                    "is an implicit assumption. Give age_range explicitly, or pass "
                    "acknowledge_inference=True "
                    "to confirm that the data range is trusted",
                    "范围推断被拒绝：从 Axes 数据范围推断 age_range 属于隐式假设。"
                    "请显式给出 age_range，或在确认数据范围可信时传 "
                    "acknowledge_inference=True 显式确认",
                )
            )
        if mode not in MODES:
            raise CoordinateError(msg(f"mode={mode!r} is not allowed", f"mode={mode!r} 非法"))
        require_time_axis(time_axis)
        if mode == "root_distance" and root_age is None:
            raise CoordinateError(
                msg(
                    'mode="root_distance" range inference also requires root_age; the Axes numeric '
                    "range carries no root-age information",
                    'mode="root_distance" 的范围推断同样必须提供 root_age；'
                    "Axes 数值范围本身不携带根年龄信息",
                )
            )
        if mode == "absolute_age" and root_age is not None:
            raise CoordinateError(
                msg(
                    'mode="absolute_age" requires root_age to be None',
                    'mode="absolute_age" 时 root_age 必须为 None',
                )
            )
        require_linear_numeric_axes(ax)
        scale = float(data_per_ma)
        if not math.isfinite(scale) or scale == 0:
            raise InvalidRangeError(
                msg(
                    f"data_per_ma must be a non-zero finite value, got {data_per_ma!r}",
                    f"data_per_ma 必须为非零有限值，得到 {data_per_ma!r}",
                )
            )
        if mode == "absolute_age" and scale < 0:
            raise InvalidRangeError(
                msg(
                    f"absolute_age mode requires data_per_ma > 0, got {data_per_ma!r}",
                    f"absolute_age 模式要求 data_per_ma > 0，得到 {data_per_ma!r}",
                )
            )
        origin = float(data_origin)
        if not math.isfinite(origin):
            raise InvalidRangeError(
                msg(
                    f"data_origin must be finite, got {data_origin!r}",
                    f"data_origin 必须是有限值，得到 {data_origin!r}",
                )
            )
        limits = ax.get_xlim() if time_axis == "x" else ax.get_ylim()
        lo, hi = sorted(float(v) for v in limits)
        if mode == "absolute_age":
            age_lo, age_hi = (lo - origin) / scale, (hi - origin) / scale
            age_lo, age_hi = min(age_lo, age_hi), max(age_lo, age_hi)
            if age_lo < 0:
                raise InvalidRangeError(
                    msg(
                        f"the host Axes data range [{lo}, {hi}] contains negative values and "
                        f"cannot serve as age_range (ages are in Ma and non-negative)",
                        f"宿主 Axes 数据范围 [{lo}, {hi}] 含负值，无法作为 age_range"
                        "（年龄以 Ma 为单位且非负）",
                    )
                )
            return cls.absolute(
                time_axis=time_axis,
                age_range=(age_lo, age_hi),
                data_per_ma=scale,
                data_origin=origin,
            )
        assert root_age is not None  # absolute_age 分支已在上方拒绝 None
        root = float(root_age)
        age_a = root - (lo - origin) / scale
        age_b = root - (hi - origin) / scale
        age_lo, age_hi = min(age_a, age_b), max(age_a, age_b)
        if age_lo < 0 or age_hi <= 0:
            raise InvalidRangeError(
                msg(
                    f"the host Axes data range [{lo}, {hi}] yields an illegal age_range [{age_lo}, "
                    f"{age_hi}] under root_age={root}, data_per_ma={scale} and "
                    f"data_origin={origin}; root_age must not be smaller than the age at the "
                    f"upper end of the data range",
                    f"宿主 Axes 数据范围 [{lo}, {hi}] 在 root_age={root}、data_per_ma={scale}、"
                    f"data_origin={origin} 下推出非法 age_range [{age_lo}, {age_hi}]；"
                    "root_age 不得小于数据范围上界对应的年龄",
                )
            )
        return cls.root_distance(
            time_axis=time_axis,
            age_range=(age_lo, age_hi),
            root_age=root,
            data_per_ma=scale,
            data_origin=origin,
        )
