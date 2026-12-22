"""Static, bounded parsers. Keep identifiers, never source, scripts or doc paragraphs."""

import ast
import hashlib
import json
import re
import tomllib
from pathlib import PurePosixPath

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from ..secret_filter import SecretDetectedError, reject_secrets
from .history import MANIFESTS
from .js_imports import JS_EXTENSION_SET, js_source, resolve_js_relative_targets
from .python_imports import relative_targets
from .workspaces import npm, pnpm, uv
from .workspaces.discovery import nearest
from .reader import decode, safe

LANGUAGES = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".rs": "Rust",
    ".go": "Go",
    ".java": "Java",
    ".cs": "C#",
    ".rb": "Ruby",
    ".cpp": "C++",
    ".c": "C",
    ".md": "Markdown",
    ".sql": "SQL",
}
IDENT = re.compile(r"[\w.:/@-]{1,96}")
MAX_FACT_BYTES = 16384
MAX_PYTHON_IMPORTS = 60
MAX_PYTHON_RELATIVE_IMPORTS = 60
MAX_PYTHON_IDENT_CHARS = 64
MAX_PYTHON_MODULE_CHARS = 320
MAX_PYTHON_MODULE_PARTS = 32
MAX_PACKAGE_NAME_CHARS = 128
MAX_PACKAGE_SEGMENT_CHARS = 32
MAX_PACKAGE_SEGMENTS = 16
MAX_CONFIG_KEYS = 200
MAX_CONFIG_KEY_DEPTH = 4
MAX_CONFIG_SEGMENT_CHARS = 64
_UNBROKEN_TOKEN_RE = re.compile(r"[A-Za-z0-9]{32,}")
_NPM_NAME_RE = re.compile(r"^(?:@[a-z0-9._-]+/)?[a-z0-9._-]+$")
_PYTHON_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?$")
_CONFIG_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_EXCLUDED_PY_PROJECT_KEYS = frozenset({"dependencies", "optional-dependencies"})
_JS_DICT_CONFIG_SECTIONS = ("scripts", "engines")
_JS_SCALAR_CONFIG_KEYS = ("exports", "type", "sideEffects")
_FACT_METADATA_RESERVE = 360


def names(values):
    return sorted(
        {
            x
            for x in values
            if isinstance(x, str)
            and IDENT.fullmatch(x)
            and safe(x.lstrip("@"))
            and ".." not in x
            and not x.startswith("/")
        }
    )


def _valid_python_ident(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_PYTHON_IDENT_CHARS
        and value.isidentifier()
        and bool(safe(value, MAX_PYTHON_IDENT_CHARS))
    )


def _valid_python_module(value):
    if not isinstance(value, str) or not 0 < len(value) <= MAX_PYTHON_MODULE_CHARS:
        return False
    parts = value.split(".")
    if not 1 <= len(parts) <= MAX_PYTHON_MODULE_PARTS:
        return False
    if not all(_valid_python_ident(part) for part in parts):
        return False
    return bool(safe(value, MAX_PYTHON_MODULE_CHARS))


def runtime(value):
    return value if isinstance(value, str) and re.fullmatch(r"[0-9vXx., ~^<>=!|*-]{1,64}", value) else ""


def _import_count_phrase(absolute_count, relative_count):
    parts = []
    if absolute_count:
        parts.append(f"{absolute_count} absolute")
    if relative_count:
        parts.append(f"{relative_count} relative")
    return " and ".join(parts)


