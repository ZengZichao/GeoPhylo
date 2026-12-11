"""``Timescale``：统一查询门面（规范 4.1）。

用法::

    ts = Timescale()                       # 基线快照（versions.json 标注）
    ts = Timescale(version="2024/12")      # 显式指定已发布的快照版本
    ts = Timescale.from_json("my_ics.json")  # 经 schema 校验的离线时间表
    ts = Timescale(backend="pyrolite")     # 实验性只读兼容后端

不提供 ``named_age()``、``text2age()``、``intervals()`` 这类别名：它们与
``find_by_age()``、``find_by_name()``、``iter_intervals()`` 语义重叠，同时
保留会产生两套并行入口和两套测试口径。
"""

from __future__ import annotations

import json
import warnings
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from ._i18n import msg
from .data.builtin import SnapshotBackend, load_snapshot, snapshot_provenance
from .data.models import BackendMetadata, Interval
from .validation import CORE_RANKS

if TYPE_CHECKING:  # pragma: no cover
    from .data.backend import TimescaleBackend

__all__ = ["Timescale"]


class Timescale:
    """ICS 地质年代数据的查询入口。"""

    def __init__(
        self,
        backend: TimescaleBackend | str | None = None,
        *,
        version: str | None = None,
    ) -> None:
        from_index = False
        if isinstance(backend, str):
            if backend != "pyrolite":
                raise ValueError(
                    msg(
                        f"unknown backend string {backend!r}; valid values are 'pyrolite', or "
                        f"pass a TimescaleBackend instance",
                        f"未知的 backend 字符串 {backend!r}；可用值为 'pyrolite'，"
                        "或传入 TimescaleBackend 实例",
                    )
                )
            from .data.pyrolite_backend import PyroliteBackend

            backend = PyroliteBackend()
            if version is not None:
                raise ValueError(
                    msg(
                        "the pyrolite backend does not support version selection; only the bundled "
                        "snapshots do",
                        "pyrolite 后端不支持 version 选择；内置快照才支持版本化",
                    )
                )
        elif backend is None:
            backend = SnapshotBackend(load_snapshot(version))
            from_index = True
        else:
            # 自定义实例同样拒绝 version 参数，与 pyrolite 分支口径一致
            if version is not None:
                raise ValueError(
                    msg(
                        "passing a TimescaleBackend instance does not support version selection; "
                        "the version data comes from the instance itself",
                        "传入 TimescaleBackend 实例时不支持 version 选择；"
                        "version 的数据来自实例本身",
                    )
                )
        self._backend = backend
        # 只有经 versions.json 解析出来的载荷才拥有"已发布快照"的出处：离线
        # from_json() 的字节可能与同名版本不同，若仍回报索引里的 payload_sha256
        # 就成了一条虚假出处声明（比缺失披露更糟）。
        self._published = from_index
        self._provenance = self._read_provenance()
        derived = (self._provenance or {}).get("derived_from")
        if derived:
            warnings.warn(
                msg(
                    f"snapshot {self.version!r} is a derived snapshot: rebuilt from "
                    f"{derived.get('chart_version')!r} "
                    f"by {derived.get('method')!r} ({derived.get('note') or 'see PROVENANCE.md'}); "
                    f"it is not an upstream archive and shares its source commit and hash with "
                    f"the baseline snapshot. Full disclosure: "
                    f"Timescale.provenance['provenance_document'].",
                    f"快照版本 {self.version!r} 是推导快照：由 "
                    f"{derived.get('chart_version')!r} 按 {derived.get('method')!r} 生成"
                    f"（{derived.get('note') or '见 PROVENANCE.md'}）；它不是上游归档，"
                    "与基线快照共享来源提交与哈希。完整披露见 "
                    "``Timescale.provenance['provenance_document']``。",
                ),
                UserWarning,
                stacklevel=2,
            )

    def _read_provenance(self) -> dict | None:
        """内置快照的出处披露；离线/自定义/pyrolite 数据无已发布出处时为 ``None``。

        经 ``versions.json`` 加载的已发布快照必须能读到出处：``PROVENANCE.md``
        缺失是安装产物损坏，错误必须传播，不能与「合法离线无出处」混为一谈
        而静默运行（A-011）。
        """
        if not self._published or not isinstance(self._backend, SnapshotBackend):
            return None
        return snapshot_provenance(self.version)

    @classmethod
    def from_json(cls, path: str | Path) -> Timescale:
        """从离线 JSON 构造；经与内置快照相同的 schema 校验。"""
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(SnapshotBackend(payload))

    # -- 能力 -------------------------------------------------------------

    @property
    def ranks(self) -> tuple[str, ...]:
        """可用的核心层级：``('Eon', 'Era', 'Period', 'Epoch', 'Age')``。"""
        return CORE_RANKS

    @property
    def metadata(self) -> BackendMetadata:
        return self._backend.metadata

    @property
    def provenance(self) -> dict | None:
        """该实例数据的出处披露。

        返回 ``file``、``payload_sha256``、``derived_from`` 与
        ``provenance_document``（随包发布的 ``PROVENANCE.md`` 全文）；非内置快照
        后端或离线载荷返回 ``None``。装了包的人因此无需回仓库即可读到"这份快照
        是回退推导的"这一事实。
        """
        return dict(self._provenance) if self._provenance else None

    @property
    def version(self) -> str:
        """数据版本（内置快照为 chart_version）。"""
        return str(self._backend.metadata.data_version)

    def __eq__(self, other: object) -> bool:
        """语义相等：同类型后端、同版本、且内置快照的载荷哈希一致。

        ``add_geo_axis()``/``add_geo_ring()`` 的重复创建用它与旧实例比较
        ``Timescale``（A-005）：相同即幂等，不同则显式报错要求 remove 后重建。
        自定义后端按对象身份比较——无法证明两个实例内容相同时不静默视为相同。
        """
        if not isinstance(other, Timescale):
            return NotImplemented
        if type(self._backend) is not type(other._backend):
            return False
        if self.version != other.version:
            return False
        if isinstance(self._backend, SnapshotBackend) and isinstance(
            other._backend, SnapshotBackend
        ):
            # 载荷哈希在快照加载时总会计算（不依赖索引里的出处披露），
            # 因此两个内容相同的离线实例也按幂等处理。
            return self._backend.payload_sha256 == other._backend.payload_sha256
        return self._backend is other._backend

    def __hash__(self) -> int:
        return hash((type(self._backend).__name__, self.version))

    # -- 查询 -------------------------------------------------------------

    def get_interval(self, interval_id: str) -> Interval:
        """按稳定 ID 查询（唯一接受 ID 的入口）。"""
        return self._backend.get_interval(interval_id)

    def find_by_name(
        self,
        name: str,
        *,
        rank: str | None = None,
        parent: str | None = None,
        case_sensitive: bool = False,
    ) -> Interval:
        """按名称/别名查询（大小写折叠后的子串匹配）。"""
        return self._backend.find_by_name(
            name, rank=rank, parent=parent, case_sensitive=case_sensitive
        )

    def find_by_age(self, age_ma: float, *, rank: str | None = None) -> Interval:
        """按年龄查询；边界归属与吸附容差语义见规范 4.2。"""
        return self._backend.find_by_age(age_ma, rank=rank)

    def iter_intervals(
        self,
        *,
        ranks: str | Sequence[str] | None = None,
        min_age: float | None = None,
        max_age: float | None = None,
    ) -> Iterator[Interval]:
        """返回与窗口**相交**的全部区间，确定性排序（older desc → rank 序 → id 序）。"""
        return self._backend.iter_intervals(ranks=ranks, min_age=min_age, max_age=max_age)

    def __repr__(self) -> str:  # pragma: no cover - 调试便利
        return f"Timescale(version={self.version!r})"
