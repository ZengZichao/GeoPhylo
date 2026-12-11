"""年龄 → 数据坐标的纯函数（规范 4.3）。

坐标层不导入任何树库、不导入 ``Timescale``、不读取 ICS 数据，也不感知轴是
否被反向——反向由 Matplotlib 的视图变换负责，在此处再翻转会造成双重翻转。

宿主坐标由两个字段精确表达（A-003 的契约修正）：

* ``data_per_ma``：宿主数据单位 / Ma（比例）。根距离模式下每个 branch length
  单位 = c Ma 时为 ``1 / c``；纵向布局里根在最大端时为负数（方向）；
* ``data_origin``：宿主坐标原点（根在宿主坐标中的位置；绝对模式为年龄 0 的
  宿主坐标）。
"""

from __future__ import annotations

import math
from typing import Literal

from .._i18n import msg
from ..exceptions import CoordinateError

Mode = Literal["absolute_age", "root_distance"]

__all__ = ["age_to_data", "data_to_age"]


def _check_finite_number(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CoordinateError(
            msg(f"{name} must be a number, got {value!r}", f"{name} 必须是数值，得到 {value!r}")
        )
    number = float(value)
    if not math.isfinite(number):
        raise CoordinateError(
            msg(f"{name} must be finite, got {value!r}", f"{name} 必须是有限值，得到 {value!r}")
        )
    return number


def _check_scale(scale: float, *, mode: Mode) -> float:
    number = _check_finite_number(scale, "data_per_ma")
    if number == 0:
        raise CoordinateError(
            msg(
                f"data_per_ma must be non-zero, got {scale!r}",
                f"data_per_ma 不能为 0，得到 {scale!r}",
            )
        )
    if mode == "absolute_age" and number < 0:
        raise CoordinateError(
            msg(
                f"absolute_age mode requires data_per_ma > 0, got {scale!r}; axis direction "
                f"belongs to the Matplotlib view transform, not to the data contract",
                f"absolute_age 模式要求 data_per_ma > 0，得到 {scale!r}；"
                "轴方向由 Matplotlib 的视图变换负责，不属于数据契约",
            )
        )
    return number


def age_to_data(
    age_ma: float,
    *,
    mode: Mode,
    age_range: tuple[float, float],
    root_age: float | None = None,
    data_per_ma: float = 1.0,
    data_origin: float = 0.0,
) -> float:
    """把 Ma 年龄换算为宿主数据坐标。

    - ``absolute_age``：返回 ``data_origin + age_ma * data_per_ma``；
    - ``root_distance``：返回 ``data_origin + (root_age - age_ma) * data_per_ma``。

    ``data_per_ma`` 是宿主坐标的比例（宿主数据单位 / Ma）；``root_distance``
    模式允许为负（根在宿主坐标最大端的纵向布局）。运行期拒绝 NaN、非有限值、
    ``age_range`` 域外输入，以及比根更老的年龄，抛 ``CoordinateError``。
    """
    age = _check_finite_number(age_ma, "age_ma")
    scale = _check_scale(data_per_ma, mode=mode)
    origin = _check_finite_number(data_origin, "data_origin")
    lo, hi = age_range
    if age < lo - 1e-12 or age > hi + 1e-12:
        raise CoordinateError(
            msg(
                f"age_ma={age!r} lies outside spec.age_range=[{lo}, {hi}]; age_range sets the "
                f"legal domain of the conversion while the draw window sets the clipping bounds",
                f"age_ma={age!r} 超出 spec.age_range=[{lo}, {hi}] 的合法域；"
                "age_range 决定坐标换算的合法性域，绘制窗口决定裁剪边界",
            )
        )
    if mode == "absolute_age":
        return origin + age * scale
    if root_age is None:  # pragma: no cover - 构造期已校验
        raise CoordinateError(
            msg("root_distance mode requires a root_age", "root_distance 模式必须有 root_age")
        )
    root_distance = root_age - age
    if root_distance < 0:
        raise CoordinateError(
            msg(
                f"age_ma={age!r} is older than root_age={root_age!r}; "
                f"the root distance would be negative and is undefined",
                f"age_ma={age!r} 比 root_age={root_age!r} 更老；根距离将为负，无定义",
            )
        )
    return origin + root_distance * scale


def data_to_age(
    data_value: float,
    *,
    mode: Mode,
    root_age: float | None = None,
    data_per_ma: float = 1.0,
    data_origin: float = 0.0,
) -> float:
    """``age_to_data`` 的精确逆变换（不施加 ``age_range`` 域检查）。

    可见域推断需要对宿主 limits 求逆，而宿主 limits 可以合法地超出
    ``age_range``（例如 Bio.Phylo 给 xlim 加的取景留白），因此这里只做数学
    求逆，不做域校验。
    """
    value = _check_finite_number(data_value, "data_value")
    scale = _check_scale(data_per_ma, mode=mode)
    origin = _check_finite_number(data_origin, "data_origin")
    if mode == "absolute_age":
        return (value - origin) / scale
    if root_age is None:  # pragma: no cover - 构造期已校验
        raise CoordinateError(
            msg("root_distance mode requires a root_age", "root_distance 模式必须有 root_age")
        )
    return root_age - (value - origin) / scale