def python_source(text):
    if text.count("\n") > 15000 or len(text) > 192000:
        raise ValueError
    tree = ast.parse(text)
    imports = set()
    relative = set()
    for index, node in enumerate(ast.walk(tree)):
        if index > 30000:
            raise ValueError
        if isinstance(node, ast.Import):
            imports.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                for alias in node.names:
                    relative.add((node.level, node.module or "", alias.name, alias.asname or ""))
            elif node.module:
                imports.add(node.module)
    all_imports = []
    rejected_imports = 0
    for item in sorted(imports):
        if _valid_python_module(item):
            all_imports.append(item)
        else:
            rejected_imports += 1

    valid_relative = []
    rejected_relative = 0
    for level, module, name, alias in sorted(relative):
        if (module and not _valid_python_module(module)) or (name != "*" and not _valid_python_ident(name)):
            rejected_relative += 1
            continue
        evidence = dict(level=level, module=module, name=name)
        if alias and _valid_python_ident(alias):
            evidence["alias"] = alias
        valid_relative.append(evidence)

    base_overhead = len(json.dumps({"imports": [], "relative_imports": []})) + _FACT_METADATA_RESERVE
    remaining = MAX_FACT_BYTES - base_overhead

    kept_imports = []
    truncated_imports = 0
    for index, imp in enumerate(all_imports):
        if len(kept_imports) == MAX_PYTHON_IMPORTS:
            truncated_imports += len(all_imports) - index
            break
        cost = len(json.dumps(imp)) + 2  # Include the possible list separator.
        if cost > remaining:
            truncated_imports += 1
            continue
        remaining -= cost
        kept_imports.append(imp)

    facts = dict(imports=kept_imports)
    relative_imports = []
    truncated_relative = 0
    for index, evidence in enumerate(valid_relative):
        if len(relative_imports) == MAX_PYTHON_RELATIVE_IMPORTS:
            truncated_relative += len(valid_relative) - index
            break
        cost = len(json.dumps(evidence)) + 2  # Include the possible list separator.
        if cost > remaining:
            truncated_relative += 1
            continue
        remaining -= cost
        relative_imports.append(evidence)
    if relative_imports:
        facts["relative_imports"] = relative_imports
    if truncated_imports:
        facts["truncated_imports"] = truncated_imports
    if truncated_relative:
        facts["truncated_relative_imports"] = truncated_relative
    if rejected_imports:
        facts["rejected_imports"] = rejected_imports
    if rejected_relative:
        facts["rejected_relative_imports"] = rejected_relative
    has_truncated = bool(truncated_imports or truncated_relative)
    has_rejected = bool(rejected_imports or rejected_relative)
    if has_truncated and has_rejected:
        trunc_phrase = _import_count_phrase(truncated_imports, truncated_relative)
        rej_phrase = _import_count_phrase(rejected_imports, rejected_relative)
        facts["limitation"] = (
            f"Incomplete Python imports: omitted {trunc_phrase} (limit) and "
            f"{rej_phrase} (unsupported or rejected) Python imports."
        )
    elif has_truncated:
        facts["limitation"] = (
            f"Import limit reached: omitted {_import_count_phrase(truncated_imports, truncated_relative)} Python imports."
        )
    elif has_rejected:
        facts["limitation"] = (
            f"Unsupported or rejected Python imports: omitted {_import_count_phrase(rejected_imports, rejected_relative)} Python imports."
        )
    return facts


def valid_package_name(value, *, ecosystem="python"):
    """Validate a Python or npm package name per segment without relaxing secret filters."""
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= MAX_PACKAGE_NAME_CHARS
        or not value.isprintable()
        or ".." in value
        or value.startswith("/")
        or "://" in value
        or _UNBROKEN_TOKEN_RE.search(value)
    ):
        return False
    try:
        reject_secrets(value)
    except SecretDetectedError:
        return False
    lower = value.lower()
    if ecosystem == "python":
        if not _PYTHON_NAME_RE.fullmatch(lower):
            return False
        segments = [seg for seg in re.split(r"[-._]+", lower) if seg]
    elif ecosystem == "javascript":
        if not _NPM_NAME_RE.fullmatch(lower):
            return False
        body = lower[1:] if lower.startswith("@") else lower
        chunks = body.split("/")
        if len(chunks) > 2 or any(not c or c.startswith(".") or c.endswith(".") for c in chunks):
            return False
        segments = [seg for chunk in chunks for seg in re.split(r"[-._]+", chunk) if seg]
    else:
        return False
    if not 1 <= len(segments) <= MAX_PACKAGE_SEGMENTS:
        return False
    return all(len(seg) <= MAX_PACKAGE_SEGMENT_CHARS and bool(safe(seg, MAX_PACKAGE_SEGMENT_CHARS)) for seg in segments)


