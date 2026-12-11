"""运行时出处披露的回归测试。

推导快照必须在运行时就让人看到"这是回退推导的快照、不是上游归档"：光靠仓库里的
`PROVENANCE.md`、或者一个没有代码消费的 `derived_from` 字段，都做不到这一点。
本文件把这几件事钉住：

1. 基线快照的出处可读，且 ``derived_from`` 为空；
2. 推导快照既在 ``provenance`` 里给出机器可读出处，又在构造时发一次 UserWarning；
3. 出处文档缺失时 ``snapshot_provenance`` 抛 ``DataValidationError``——披露由此
   变成有代码依赖的运行时读取项，而不是只躺在仓库里；wheel 侧的打包正确性由
   ``tests/test_packaging.py`` 的构建产物断言负责（实测：本文档随
   ``MANIFEST.in`` + ``include-package-data`` 进 wheel，单删 package-data 的
   ``*.md`` 不会让它消失，故不在此处假装那条是承重测试）。
4. 离线 `from_json()` 的载荷不回报索引里的哈希（避免虚假出处声明）。
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest

from geophylo import Timescale
from geophylo.data import builtin, snapshot_provenance
from geophylo.exceptions import DataValidationError

DERIVED_VERSION = "2024/12"


def test_baseline_provenance_is_readable_and_not_derived() -> None:
    ts = Timescale()
    prov = ts.provenance
    assert prov is not None, "基线快照应能读到出处披露"
    assert prov["derived_from"] is None, "基线快照不应被标为推导产物"
    assert prov["version"] == ts.version
    assert prov["payload_sha256"] == snapshot_provenance()["payload_sha256"]
    assert len(prov["provenance_document"]) > 500, "出处文档正文应随包可读"
    assert "supersedes" not in prov, "单一修订的快照不应携带历史修订字段"


def test_derived_snapshot_exposes_provenance_and_warns_once() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        ts = Timescale(version=DERIVED_VERSION)
    derived = [
        w
        for w in caught
        if issubclass(w.category, UserWarning) and "derived snapshot" in str(w.message)
    ]
    assert len(derived) == 1, (
        f"构造推导快照应恰好发一次警告，实际 {[str(w.message)[:60] for w in caught]}"
    )
    assert derived[0].filename == __file__, "警告应指向调用方（stacklevel 被改坏时会失败）"
    prov = ts.provenance
    assert prov is not None and prov["derived_from"] is not None
    assert prov["derived_from"]["chart_version"], "derived_from 必须说明从哪个版本推导"
    assert prov["derived_from"]["method"], "derived_from 必须说明推导方法"
    assert "not" in prov["provenance_document"].lower(), "文档应显式否认上游归档身份"


def test_missing_provenance_document_is_a_hard_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """PROVENANCE.md 不在安装产物里时必须报错，而不是静默少一份披露。"""
    real_files = builtin.resources.files

    class _Stripped:
        def __truediv__(self, name: str):
            target = real_files(builtin.SNAPSHOT_PACKAGE) / name
            if name == builtin.PROVENANCE_FILENAME:

                class _Missing:
                    def is_file(self) -> bool:
                        return False

                return _Missing()
            return target

    monkeypatch.setattr(builtin.resources, "files", lambda pkg: _Stripped())
    with pytest.raises(DataValidationError, match=r"PROVENANCE\.md"):
        snapshot_provenance()
    # 真实路径仍可读，证明上面的报错来自缺失分支而非测试环境损坏。
    assert Path(real_files(builtin.SNAPSHOT_PACKAGE) / builtin.PROVENANCE_FILENAME).is_file()


def test_offline_payload_does_not_inherit_published_hashes(tmp_path: Path) -> None:
    """离线载荷的 chart_version 可能与已发布版本同名；此时不得回报索引哈希。"""
    source = Path(builtin.__file__).resolve().parent / "snapshots" / "ics_chart-2026-06.json"
    payload = json.loads(source.read_text(encoding="utf-8"))
    offline = tmp_path / "offline.json"
    offline.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    ts = Timescale.from_json(offline)
    assert ts.version == "2026/06"
    assert ts.provenance is None, "非经 versions.json 加载的实例不得声称已发布出处"
    assert Timescale(backend=None).provenance is not None, "对照组：经索引加载者有出处"


def test_version_label_mismatch_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """A-011：文件内 chart_version 与索引请求不一致时必须报错。

    只校验载荷哈希时，误改版本标签仍能通过；门面会按错误标签报告出处。
    """
    real_read = builtin._read_snapshot_file

    def tampered(filename: str) -> dict:
        snapshot = real_read(filename)
        if filename.endswith("2026-06.json"):
            snapshot["chart_version"] = "2030/01"
        return snapshot

    monkeypatch.setattr(builtin, "_read_snapshot_file", tampered)
    with pytest.raises(DataValidationError, match="chart_version"):
        builtin.load_snapshot("2026/06")


def test_missing_provenance_fails_the_facade(monkeypatch: pytest.MonkeyPatch) -> None:
    """A-011：已发布快照缺失出处文档时，构造 Timescale 必须报错而不是静默。"""
    real_files = builtin.resources.files

    class _Stripped:
        def __truediv__(self, name: str):
            target = real_files(builtin.SNAPSHOT_PACKAGE) / name
            if name == builtin.PROVENANCE_FILENAME:

                class _Missing:
                    def is_file(self) -> bool:
                        return False

                return _Missing()
            return target

    monkeypatch.setattr(builtin.resources, "files", lambda pkg: _Stripped())
    with pytest.raises(DataValidationError, match=r"PROVENANCE\.md"):
        Timescale()


def test_present_boundary_must_be_at_zero() -> None:
    """A-012：present 必须两轴一致且年龄为 0。"""
    non_zero = {
        "age_ma": 5.0,
        "qualifier": "present",
        "uncertainty_ma": None,
        "definition": "present",
        "source_iri": None,
    }
    with pytest.raises(DataValidationError, match="present"):
        builtin._boundary_from_payload(non_zero, "demo.older_boundary")
    inconsistent = {
        "age_ma": 0.0,
        "qualifier": "defined",
        "uncertainty_ma": None,
        "definition": "present",
        "source_iri": None,
    }
    with pytest.raises(DataValidationError, match="present"):
        builtin._boundary_from_payload(inconsistent, "demo.older_boundary")


def test_zero_age_query_requires_actual_coverage() -> None:
    """A-012：只覆盖 10–5 Ma 的数据集不得把 0 Ma 查询归入过去区间。"""
    from geophylo.exceptions import IntervalNotFoundError

    interval = {
        "id": "ics:period:demo",
        "source_iri": "http://example.org/demo",
        "name": "Demo",
        "label": "Demo",
        "aliases": [],
        "rank": "Period",
        "rank_class": "geochronologic",
        "parent_id": None,
        "source_parent_id": None,
        "status": "ratified",
        "color": "#123456",
        "older_boundary": {
            "age_ma": 10.0,
            "qualifier": "defined",
            "uncertainty_ma": None,
            "definition": "gssp",
            "source_iri": None,
        },
        "younger_boundary": {
            "age_ma": 5.0,
            "qualifier": "unknown",
            "uncertainty_ma": None,
            "definition": "numeric_estimate",
            "source_iri": None,
        },
    }
    payload = [interval]
    snapshot = {
        "schema_version": 1,
        "chart_version": "demo",
        "snapshot_revision": 1,
        "generator": {"name": "test", "version": "0"},
        "source": {"kind": "offline"},
        "license": {"spdx": "CC-BY-4.0"},
        "hash": {
            "payload_sha256": __import__("hashlib")
            .sha256(builtin.canonical_payload_bytes(payload))
            .hexdigest()
        },
        "intervals": payload,
    }
    backend = builtin.SnapshotBackend(snapshot)
    with pytest.raises(IntervalNotFoundError):
        backend.find_by_age(0.0)
