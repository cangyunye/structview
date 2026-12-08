"""YAML 协议描述（spec）的加载、校验与按文件名匹配。

spec 顶层键：
  name / match / encoding / format / delimiter / quote / escape /
  record_len / allow_short / fields / key_field + layouts（预留）
字段键：name / type / len / fmt / scale / map / encoding（预留） / sample

匹配支持磁盘索引缓存（.structview/spec_index.json）：缓存 match 模式列表，
新鲜时免去"为拿 match 而全量解析 spec"的成本，仅命中者全量加载；
spec 文件集合/mtime/size 任一变化自动重建。
"""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass, field as _field
from pathlib import Path

import yaml

from .fields import KNOWN_TYPES, normalize_type

VALID_FORMATS = ("fixed", "delimited", "json")


class SpecError(Exception):
    """spec 或项目配置非法。"""


@dataclass
class FieldDef:
    name: str
    type: str = "str"
    length: int | None = None
    fmt: str | None = None
    scale: int | None = None
    map: dict | None = None
    encoding: str | None = None
    sample: list | None = None


@dataclass
class Spec:
    path: Path | None = None
    name: str = ""
    fmt: str = "delimited"
    encoding: str = "auto"
    delimiter: str | None = None
    quote: str | None = '"'
    escape: str | None = None
    record_len: int | None = None
    allow_short: bool = False               # fixed：允许记录在字段边界提前结束（尾部字段整段缺失）
    match: list[str] = _field(default_factory=list)
    fields: list[FieldDef] = _field(default_factory=list)
    key_field: str | None = None
    layouts: dict | None = None
    header_fields: list[FieldDef] | None = None   # 头记录字段（同名 .head sidecar spec）
    tail_fields: list[FieldDef] | None = None     # 尾记录字段（同名 .tail sidecar spec）
    header_name: str | None = None                # sidecar 的 name，展示在段标题
    tail_name: str | None = None
    warnings: list[str] = _field(default_factory=list)

    @property
    def total_len(self) -> int:
        return self.record_len or sum(f.length or 0 for f in self.fields)


def _parse_field_list(raw_fields, fmt: str, p: Path, warnings: list[str],
                      what: str = "fields") -> list[FieldDef]:
    """解析一段字段定义列表（体 fields / 头尾 sidecar 共用）。"""
    if not isinstance(raw_fields, list):
        raise SpecError(f"{p}: {what} 必须是列表")
    fields: list[FieldDef] = []
    for i, f in enumerate(raw_fields, 1):
        if not isinstance(f, dict) or not f.get("name"):
            raise SpecError(f"{p}: {what} 第 {i} 项缺少 name")
        name = str(f["name"])
        t_raw = f.get("type")
        t = normalize_type(t_raw)
        if t_raw is not None and str(t_raw).strip().lower() not in KNOWN_TYPES:
            warnings.append(f"字段 {name}: 未知类型 {t_raw!r}，按 str 兜底")

        length = None
        if fmt == "fixed":
            length = f.get("len", f.get("length"))
            if not isinstance(length, int) or length <= 0:
                raise SpecError(f"{p}: 定长字段 {name} 缺少正整数 len（按字节）")

        scale = None
        if f.get("scale") is not None:
            try:
                scale = int(f["scale"])
            except (TypeError, ValueError) as e:
                raise SpecError(f"{p}: 字段 {name} 的 scale 必须是整数") from e

        enum_map = None
        if t == "enum" and f.get("map"):
            if not isinstance(f["map"], dict):
                raise SpecError(f"{p}: 字段 {name} 的 map 必须是键值映射")
            enum_map = {str(k): v for k, v in f["map"].items()}

        sample = f.get("sample")
        if sample is not None and not isinstance(sample, list):
            raise SpecError(f"{p}: 字段 {name} 的 sample 必须是列表")

        fields.append(FieldDef(
            name=name, type=t, length=length,
            fmt=str(f["fmt"]) if f.get("fmt") else None,
            scale=scale, map=enum_map,
            encoding=f.get("encoding"), sample=sample,
        ))
    return fields