def parse_python_dependencies(raw_deps):
    """Parse PEP 508 dependency strings via packaging.requirements with privacy-safe accounting."""
    if not isinstance(raw_deps, list) or any(not isinstance(item, str) for item in raw_deps):
        return None, 0, "unsupported_dependency_declaration"
    accepted = {}
    filtered = 0
    for raw_spec in raw_deps:
        cleaned = raw_spec.strip()
        if not cleaned:
            return None, filtered, "unsupported_dependency_declaration"
        try:
            reject_secrets(cleaned)
        except SecretDetectedError:
            filtered += 1
            continue
        try:
            req = Requirement(cleaned)
        except InvalidRequirement:
            return None, filtered, "unsupported_dependency_declaration"
        if req.url is not None:
            return None, filtered, "unsupported_dependency_declaration"
        norm = canonicalize_name(req.name)
        display = req.name.lower()
        if not valid_package_name(norm, ecosystem="python") or not valid_package_name(display, ecosystem="python"):
            filtered += 1
            continue
        accepted.setdefault(norm, display)
    return accepted, filtered, None


def parse_javascript_dependencies(doc):
    """Parse npm package.json dependency sections with scoped-package and secret protection."""
    if not isinstance(doc, dict):
        return None, 0, "unsupported_dependency_declaration"
    accepted = {}
    filtered = 0
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        if section not in doc:
            continue
        block = doc[section]
        if not isinstance(block, dict) or any(
            not isinstance(k, str) or not isinstance(v, str) for k, v in block.items()
        ):
            return None, filtered, "unsupported_dependency_declaration"
        for raw_name, raw_spec in block.items():
            try:
                reject_secrets(raw_name, raw_spec)
            except SecretDetectedError:
                filtered += 1
                continue
            cleaned = raw_name.strip()
            if not cleaned or cleaned != raw_name or not valid_package_name(cleaned, ecosystem="javascript"):
                filtered += 1
                continue
            norm = cleaned.lower()
            accepted.setdefault(norm, norm)
    return accepted, filtered, None


_SAFE_CONSTRAINT_RE = re.compile(r"^[0-9A-Za-z.=<>!~^*,|+\- ]{1,80}$")

_JS_GROUP_TO_SECTION = {
    "runtime": "dependencies",
    "dev": "devDependencies",
    "peer": "peerDependencies",
    "optional": "optionalDependencies",
}


