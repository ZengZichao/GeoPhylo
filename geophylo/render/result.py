"""``GeoAxisResult`` 生命周期与宿主 Axes 状态快照（规范 4.5/5.1）。

key 注册表的状态直接挂在宿主 Axes 对象上（A-009）：全局表→result→host_ax
的强引用链会让 WeakKeyDictionary 的弱键永远无法回收。把所有权交给宿主后，
Axes 与其轨道状态是同一个可回收的引用环，关闭图窗并丢弃外部引用即可由 GC
回收。注册表不保证线程安全：并发绘制由调用方串行化。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

import matplotlib.colors
import matplotlib.transforms as mtransforms

from .._i18n import msg
from ..exceptions import CoordinateError, InvalidRangeError
from ..validation import (
    BORDERS,
    TICK_FORMATS,
    TICK_STYLES,
    TRACK_REGISTERS,
    require_bool,
    require_number,
)

if TYPE_CHECKING:  # pragma: no cover
    from matplotlib.axes import Axes

__all__ = [
    "AxesState",
    "GeoAxisResult",
    "lookup_track",
    "register_track",
    "release_track",
    "remove_all",
]

# 渲染参数全集（update() 只接受这些）；spec/position/timescale 不可原地更新。
RENDER_PARAMS = (
    "ranks",
    "thickness_ratio",
    "min_age",
    "max_age",
    "fill",
    "alpha",
    "label",
    "label_size",
    "label_color",
    "min_label_gap",
    "skip",
    "abbreviate",
    "border",
    "border_width",
    "border_color",
    "rotation",
    "tick_style",
    "tick_max_count",
    "tick_format",
    "track_register",
    "fallback_truncation",
)
FORBIDDEN_UPDATE_PARAMS = ("spec", "position", "timescale")


def _require_tick_max_count(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidRangeError(
            msg(
                f"{name} must be a positive integer, got {value!r}",
                f"{name} 必须是正整数，得到 {value!r}",
            )
        )
    return value


def _require_color_str(name: str, value: Any) -> None:
    if not isinstance(value, str):
        raise CoordinateError(
            msg(f"{name} must be a string, got {value!r}", f"{name} 必须是字符串，得到 {value!r}")
        )


def _require_color(name: str, value: Any, *, allow_auto: bool = False) -> None:
    """字符串且必须是 Matplotlib 能解析的颜色（或显式的 ``"auto"``）。

    仅检查类型不够：非法颜色字符串会在 Artist 创建阶段以原始 ``ValueError``
    冒泡，且发生在旧 Artist 已被清理之后（A-006）。这里在提交参数前就把
    它变成公共异常。
    """
    _require_color_str(name, value)
    if allow_auto and value == "auto":
        return
    if not matplotlib.colors.is_color_like(value):
        raise CoordinateError(
            msg(
                f"{name}={value!r} is not a valid Matplotlib colour",
                f"{name}={value!r} 不是 Matplotlib 能解析的颜色",
            )
        )


def _require_skip_names(name: str, value: Any) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise CoordinateError(
            msg(
                f"{name} must be a sequence of strings (not a bare string), got {value!r}",
                f"{name} 必须是字符串序列（不可为单个字符串），得到 {value!r}",
            )
        )
    names = tuple(value)
    for item in names:
        if not isinstance(item, str):
            raise CoordinateError(
                msg(
                    f"elements of {name} must be strings, got {item!r}",
                    f"{name} 的元素必须是字符串，得到 {item!r}",
                )
            )
    return names


def validate_render_params(merged: dict[str, Any]) -> None:
    """对合并后的渲染参数做与公共入口一致的取值域校验（4.4/4.11）。

    ``update()`` 与创建路径共用同一套约束：任何非法取值在这里抛公共异常，
    而不是下渗到 Matplotlib 后以原始 ``ValueError`` 冒泡。
    """
    if "thickness_ratio" in merged:
        require_number(
            "thickness_ratio",
            merged["thickness_ratio"],
            minimum=0.0,
            maximum=0.5,
            exclude_minimum=True,
        )
    if "alpha" in merged:
        require_number("alpha", merged["alpha"], minimum=0.0, maximum=1.0)
    if "label_size" in merged:
        require_number("label_size", merged["label_size"], minimum=0.0, exclude_minimum=True)
    if "min_label_gap" in merged:
        require_number("min_label_gap", merged["min_label_gap"], minimum=0.0)
    if "border_width" in merged:
        require_number("border_width", merged["border_width"], minimum=0.0)
    if "rotation" in merged:
        require_number("rotation", merged["rotation"])
    if "tick_max_count" in merged:
        _require_tick_max_count("tick_max_count", merged["tick_max_count"])
    for name in ("fill", "label", "abbreviate"):
        if name in merged:
            require_bool(name, merged[name])
    if "label_color" in merged:
        _require_color("label_color", merged["label_color"], allow_auto=True)
    if "border_color" in merged:
        _require_color("border_color", merged["border_color"])
    if "skip" in merged:
        _require_skip_names("skip", merged["skip"])
    if "tick_format" in merged:
        value = merged["tick_format"]
        # 可调用对象优先：允许调用方传入自定的 age -> str 规则。
        if not callable(value) and value not in TICK_FORMATS:
            raise InvalidRangeError(
                msg(
                    f"tick_format must be one of {TICK_FORMATS!r} or a callable (age -> str), got "
                    f"{value!r}",
                    f"tick_format 只能是 {TICK_FORMATS!r} 之一或可调用对象（age -> str），"
                    f"得到 {value!r}",
                )
            )
    if "track_register" in merged:
        value = merged["track_register"]
        if value not in TRACK_REGISTERS:
            raise InvalidRangeError(
                msg(
                    f"track_register must be one of {TRACK_REGISTERS!r}, got {value!r}",
                    f"track_register 只能是 {TRACK_REGISTERS!r} 之一，得到 {value!r}",
                )
            )
    if "fallback_truncation" in merged:
        value = merged["fallback_truncation"]
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 2
        ):
            raise InvalidRangeError(
                msg(
                    f"fallback_truncation must be an integer >= 2 or None, got {value!r}",
                    f"fallback_truncation 必须是 >= 2 的整数或 None，得到 {value!r}",
                )
            )


class AxesState:
    """宿主 Axes 的视图状态快照（limits、scale、autoscale 与 dataLim 包围盒）。"""

    def __init__(self, ax: Axes) -> None:
        self.xlim = tuple(ax.get_xlim())
        self.ylim = tuple(ax.get_ylim())
        self.xscale = ax.get_xscale()
        self.yscale = ax.get_yscale()
        self.autoscalex_on = ax.get_autoscalex_on()
        self.autoscaley_on = ax.get_autoscaley_on()
        self.datalim = ax.dataLim.frozen()

    def restore_to(self, ax: Axes) -> None:
        ax.set_xlim(*self.xlim)
        ax.set_ylim(*self.ylim)
        ax.set_xscale(self.xscale)
        ax.set_yscale(self.yscale)
        ax.set_autoscalex_on(self.autoscalex_on)
        ax.set_autoscaley_on(self.autoscaley_on)
        ax.dataLim = mtransforms.Bbox.from_bounds(*self.datalim.bounds)

    def matches(self, ax: Axes, *, tol: float = 1e-12) -> bool:
        """当前视图状态是否与本快照一致（浮点容差比较）。"""
        return (
            _bbox_close(ax.get_xlim(), self.xlim, tol)
            and _bbox_close(ax.get_ylim(), self.ylim, tol)
            and ax.get_xscale() == self.xscale
            and ax.get_yscale() == self.yscale
            and ax.get_autoscalex_on() == self.autoscalex_on
            and ax.get_autoscaley_on() == self.autoscaley_on
            and _bbox_close(ax.dataLim, self.datalim, tol)
        )


def _bbox_close(a: Any, b: Any, tol: float) -> bool:
    """比较两个包围盒或两组 limits：``Bbox`` 取其 ``bounds``，序列原样比较。

    空数据 Axes 的 ``dataLim`` 是 ``(inf, inf, -inf, -inf)``：直接相减会得到
    ``inf - inf = nan`` 并抛出 ``RuntimeWarning``，且把"未改动"误判为"已改动"，
    令自动还原失效。这里先做精确相等比较（覆盖同向无穷），再要求两侧
    都是有限值才做容差比较。
    """
    a_bounds = a.bounds if isinstance(a, mtransforms.Bbox) else tuple(a)
    b_bounds = b.bounds if isinstance(b, mtransforms.Bbox) else tuple(b)
    if len(a_bounds) != len(b_bounds):
        return False
    for x, y in zip(a_bounds, b_bounds, strict=False):
        if x == y:  # 同向无穷（未设置数据区间的 dataLim）也算一致
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            return False
        if abs(x - y) > tol:
            return False
    return True


class GeoAxisResult:
    """访问轨道 Axes、Artist 列表与生命周期方法的唯一入口（ADR-3）。

    ``add_geo_axis()`` 不可链式；调用方通过 ``result.geo_ax`` 访问轨道 Axes。

    ADR-3 记录见 ``docs/adr/ADR-3-result-object-not-axes.md``。
    """

    #: 子类在 ``__init__`` 中赋值；重复创建时用于比较不可变的数据源语义。
    _timescale: Any

    def __init__(
        self,
        *,
        host_ax: Axes,
        geo_ax: Axes,
        artists: list[Any],
        spec: Any,
        key: str | None,
        position: str,
        params: dict[str, Any],
        rebuild: Callable[[], None],
        sync_extra: Callable[[], None] | None = None,
        polar: bool = False,
        owns_axes: bool = True,
        preserved: bool = True,
    ) -> None:
        self.host_ax = host_ax
        self.geo_ax = geo_ax
        self.artists = artists
        self.spec = spec
        self.key = key
        #: 布局诊断：记录标签降级到哪一步，供用户诊断与测试断言。
        #: ``labels_shortened``/``labels_rotated`` 是"是否发生过"的布尔位；
        #: ``labels_shortened_n``/``labels_rotated_n`` 是计数，可直接被图注引用。
        self.labels_shortened: bool = False
        self.labels_rotated: bool = False
        self.labels_hidden: int = 0
        self.labels_shortened_n: int = 0
        self.labels_rotated_n: int = 0
        #: 布局诊断：``sync()`` 因空间不足以完成厚度重分配而保持上次布局时为
        #: ``True``（规范 4.5/5.1 的「标签降级诊断通道」记录）。
        self.sync_degraded: bool = False
        #: 刻度诊断：本轮绘制中被抽稀（``tick_style="ages"`` 的
        #: ``tick_max_count`` 上限）或像素间距过滤丢弃的候选刻度年龄数。
        #: ``tick_style="none"`` 时为 ``0``；``tick_style="boundaries"`` 不受
        #: 硬上限约束，只可能由像素间距造成（规范 4.6）。
        self.ticks_dropped: int = 0
        self.position = position
        self.params = dict(params)
        self._rebuild = rebuild
        self._sync_extra = sync_extra
        self._polar = polar
        self._owns_axes = owns_axes
        self._preserved = preserved
        self._state = AxesState(host_ax)
        self._finalized = False
        self._cid: int | None = None
        self._in_draw = False
        self._last_host_limits = (tuple(host_ax.get_xlim()), tuple(host_ax.get_ylim()))
        figure = host_ax.figure
        self._last_fig_size = tuple(
            figure.get_size_inches() if hasattr(figure, "get_size_inches") else (0.0, 0.0)
        )

    # -- draw_event 回调 ---------------------------------------------------

    def attach_draw_callback(self) -> None:
        """注册 draw_event 回调：检测到宿主变化时自动 sync 并做精确标签布局。"""
        self._cid = self.host_ax.figure.canvas.mpl_connect("draw_event", self._on_draw)

    def _on_draw(self, event) -> None:
        figure = self.host_ax.figure
        if self._in_draw or event.canvas is not figure.canvas:
            return
        self._in_draw = True
        try:
            limits = (tuple(self.host_ax.get_xlim()), tuple(self.host_ax.get_ylim()))
            get_size = getattr(figure, "get_size_inches", None)
            size = tuple(get_size()) if callable(get_size) else (0.0, 0.0)
            if limits != self._last_host_limits or size != self._last_fig_size:
                self._last_host_limits = limits
                self._last_fig_size = size
                if not self._polar:
                    self.sync()
            if not self._finalized:
                self.relayout(precise=True)
        finally:
            self._in_draw = False

    # -- 生命周期 ----------------------------------------------------------

    def update(self, **kwargs: Any) -> GeoAxisResult:
        """原地重建本轨道的全部 Artist（不新增轨道、不触碰注册表与其他轨道）。

        只接受渲染参数；``spec``/``position``/``timescale`` 变化意味着坐标语义
        或承载 Axes 变化，传参即抛 ``CoordinateError``。校验与几何预检全部通过
        后才提交新参数：失败的 ``update()`` 不改动任何状态（原 Artist 与原
        参数保持不变）。
        """
        from ..validation import (
            normalize_ranks,
            require_age_window,
            require_choice,
        )

        for name in self._forbidden_update_params():
            if name in kwargs:
                raise CoordinateError(
                    msg(
                        f"update() cannot modify {name!r} in place: a change of coordinate "
                        f"semantics or of the carrying Axes would leave track state inconsistent "
                        f"with the new contract; remove() and create it again",
                        f"update() 不支持原地修改 {name!r}：坐标语义或承载 Axes 的变化会留下"
                        "与新契约不一致的轨道状态；请 remove() 后重新创建",
                    )
                )
        unknown = set(kwargs) - self._update_allowed_params()
        if unknown:
            raise CoordinateError(
                msg(
                    f"update() accepts rendering parameters only, got the unknown parameters "
                    f"{sorted(unknown)!r}",
                    f"update() 只接受渲染参数，得到未知参数 {sorted(unknown)!r}",
                )
            )
        merged = dict(self.params)
        merged.update(kwargs)
        if "ranks" in merged:
            merged["ranks"] = normalize_ranks(merged["ranks"])
        # ``require_age_window`` 会把 None 规范化成 spec 的端点；丢弃返回值会让
        # ``update(min_age=None)`` 通过预检后把 None 提交进参数，直到重建时才以
        # ``float(None)`` 失败（A-006）。这里保存规范化结果。
        merged["min_age"], merged["max_age"] = require_age_window(
            merged["min_age"],
            merged["max_age"],
            spec_min=self.spec.age_range[0],
            spec_max=self.spec.age_range[1],
        )
        for name in ("border", "tick_style"):
            if name in merged:
                require_choice(
                    name,
                    merged[name],
                    {
                        "border": BORDERS,
                        "tick_style": TICK_STYLES,
                    }[name],
                )
        validate_render_params(merged)
        self._precheck_update(merged)  # 几何预检失败时抛异常，不提交、不重建
        previous = self.params
        self.params = merged
        try:
            self._rebuild()  # 重建时已重跑粗略布局并刷新布局诊断字段
        except Exception:
            # 重建仍可能因外部因素失败（例如调用方提供的 tick_format 抛错）。
            # 回滚到原参数并重建旧状态，保证失败更新不留下半绘制的轨道（A-006）。
            self.params = previous
            self._rebuild()
            raise
        return self

    def _forbidden_update_params(self) -> tuple[str, ...]:
        return FORBIDDEN_UPDATE_PARAMS

    def _update_allowed_params(self) -> set[str]:
        """本路径可原地更新的渲染参数全集（子类可收窄或扩充）。"""
        return set(RENDER_PARAMS)

    def _precheck_update(self, merged: dict[str, Any]) -> None:
        """提交新参数前的几何预检；失败抛公共异常且不改动任何状态。"""
        return None

    def sync(self) -> None:
        """宿主 limits 或物理尺寸变化后：重对齐轨道数据范围并重排轨道厚度。"""
        if not self._polar:
            time_axis = self.spec.time_axis
            if time_axis == "x":
                self.geo_ax.set_xlim(self.host_ax.get_xlim())
                self.geo_ax.set_ylim(0.0, 1.0)
            else:
                self.geo_ax.set_ylim(self.host_ax.get_ylim())
                self.geo_ax.set_xlim(0.0, 1.0)
        if self._sync_extra is not None:
            self._sync_extra()

    def relayout(self, *, precise: bool, renderer=None) -> None:
        """重跑标签布局；``precise=True`` 时使用 renderer 实测包围盒。"""
        raise NotImplementedError

    def finalize(self) -> None:
        """立即执行一次精确标签布局并固化（取消后续自动重排）。

        先基于当前 renderer 实测包围盒跑一次精确布局，再冻结后续 draw_event
        自动重排。
        """
        self.relayout(precise=True)
        self._finalized = True

    def remove(self) -> None:
        """移除本库新增的全部 Artist 并断开回调。

        宿主状态还原：仅当宿主视图**仍然**与创建时快照一致时才自动
        ``restore()``——此时还原是幂等的、对用户不可见的清理。若用户在本轨道
        存活期间改动了 limits/scale（缩放、``invert_axes`` 等），这些设置被
        保留，``remove()`` 不做反向改写；确有需要回到创建时刻时显式调用
        ``restore()``。``preserve_axes_state=False`` 时从不自动还原。
        """
        if self._cid is not None:
            self.host_ax.figure.canvas.mpl_disconnect(self._cid)
            self._cid = None
        release_track(self)
        for artist in list(self.artists):
            try:
                artist.remove()
            except (NotImplementedError, ValueError):  # pragma: no cover
                pass
        self.artists = []
        if getattr(self, "_owns_axes", True):
            # 线性轨道的 inset Axes 由本库创建，一并移除；环形路径的 geo_ax 是
            # 用户传入的极坐标 Axes，绝不触碰（规范 4.8）。
            try:
                self.geo_ax.remove()
            except (NotImplementedError, ValueError):  # pragma: no cover
                pass
        # 副作用契约：仅在没有用户改动需要保护时才自动还原宿主状态。
        if self._preserved and self._state.matches(self.host_ax):
            self.restore()

    def restore(self) -> None:
        """按创建时的快照还原宿主 Axes 状态。"""
        self._state.restore_to(self.host_ax)


# --------------------------------------------------------------------------
# key 注册表（状态归宿主 Axes 所有；A-009）
# --------------------------------------------------------------------------

_REGISTRY_ATTR = "_geophylo_registry"
_ANONYMOUS_ATTR = "_geophylo_anonymous"


def _axes_table(ax: Axes) -> dict[str, GeoAxisResult]:
    table = ax.__dict__.get(_REGISTRY_ATTR)
    if table is None:
        table = {}
        ax.__dict__[_REGISTRY_ATTR] = table
    return table


def _anonymous_list(ax: Axes) -> list[GeoAxisResult]:
    anon = ax.__dict__.get(_ANONYMOUS_ATTR)
    if anon is None:
        anon = []
        ax.__dict__[_ANONYMOUS_ATTR] = anon
    return anon


def lookup_track(ax: Axes, key: str) -> GeoAxisResult | None:
    return _axes_table(ax).get(key)


def register_track(result: GeoAxisResult) -> None:
    if result.key is not None:
        _axes_table(result.host_ax)[result.key] = result
    else:
        _anonymous_list(result.host_ax).append(result)


def release_track(result: GeoAxisResult) -> None:
    if result.key is not None:
        table = result.host_ax.__dict__.get(_REGISTRY_ATTR)
        if table is not None and table.get(result.key) is result:
            del table[result.key]
    else:
        anon = result.host_ax.__dict__.get(_ANONYMOUS_ATTR)
        if anon is not None:
            try:
                anon.remove(result)
            except ValueError:  # pragma: no cover
                pass


def remove_all(ax: Axes) -> int:
    """清除宿主 Axes 上的全部轨道（含匿名轨道），返回移除数量。"""
    table = ax.__dict__.get(_REGISTRY_ATTR, {})
    results = list(table.values())
    results.extend(ax.__dict__.get(_ANONYMOUS_ATTR, []))
    for result in results:
        result.remove()
    table.clear()
    anon = ax.__dict__.get(_ANONYMOUS_ATTR)
    if anon is not None:
        anon.clear()
    return len(results)
