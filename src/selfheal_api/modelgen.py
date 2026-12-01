"""``selfheal models init`` — infer Pydantic / Zod models from JSON payload samples.

CLI-only over user-supplied payload files (ADR-001: the control plane never
persists payload values). Inference unions field kinds across all supplied
samples, mirroring ``sentinel.detector._classify_list_kinds`` semantics.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d+|\d+\.|\.\d+)(?:[eE][+-]?\d+)?$")
_ISO_DT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)


@dataclass
class FieldSchema:
    """Inferred shape of one object field."""

    name: str
    py_types: set[str] = field(default_factory=set)
    children: dict[str, FieldSchema] = field(default_factory=dict)
    item: FieldSchema | None = None
    nullable: bool = False
    saw_missing: bool = False
    saw_null: bool = False
    is_object: bool = False
    is_array: bool = False

    @property
    def optional(self) -> bool:
        return self.nullable or self.saw_missing


def _scalar_py_type(value: Any) -> str:
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        stripped = value.strip()
        if _ISO_DT_RE.match(stripped):
            return "datetime"
        if _INT_RE.match(stripped):
            return "str"  # keep wire type; pydantic coerces
        if _FLOAT_RE.match(stripped):
            return "str"
        return "str"
    return "Any"


def _zod_scalar(value: Any) -> str:
    if value is None:
        return "z.null()"
    if isinstance(value, bool):
        return "z.boolean()"
    if isinstance(value, int):
        return "z.number().int()"
    if isinstance(value, float):
        return "z.number()"
    if isinstance(value, str):
        return "z.string()"
    return "z.any()"


def _merge_field(dst: FieldSchema, src: FieldSchema) -> None:
    dst.py_types |= src.py_types
    dst.nullable = dst.nullable or src.nullable
    dst.saw_missing = dst.saw_missing or src.saw_missing
    dst.saw_null = dst.saw_null or src.saw_null
    dst.is_object = dst.is_object or src.is_object
    dst.is_array = dst.is_array or src.is_array
    if src.item is not None:
        if dst.item is None:
            dst.item = src.item
        else:
            _merge_field(dst.item, src.item)
    for name, child in src.children.items():
        if name in dst.children:
            _merge_field(dst.children[name], child)
        else:
            dst.children[name] = child
            dst.children[name].saw_missing = True


def infer_object_schema(samples: list[dict[str, Any]]) -> dict[str, FieldSchema]:
    """Infer a field schema map from a list of JSON object samples."""
    root: dict[str, FieldSchema] = {}
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        for key, value in sample.items():
            name = str(key)
            fs = root.get(name)
            if fs is None:
                fs = FieldSchema(name=name)
                root[name] = fs
            if isinstance(value, dict):
                fs.is_object = True
                sub = infer_object_schema([value])
                if not fs.children:
                    fs.children = sub
                else:
                    for cname, existing in fs.children.items():
                        if cname in sub:
                            _merge_field(existing, sub[cname])
                        else:
                            existing.saw_missing = True
                    for cname, cfs in sub.items():
                        if cname not in fs.children:
                            cfs.saw_missing = True
                            fs.children[cname] = cfs
            elif isinstance(value, list):
                fs.is_array = True
                item = FieldSchema(name="[]")
                elements = value[:512]
                dict_elems = [e for e in elements if isinstance(e, dict)]
                scalar_types = {
                    _scalar_py_type(e)
                    for e in elements
                    if not isinstance(e, (dict, list)) and e is not None
                }
                if any(isinstance(e, list) for e in elements):
                    item.is_array = True
                if scalar_types:
                    item.py_types |= scalar_types
                if dict_elems:
                    item.is_object = True
                    item.children = infer_object_schema(dict_elems)
                if fs.item is None:
                    fs.item = item
                else:
                    _merge_field(fs.item, item)
            elif value is None:
                fs.saw_null = True
                fs.nullable = True
            else:
                fs.py_types.add(_scalar_py_type(value))
    # fields absent from some samples are optional
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        for name, fs in root.items():
            if name not in sample:
                fs.saw_missing = True
    return root


def load_payload_samples(path: Path) -> list[dict[str, Any]]:
    """Load JSON object samples from a file or directory of *.json files."""
    files: list[Path]
    if path.is_dir():
        files = sorted(p for p in path.rglob("*.json") if p.is_file())
    elif path.is_file():
        files = [path]
    else:
        raise FileNotFoundError(f"payload path not found: {path}")
    samples: list[dict[str, Any]] = []
    for f in files:
        data: Any = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            samples.append(data)
        elif isinstance(data, list):
            samples.extend(x for x in data if isinstance(x, dict))
        else:
            raise ValueError(f"{f}: expected a JSON object or array of objects")
    if not samples:
        raise ValueError(f"no JSON object samples found under {path}")
    return samples


def _py_annotation(fs: FieldSchema, class_names: dict[int, str]) -> str:
    """Render a Python type annotation for a field schema."""
    inner = _py_base(fs, class_names)
    if fs.optional:
        return f"{inner} | None" if inner != "None" else "None"
    return inner


def _py_base(fs: FieldSchema, class_names: dict[int, str]) -> str:
    types: set[str] = set(fs.py_types)
    if fs.is_object and fs.children:
        types.add(class_names.get(id(fs), "NestedModel"))
    if fs.is_array:
        if fs.item is not None and (fs.item.is_object or fs.item.children):
            item_name = class_names.get(id(fs.item), "ItemModel")
            types.add(f"list[{item_name}]")
        elif fs.item is not None and fs.item.py_types:
            item_types = sorted(t for t in fs.item.py_types if t != "None")
            if item_types:
                item_ann = " | ".join(item_types)
                types.add(f"list[{item_ann}]")
            else:
                types.add("list[Any]")
        else:
            types.add("list[Any]")
    if fs.is_object and not fs.children:
        types.add("dict[str, Any]")
    if not types:
        types.add("Any")
    types.discard("None")
    if not types:
        return "None"
    ordered = sorted(types)
    if len(ordered) == 1:
        return ordered[0]
    return " | ".join(ordered)


def _collect_class_names(root: dict[str, FieldSchema]) -> dict[int, str]:
    """Assign NestedModelN names to object/list-of-object schemas, pre-order."""
    names: dict[int, str] = {}
    counter = 0

    def visit(fs: FieldSchema) -> None:
        nonlocal counter
        if fs.is_object and fs.children:
            counter += 1
            names[id(fs)] = f"NestedModel{counter}"
        if fs.item is not None:
            visit(fs.item)
        for child in fs.children.values():
            visit(child)

    for fs in root.values():
        visit(fs)
    return names


def emit_pydantic(model_name: str, root: dict[str, FieldSchema]) -> str:
    """Render a Pydantic module for the inferred root object."""
    class_names = _collect_class_names(root)
    lines = [
        "from __future__ import annotations",
        "",
        "from datetime import datetime",
        "from typing import Any",
        "",
        "from pydantic import BaseModel",
        "",
    ]

    def emit_class(name: str, fields: dict[str, FieldSchema], indent: str) -> None:
        lines.append(f"{indent}class {name}(BaseModel):")
        if not fields:
            lines.append(f"{indent}    pass")
            return
        for fname, fs in fields.items():
            ann = _py_annotation(fs, class_names)
            default = " = None" if fs.optional else ""
            safe = fname if fname.isidentifier() else f'"{fname}"'
            lines.append(f"{indent}    {safe}: {ann}{default}")
        lines.append("")

    # emit nested classes first (post-order so deps exist)
    emitted: set[int] = set()

    def emit_nested(fs: FieldSchema) -> None:
        if id(fs) in emitted:
            return
        if fs.item is not None:
            emit_nested(fs.item)
        for child in fs.children.values():
            emit_nested(child)
        if fs.is_object and fs.children:
            cname = class_names[id(fs)]
            if id(fs) not in emitted:
                emitted.add(id(fs))
                emit_class(cname, fs.children, "")

    for fs in root.values():
        emit_nested(fs)
    emit_class(model_name, root, "")
    return "\n".join(lines).rstrip() + "\n"


def _zod_for(fs: FieldSchema, class_names: dict[int, str]) -> str:
    if fs.is_object and fs.children:
        inner = ", ".join(
            f"{k}: {_zod_for(v, class_names)}" for k, v in fs.children.items()
        )
        expr = f"z.object({{{inner}}})"
    elif fs.is_array:
        if fs.item is not None:
            item_expr = _zod_for(fs.item, class_names)
        else:
            item_expr = "z.any()"
        expr = f"z.array({item_expr})"
    elif fs.py_types:
        scalar_exprs = sorted({_zod_scalar_for_type(t) for t in fs.py_types if t != "None"})
        if len(scalar_exprs) == 1:
            expr = scalar_exprs[0]
        else:
            expr = f"z.union([{', '.join(scalar_exprs)}])"
    else:
        expr = "z.any()"
    if fs.optional:
        expr = f"{expr}.optional()"
    return expr


def _zod_scalar_for_type(py_type: str) -> str:
    return {
        "str": "z.string()",
        "int": "z.number().int()",
        "float": "z.number()",
        "bool": "z.boolean()",
        "datetime": "z.string().datetime()",
        "None": "z.null()",
        "Any": "z.any()",
    }.get(py_type, "z.any()")


def emit_zod(model_name: str, root: dict[str, FieldSchema]) -> str:
    """Render a Zod schema module (schema, not the z.preprocess adapter)."""
    class_names = _collect_class_names(root)
    body = ", ".join(f"{k}: {_zod_for(v, class_names)}" for k, v in root.items())
    return (
        'import { z } from "zod";\n\n'
        f"export const {model_name}Schema = z.object({{{body}}});\n"
        f"export type {model_name} = z.infer<typeof {model_name}Schema>;\n"
    )