def _load_sidecar(p: Path, kind: str, fmt: str, warnings: list[str]):
    """探测同名 .head/.tail sidecar spec，返回 (fields, name) 或 (None, None)。

    sidecar 只声明字段（结构/编码/分隔符继承主 spec），解析失败仅告警不阻塞。
    """
    sp = p.with_suffix(f".{kind}{p.suffix}")
    if not sp.is_file():
        return None, None
    try:
        doc = yaml.safe_load(sp.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        warnings.append(f"{sp.name}: YAML 解析失败，忽略该段: {e}")
        return None, None
    if isinstance(doc, list):
        raw_fields, name = doc, None
    elif isinstance(doc, dict):
        raw_fields, name = doc.get("fields"), doc.get("name")
    else:
        warnings.append(f"{sp.name}: 内容需为字段列表或 fields 键值映射，忽略该段")
        return None, None
    try:
        fields = _parse_field_list(raw_fields or [], fmt, sp, warnings, f"{kind} fields")
    except SpecError as e:
        warnings.append(f"{e}（忽略该段）")
        return None, None
    if not fields:
        warnings.append(f"{sp.name}: 未声明字段，忽略该段")
        return None, None
    return fields, (str(name) if name else None)


def load_spec(path) -> Spec:
    p = Path(path)
    if not p.is_file():
        raise SpecError(f"spec 文件不存在: {p}")
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise SpecError(f"{p}: YAML 解析失败: {e}") from e
    if not isinstance(doc, dict):
        raise SpecError(f"{p}: 顶层必须是键值映射")

    spec = Spec(path=p)
    spec.name = str(doc.get("name") or p.stem)

    fmt = doc.get("format")
    if fmt not in VALID_FORMATS:
        raise SpecError(f"{p}: format 必须是 {'/'.join(VALID_FORMATS)} 之一，当前为 {fmt!r}")
    spec.fmt = fmt

    spec.encoding = str(doc.get("encoding") or "auto")

    match = doc.get("match") or []
    if isinstance(match, str):
        match = [match]
    spec.match = [str(m) for m in match]

    spec.record_len = doc.get("record_len")
    if spec.record_len is not None and (not isinstance(spec.record_len, int) or spec.record_len <= 0):
        raise SpecError(f"{p}: record_len 必须是正整数（字节）")

    raw_allow_short = doc.get("allow_short", False)
    if not isinstance(raw_allow_short, bool):
        raise SpecError(f"{p}: allow_short 必须是 true/false")
    spec.allow_short = raw_allow_short

    if doc.get("delimiter") is not None:
        spec.delimiter = str(doc["delimiter"])

    if "quote" in doc:
        q = doc["quote"]
        spec.quote = None if q in (None, "", False) else str(q)
    if "escape" in doc:
        e = doc["escape"]
        spec.escape = None if e in (None, "", False) else str(e)

    raw_fields = doc.get("fields") or []
    if fmt != "json" and not raw_fields:
        raise SpecError(f"{p}: fields 不能为空")
    spec.fields = _parse_field_list(raw_fields, fmt, p, spec.warnings) if raw_fields else []

    # 同名 .head/.tail sidecar spec：存在才加载（头/体/尾结构）
    spec.header_fields, spec.header_name = _load_sidecar(p, "head", fmt, spec.warnings)
    spec.tail_fields, spec.tail_name = _load_sidecar(p, "tail", fmt, spec.warnings)

    if fmt == "delimited" and not spec.delimiter:
        raise SpecError(f"{p}: delimited 格式必须声明 delimiter")
    if fmt == "delimited" and spec.delimiter and spec.quote and len(spec.delimiter) != 1:
        spec.warnings.append(f"多字符分隔符 {spec.delimiter!r} 不走引号规则，将按普通 split 处理")
    if fmt == "fixed":
        total = sum(f.length or 0 for f in spec.fields)
        if spec.record_len and spec.record_len != total:
            spec.warnings.append(f"record_len({spec.record_len}) ≠ 字段 len 合计({total})，解析以字段切分为准")
    if spec.allow_short and fmt != "fixed":
        spec.warnings.append("allow_short 仅对 fixed 生效，当前格式将忽略该开关")

    if doc.get("key_field") or doc.get("layouts"):
        spec.key_field = doc.get("key_field")
        spec.layouts = doc.get("layouts")
        spec.warnings.append("key_field/layouts（多记录类型分叉）为预留功能，本期按主布局解析")
    return spec


def load_config(base: Path | None = None) -> dict:
    """读取项目配置 .structview/config.yaml（可选）。"""
    p = (base or Path.cwd()) / ".structview/config.yaml"
    if not p.is_file():
        return {}
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise SpecError(f"{p}: 项目配置解析失败: {e}") from e
    return doc if isinstance(doc, dict) else {}


def spec_search_dirs(cfg: dict, base: Path | None = None) -> list[Path]:
    raw = cfg.get("specs_dir") or ["specs", ".structview/specs"]
    if isinstance(raw, str):
        raw = [raw]
    b = base or Path.cwd()
    return [b / x for x in raw]


def match_config_overrides(cfg: dict, filename: str, base: Path | None = None):
    """项目配置 overrides：glob → spec。这是显式的人工决定，优先于 spec 自带 match。"""
    name = Path(filename).name
    b = base or Path.cwd()
    for ov in cfg.get("overrides") or []:
        if not isinstance(ov, dict):
            continue
        glob, spec_path = ov.get("glob"), ov.get("spec")
        if glob and spec_path and fnmatch.fnmatch(name, str(glob)):
            return load_spec(b / str(spec_path)), f"项目配置 overrides[{glob!r}] → {spec_path}"
    return None, None


def _spec_files(search_dirs) -> list[Path]:
    """按匹配优先级列出候选 spec 文件：目录顺序 → 目录内文件名字母序。"""
    files: list[Path] = []
    for d in search_dirs:
        if not d.is_dir():
            continue
        for sp in sorted(list(d.glob("*.yaml")) + list(d.glob("*.yml"))):
            if sp.stem.endswith((".head", ".tail")):
                continue  # 头/尾 sidecar spec 随主 spec 加载，不参与独立匹配
            files.append(sp)
    return files


# ---------- spec 索引缓存 ----------

_INDEX_VERSION = 1


def spec_index_path(base: Path | None = None) -> Path:
    """索引缓存路径：与项目配置同目录的 .structview/spec_index.json。"""
    return (base or Path.cwd()) / ".structview/spec_index.json"


def _index_snapshot(search_dirs) -> list[dict]:
    """候选 spec 文件的当前状态快照，用于判断索引是否新鲜。"""
    snap: list[dict] = []
    for sp in _spec_files(search_dirs):
        try:
            st = sp.stat()
        except OSError:
            continue  # 扫描与 stat 之间被删除
        snap.append({"path": str(sp), "mtime_ns": st.st_mtime_ns, "size": st.st_size})
    return snap


def _index_build(snap: list[dict]) -> dict:
    """全量解析快照中的 spec，提取 match 模式（无效 spec 记录错误文本）。"""
    entries: list[dict] = []
    for it in snap:
        try:
            entries.append({**it, "match": load_spec(it["path"]).match})
        except SpecError as e:
            entries.append({**it, "error": str(e)})
    # buckets：预留给按文件名前缀分桶的路由表，当前规模下线性匹配已足够
    return {"version": _INDEX_VERSION, "buckets": None, "entries": entries}


def _index_load(index_path: Path) -> dict | None:
    """读取索引；缺失、损坏或版本不符一律视为无索引。"""
    try:
        doc = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("version") != _INDEX_VERSION:
        return None
    entries = doc.get("entries")
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        return None
    return doc


def _index_fresh(doc: dict, snap: list[dict]) -> bool:
    """索引条目与当前文件快照逐条一致（集合、顺序、mtime、size）才算新鲜。"""
    entries = doc["entries"]
    if len(entries) != len(snap):
        return False
    return all(
        (e.get("path"), e.get("mtime_ns"), e.get("size")) == (s["path"], s["mtime_ns"], s["size"])
        for e, s in zip(entries, snap)
    )


def _index_write(index_path: Path, doc: dict) -> None:
    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_name(index_path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    tmp.replace(index_path)  # 原子替换，避免并发运行读到半截文件


def refresh_spec_index(search_dirs, index_path: Path, force: bool = False) -> tuple[dict, bool]:
    """取得可用的 spec 索引：新鲜则复用，否则重建并写回。

    返回 (索引文档, 是否复用了磁盘上的索引)。写回失败（只读目录等）不报错，
    本次仍使用内存中的索引，只是下次运行需要重新构建。
    """
    snap = _index_snapshot(search_dirs)
    if not force:
        doc = _index_load(index_path)
        if doc is not None and _index_fresh(doc, snap):
            return doc, True
    doc = _index_build(snap)
    try:
        _index_write(index_path, doc)
    except OSError:
        pass
    return doc, False


def _match_probe(pattern: str) -> str:
    """把 glob 模式实例化成一个代表性文件名（* → 0000，? → 0）。"""
    return re.sub(r"\?", "0", re.sub(r"\*+", "0000", pattern))


def find_match_conflicts(entries: list[dict]) -> list[tuple[str, str, str, str]]:
    """启发式找出可能命中同一文件名的 match 模式对。

    返回 [(spec 路径 A, 模式 A, spec 路径 B, 模式 B)]。做法是把一方模式实例化成
    代表性文件名再用另一方模式去匹配，能发现相同/包含关系的模式；两个模式仅在
    特定文件名上相交（如 "T1.*" 与 "*.csv"）的情况检测不到。
    """
    pats = [(e["path"], p) for e in entries for p in (e.get("match") or [])]
    conflicts: list[tuple[str, str, str, str]] = []
    for i, (path_a, pat_a) in enumerate(pats):
        for path_b, pat_b in pats[i + 1:]:
            if path_a == path_b:
                continue
            if (fnmatch.fnmatch(_match_probe(pat_a), pat_b)
                    or fnmatch.fnmatch(_match_probe(pat_b), pat_a)):
                conflicts.append((path_a, pat_a, path_b, pat_b))
    return conflicts


def _find_spec_scan(name: str, search_dirs) -> tuple[Spec | None, list[str]]:
    """逐个完整解析 spec 再匹配（无索引）。"""
    notes: list[str] = []
    for sp in _spec_files(search_dirs):
        try:
            spec = load_spec(sp)
        except SpecError as e:
            notes.append(str(e))
            continue
        for pat in spec.match:
            if fnmatch.fnmatch(name, pat):
                notes.append(f"文件名命中 {sp} 的 match 模式 {pat!r}")
                return spec, notes
    return None, notes


def _find_spec_indexed(name: str, search_dirs, index_path: Path) -> tuple[Spec | None, list[str]]:
    """用索引里缓存的 match 模式匹配，只全量解析命中的那个 spec。"""
    notes: list[str] = []
    doc, _reused = refresh_spec_index(search_dirs, index_path)
    for e in doc["entries"]:
        if "error" in e:
            notes.append(e["error"])
            continue
        for pat in e.get("match") or []:
            if fnmatch.fnmatch(name, pat):
                try:
                    spec = load_spec(e["path"])
                except SpecError as err:
                    notes.append(str(err))  # 快照之后文件被改坏：按无效 spec 跳过
                    break
                notes.append(f"文件名命中 {e['path']} 的 match 模式 {pat!r}")
                return spec, notes
    return None, notes


def find_spec(filename: str, search_dirs,
              index_path: Path | None = None) -> tuple[Spec | None, list[str]]:
    """扫描 spec 目录，按各 spec 的 match 模式匹配文件名（首个命中即返回）。

    index_path 给定时使用磁盘索引缓存：缺失/过期自动重建，新鲜时不再解析全部
    spec；为 None 时逐个解析，不读写任何缓存文件。两条路径的匹配顺序与结果一致。
    """
    name = Path(filename).name
    if index_path is None:
        return _find_spec_scan(name, search_dirs)
    return _find_spec_indexed(name, search_dirs, index_path)