def _safe_constraint(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        return ""
    if not _SAFE_CONSTRAINT_RE.fullmatch(cleaned) or cleaned.startswith(".") or ".." in cleaned:
        return ""
    try:
        reject_secrets(cleaned)
    except SecretDetectedError:
        return ""
    return cleaned if cleaned.isprintable() else ""


def parse_python_dependency_details(doc):
    """Extract manifest-declared Python dependency constraints and groups (runtime/optional/dev)."""
    if not isinstance(doc, dict):
        return {}
    details = {}

    def record(raw_list, group):
        if not isinstance(raw_list, list):
            return
        for raw_spec in raw_list:
            if not isinstance(raw_spec, str):
                continue
            cleaned = raw_spec.strip()
            if not cleaned:
                continue
            try:
                reject_secrets(cleaned)
                req = Requirement(cleaned)
            except (SecretDetectedError, InvalidRequirement):
                continue
            if req.url is not None:
                continue
            norm = canonicalize_name(req.name)
            if not valid_package_name(norm, ecosystem="python"):
                continue
            constraint = _safe_constraint(str(req.specifier))
            details.setdefault(norm, {"constraint": constraint, "group": group})

    project = doc.get("project", {})
    if isinstance(project, dict):
        record(project.get("dependencies", []), "runtime")
        optional = project.get("optional-dependencies", {})
        if isinstance(optional, dict):
            for key in sorted(optional):
                record(optional[key], "optional")
    groups = doc.get("dependency-groups", {})
    if isinstance(groups, dict):
        for key in sorted(groups):
            record(groups[key], "dev")
    return details


def parse_javascript_dependency_details(doc):
    """Extract manifest-declared npm dependency constraints and normalized groups."""
    if not isinstance(doc, dict):
        return {}
    group_map = (
        ("dependencies", "runtime"),
        ("devDependencies", "dev"),
        ("peerDependencies", "peer"),
        ("optionalDependencies", "optional"),
    )
    details = {}
    for section, group in group_map:
        block = doc.get(section)
        if not isinstance(block, dict):
            continue
        for raw_name, raw_spec in block.items():
            if not isinstance(raw_name, str) or not isinstance(raw_spec, str):
                continue
            try:
                reject_secrets(raw_name, raw_spec)
            except SecretDetectedError:
                continue
            cleaned = raw_name.strip()
            if not cleaned or cleaned != raw_name or not valid_package_name(cleaned, ecosystem="javascript"):
                continue
            norm = cleaned.lower()
            existing = details.get(norm)
            if existing is None:
                details[norm] = {"constraint": _safe_constraint(raw_spec), "group": group}
            else:
                groups = existing.get("groups")
                if groups is None:
                    if existing["group"] != group:
                        existing["groups"] = [existing["group"], group]
                elif group not in groups:
                    groups.append(group)
    return details


def derive_javascript_dependency_groups(details):
    """Derive package.json section membership from normalized dependency_details."""
    if not isinstance(details, dict):
        return {}
    buckets = {section: set() for section in _JS_GROUP_TO_SECTION.values()}
    for dep_name, info in details.items():
        if not isinstance(dep_name, str) or not isinstance(info, dict):
            continue
        raw_groups = info.get("groups")
        groups = (
            raw_groups
            if isinstance(raw_groups, list) and raw_groups
            else ([info["group"]] if isinstance(info.get("group"), str) else [])
        )
        for group in groups:
            section = _JS_GROUP_TO_SECTION.get(group)
            if section is not None:
                buckets[section].add(dep_name)
    return {section: sorted(names_set) for section, names_set in buckets.items() if names_set}


def _valid_config_segment(segment):
    """Validate one structural config key segment without persisting values or secrets."""
    if (
        not isinstance(segment, str)
        or not 0 < len(segment) <= MAX_CONFIG_SEGMENT_CHARS
        or not _CONFIG_SEGMENT_RE.fullmatch(segment)
        or ".." in segment
        or "://" in segment
        or _UNBROKEN_TOKEN_RE.search(segment)
    ):
        return False
    try:
        reject_secrets(segment)
    except SecretDetectedError:
        return False
    return bool(safe(segment, MAX_CONFIG_SEGMENT_CHARS))


def _format_config_segment(segment):
    """Preserve segment boundaries when a literal config key segment contains a dot."""
    return f'"{segment}"' if "." in segment else segment


def _collect_config_keys(prefix, obj, out, *, depth, max_depth):
    """Collect bounded dotted config key names (never values) from a mapping."""
    filtered = 0
    if not isinstance(obj, dict):
        return filtered
    for raw_key, value in obj.items():
        if not _valid_config_segment(raw_key):
            filtered += 1
            continue
        seg = _format_config_segment(raw_key)
        path = f"{prefix}.{seg}" if prefix else seg
        if isinstance(value, dict) and depth < max_depth:
            if not value:
                out.add(path)
            else:
                filtered += _collect_config_keys(path, value, out, depth=depth + 1, max_depth=max_depth)
        else:
            out.add(path)
    return filtered


def _bound_config_keys(keys, filtered):
    ordered = sorted(keys)
    truncated = max(0, len(ordered) - MAX_CONFIG_KEYS)
    return ordered[:MAX_CONFIG_KEYS], filtered, truncated


def parse_python_config_keys(doc):
    """Extract privacy-safe structural config key names from pyproject.toml.

    Tracks non-dependency [project.*] keys and [tool.*] keys up to bounded depth.
    Never returns raw values, URLs, tokens, or scripts.
    """
    if not isinstance(doc, dict):
        return [], 0, 0
    keys = set()
    filtered = 0
    project = doc.get("project")
    if isinstance(project, dict):
        for raw_key, value in project.items():
            if raw_key in _EXCLUDED_PY_PROJECT_KEYS:
                continue
            if not _valid_config_segment(raw_key):
                filtered += 1
                continue
            key_path = f"project.{_format_config_segment(raw_key)}"
            if isinstance(value, dict):
                if not value:
                    keys.add(key_path)
                else:
                    filtered += _collect_config_keys(
                        key_path, value, keys, depth=3, max_depth=MAX_CONFIG_KEY_DEPTH
                    )
            else:
                keys.add(key_path)
    tool = doc.get("tool")
    if isinstance(tool, dict):
        filtered += _collect_config_keys("tool", tool, keys, depth=2, max_depth=MAX_CONFIG_KEY_DEPTH)
    return _bound_config_keys(keys, filtered)


def parse_javascript_config_keys(doc):
    """Extract privacy-safe structural config key names from package.json.

    Tracks scripts.<name>, engines.<name>, exports, type, and sideEffects.
    Strictly excludes dependency sections and never returns raw values or scripts.
    """
    if not isinstance(doc, dict):
        return [], 0, 0
    keys = set()
    filtered = 0
    for section in _JS_DICT_CONFIG_SECTIONS:
        if section not in doc:
            continue
        block = doc.get(section)
        if not isinstance(block, dict):
            filtered += 1
            continue
        for raw_key in block:
            if not _valid_config_segment(raw_key):
                filtered += 1
                continue
            keys.add(f"{section}.{_format_config_segment(raw_key)}")
    for key in _JS_SCALAR_CONFIG_KEYS:
        if key in doc:
            keys.add(key)
    return _bound_config_keys(keys, filtered)


def _attach_config_keys(result, config_keys, filtered, truncated):
    """Attach bounded config_keys without evicting existing manifest fields."""
    base_size = len(json.dumps(result))
    probe = dict(
        result,
        config_keys=[],
        **({"filtered_config_keys": filtered} if filtered else {}),
        **({"truncated_config_keys": truncated} if truncated else {}),
    )
    remaining = MAX_FACT_BYTES - len(json.dumps(probe)) - _FACT_METADATA_RESERVE
    kept = []
    if remaining >= 0:
        for index, key in enumerate(config_keys):
            cost = len(json.dumps(key)) + (2 if kept else 0)
            if cost > remaining:
                truncated += len(config_keys) - index
                break
            kept.append(key)
            remaining -= cost
    else:
        # Preserve existing manifest fields when they already fill MAX_FACT_BYTES.
        truncated += len(config_keys)
    candidate = dict(result, config_keys=kept)
    if filtered:
        candidate["filtered_config_keys"] = filtered
    if truncated:
        candidate["truncated_config_keys"] = truncated
    if filtered or truncated:
        notes = []
        if filtered:
            notes.append(f"filtered {filtered} config key(s)")
        if truncated:
            notes.append(f"omitted {truncated} config key(s) due to bounds")
        msg = "Incomplete manifest config keys: " + " and ".join(notes) + "."
        existing = result.get("limitation")
        candidate["limitation"] = f"{existing} {msg}" if existing else msg
    if len(json.dumps(candidate)) <= MAX_FACT_BYTES:
        result.update(candidate)
    else:
        minimal = dict(result, config_keys=kept)
        if filtered:
            minimal["filtered_config_keys"] = filtered
        if truncated:
            minimal["truncated_config_keys"] = truncated
        if len(json.dumps(minimal)) <= MAX_FACT_BYTES:
            result.update(minimal)
        elif base_size <= MAX_FACT_BYTES:
            return


def _add_script_commands(result, scripts):
    """Keep aliases within the remaining fact budget without evicting dependencies."""
    if not scripts:
        return
    targets = set(result["entries"])
    commands = {}
    remaining = MAX_FACT_BYTES - len(json.dumps(dict(result, commands={}, omitted_commands=len(scripts))))
    omitted = 0
    for name, target in sorted(scripts.items()):
        if not (isinstance(target, str) and target in targets and safe(target)):
            continue
        module, _, attr = target.partition(":")
        if not (_valid_python_module(module) and _valid_python_module(attr)):
            continue
        if not (re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}", name) and safe(name)):
            continue
        cost = len(json.dumps({name: target})) - 2 + (2 if commands else 0)
        if cost > remaining:
            omitted += 1
            continue
        commands[name] = target
        remaining -= cost
    if commands:
        result["commands"] = commands
    if omitted and len(json.dumps(dict(result, omitted_commands=omitted))) <= MAX_FACT_BYTES:
        result["omitted_commands"] = omitted


def python_manifest(text):
    doc = tomllib.loads(text)
    project = doc.get("project", {})
    if not isinstance(project, dict):
        raise ValueError
    dynamic = project.get("dynamic", [])
    if not isinstance(dynamic, list):
        raise ValueError
    deps = project.get("dependencies", [])
    accepted, filtered, error_reason = parse_python_dependencies(deps)
    if error_reason is not None:
        raise ValueError(error_reason)
    dependencies = sorted(accepted)
    details = parse_python_dependency_details(doc)
    scripts = project.get("scripts", {})
    if not isinstance(scripts, dict):
        scripts = {}
    result = dict(
        dependencies=dependencies,
        dependency_details=details,
        _workspace=uv.metadata(doc, dependencies),
        entries=names(scripts.values()),
        runtime=runtime(project.get("requires-python", "")),
        dynamic="dependencies" in dynamic,
    )
    if filtered:
        result["filtered_dependencies"] = filtered
        result["limitation"] = f"Filtered {filtered} dependency declaration(s) that failed privacy or identifier bounds."
    _add_script_commands(result, scripts)
    cfg_keys, cfg_filtered, cfg_truncated = parse_python_config_keys(doc)
    _attach_config_keys(result, cfg_keys, cfg_filtered, cfg_truncated)
    return result


def javascript(text):
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError
    accepted, filtered, error_reason = parse_javascript_dependencies(doc)
    if error_reason is not None:
        raise ValueError(error_reason)
    bins = doc.get("bin", {})
    entries = [doc.get("main"), doc.get("module"), *([bins] if isinstance(bins, str) else bins.values())]
    spaces = doc.get("workspaces", [])
    if isinstance(spaces, dict):
        spaces = spaces.get("packages", [])
    result = dict(
        dependencies=sorted(accepted),
        dependency_details=parse_javascript_dependency_details(doc),
        _workspace=npm.metadata(doc, spaces),
        entries=names(entries),
        runtime=runtime(doc.get("engines", {}).get("node", "")),
        workspaces=[safe(s) for s in spaces[:30] if safe(s)],
    )
    if filtered:
        result["filtered_dependencies"] = filtered
        result["limitation"] = f"Filtered {filtered} dependency declaration(s) that failed privacy or identifier bounds."
    cfg_keys, cfg_filtered, cfg_truncated = parse_javascript_config_keys(doc)
    _attach_config_keys(result, cfg_keys, cfg_filtered, cfg_truncated)
    return result


def headings(text):
    result = []
    references = {}
    section = ""
    for line in text.splitlines():
        if line.startswith("#"):
            section = safe(line.lstrip("# ").strip())
        match = re.match(r"(?i)^we use `?([\w-]{2,40})\b", line)
        if section and match and safe(match[1]) and len(references) < 10:
            references[match[1].lower()] = section
        if section and (
            re.search(r"(?i)\bdecision\b", section) or re.match(r"(?i)^we (use|chose|decided)", line)
        ):
            result.append(section)
    return dict(sections=list(dict.fromkeys(result))[:10], references=references)


def parser(path):
    name = PurePosixPath(path).name
    if name == "pnpm-workspace.yaml":
        return pnpm.config
    if name == "pyproject.toml":
        return python_manifest
    if name == "package.json":
        return javascript
    if name.endswith(".py"):
        return python_source
    if PurePosixPath(path).suffix in JS_EXTENSION_SET:
        return js_source
    if name.lower().endswith(".md") and re.search("readme|adr|decisions", path.lower()):
        return headings


def analyze(path, raw):
    if b"\0" in raw:
        return dict(limitation="Binary file")
    text = decode(raw)
    if (raw and not text) or any(len(line) > 16384 for line in text.splitlines()):
        return dict(limitation="Encoding or line limit")
    analyzer = parser(path)
    try:
        result = analyzer(text) if analyzer else {}
        if len(json.dumps(result)) > MAX_FACT_BYTES or result.get("dynamic"):
            raise ValueError
    except (KeyError, SyntaxError, ValueError, TypeError, RecursionError, AttributeError, OverflowError):
        return dict(limitation="Unsupported or malformed source")
    return dict(result, sha256=hashlib.sha256(raw).hexdigest())


def code_map(tree, facts, emit, manifests):
    packages = {PurePosixPath(p).parent for p in tree if PurePosixPath(p).name in MANIFESTS}
    roots = {str(p) for p in packages}
    modules = {}
    python_packages = {}
    js_packages = {}
    for path in tree:
        suffix = PurePosixPath(path).suffix
        if path.endswith(".py"):
            root = nearest(path, roots)
            python_packages[path] = root
            modules.setdefault((root, PurePosixPath(path).stem), []).append(path)
        elif suffix in JS_EXTENSION_SET:
            js_packages[path] = nearest(path, roots)
    for path, blob in tree.items():
        file = PurePosixPath(path)
        package = next((p for p in file.parents if p in packages), PurePosixPath("."))
        role = "file"
        if file.name in MANIFESTS:
            role = "manifest"
        elif (
            file.name.startswith("test_")
            or "tests" in file.parts
            or ".test." in path
            or file.stem.endswith("_test")
        ):
            role = "test"
        elif path.startswith(".github/workflows/"):
            role = "ci"
        elif "migration" in path.lower():
            role = "migration"
        elif file.suffix == ".py":
            role = "module"
        fact = facts.get((path, blob), {})
        data = {k: v for k, v in fact.items() if k not in {"_workspace", "dependency_details", "config_keys"}}
        if file.name == "package.json" and "dependency_groups" not in data:
            derived_groups = derive_javascript_dependency_groups(fact.get("dependency_details"))
            if derived_groups:
                data["dependency_groups"] = derived_groups
        manifest_path = (package / "pyproject.toml").as_posix()
        manifest = manifests.get((manifest_path, tree.get(manifest_path)))
        if manifest is not None:
            for dependency, section in data.get("references", {}).items():
                if dependency not in manifest:
                    emit(
                        "discrepancy",
                        path,
                        "Check documentation against package dependencies",
                        section=section,
                        dependency=dependency,
                        other=manifest_path,
                        blob=blob,
                        manifest_blob=tree[manifest_path],
                        basis="inferred",
                        limitation="README or ADR reference missing from direct dependencies. Names may differ.",
                    )
        emit(
            role,
            path,
            file.name,
            blob=blob,
            package=str(package),
            language=LANGUAGES.get(file.suffix, "Other"),
            **data,
        )
        for section in data.get("sections", []):
            emit("documentation", path, "Review section — " + section, blob=blob, basis="inferred")
        for name in data.get("imports", []):
            targets = modules.get((str(package), name.split(".")[-1]), [])
            if len(targets) == 1 and targets[0] != path:
                emit(
                    "import",
                    path,
                    "Possible internal import",
                    other=targets[0],
                    module=name,
                    blob=blob,
                    basis="inferred",
                )
        if file.suffix == ".py":
            rel_pairs = relative_targets(path, str(package), data.get("relative_imports", []), python_packages)
        elif file.suffix in JS_EXTENSION_SET:
            rel_pairs = resolve_js_relative_targets(path, str(package), data.get("relative_imports", []), js_packages)
        else:
            rel_pairs = []
        for name, targets in rel_pairs:
            if len(targets) == 1 and targets[0] != path:
                emit(
                    "import",
                    path,
                    "Possible internal import",
                    other=targets[0],
                    module=name,
                    blob=blob,
                    basis="inferred",
                )
