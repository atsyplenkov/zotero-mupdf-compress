# SPDX-License-Identifier: AGPL-3.0-or-later
import hashlib
import json
import re
import zipfile


PLATFORMS = {
    "linux-x86_64": ("Linux", "x86_64-gcc3"),
    "windows-x86_64": ("WINNT", "x86_64-msvc"),
    "macos-x86_64": ("Darwin", "x86_64-gcc3"),
    "macos-arm64": ("Darwin", "aarch64-gcc3"),
}


def program_names(os_name):
    return ("mutool.exe", "session-lock.exe") if os_name == "WINNT" else ("mutool", "session-lock")


def parse_json(data):
    """Reject duplicate keys instead of silently discarding earlier declarations."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key: {key}")
            result[key] = value
        return result

    return json.loads(data, object_pairs_hook=unique)


def verify_components(archive: zipfile.ZipFile, manifest: dict, selected: str) -> dict[str, tuple[bytes, bool]]:
    """Validate all declarations and retain only the selected platform's bytes."""
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise ValueError("candidate contains duplicate archive entries")
    if not isinstance(manifest, dict) or type(manifest.get("schemaVersion")) is not int or manifest["schemaVersion"] != 1:
        raise ValueError("unsupported component manifest version")
    platforms = manifest.get("platforms")
    if not isinstance(platforms, dict) or selected not in platforms:
        raise ValueError(f"components.json has no {selected} set")
    runtimes = set()
    verified = {}
    for platform_id, platform in platforms.items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", platform_id) or not isinstance(platform, dict):
            raise ValueError("invalid platform declaration")
        runtime = (platform.get("os"), platform.get("abi"))
        if not all(isinstance(value, str) and value for value in runtime):
            raise ValueError(f"invalid runtime: {platform_id}")
        if runtime in runtimes:
            raise ValueError(f"ambiguous runtime: {runtime[0]} {runtime[1]}")
        runtimes.add(runtime)
        if platform_id in PLATFORMS and runtime != PLATFORMS[platform_id]:
            raise ValueError(f"incorrect runtime selection: {platform_id}")
        files = platform.get("files")
        if not isinstance(files, list):
            raise ValueError("invalid component list")
        identity = hashlib.sha256(json.dumps(files, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        if identity != platform.get("artifact"):
            raise ValueError(f"{platform_id} artifact identity differs from its files")
        windows = runtime[0] == "WINNT"
        required = set(program_names(runtime[0]))
        seen = set()
        for component in files:
            if not isinstance(component, dict):
                raise ValueError("invalid component entry")
            name = component.get("name")
            if (not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name) or
                    (windows and (name.endswith(".") or re.match(
                        r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.I)))):
                raise ValueError(f"{platform_id}: invalid component name")
            normalized = name.lower() if runtime[0] in ("WINNT", "Darwin") else name
            if normalized in seen:
                raise ValueError(f"{platform_id}: duplicate component name")
            seen.add(normalized)
            if component.get("path") != f"{platform_id}/{name}":
                raise ValueError(f"{platform_id} has an unsafe component path")
            entry = "native/" + component["path"]
            if entry not in names:
                raise ValueError(f"missing component: {entry}")
            executable = component.get("executable")
            if not isinstance(executable, bool):
                raise ValueError(f"{entry} has no executable mode")
            if executable:
                required.discard(name)
            contents = archive.read(entry)
            if hashlib.sha256(contents).hexdigest() != component.get("sha256"):
                raise ValueError(f"component digest mismatch: {entry}")
            if platform_id == selected:
                verified[name] = (contents, executable)
        if required:
            raise ValueError(f"{platform_id} is missing required executables: {', '.join(sorted(required))}")
    return verified
