"""Offline structural inspection of an XML Roblox place, NOT a gameplay/security certification.

Never executes Luau, resolves asset URLs, or prints embedded names/script sources.
Run before a separate engine playtest. Binary places require a different inspector.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import stat
import sys
import xml.etree.ElementTree as ET

MAX_BYTES = 16 * 1024 * 1024
MAX_INSTANCES = 20000


class InspectionError(ValueError):
    """Sanitized operator-facing failure."""


def inspect_place(path: Path) -> dict:
    path = Path(path)
    if path.suffix.lower() != ".rbxlx":
        raise InspectionError("Structural inspection requires an XML .rbxlx place.")
    try:
        if any(p.is_symlink() for p in (path, *path.parents)):
            raise InspectionError("Symlink paths are not accepted.")
        if not stat.S_ISREG(path.lstat().st_mode):
            raise InspectionError("Place must be a regular file.")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                             | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                raise InspectionError("Place must be a regular file within the size limit.")
            content = handle.read(MAX_BYTES + 1)
    except OSError:
        raise InspectionError("Unable to read place.") from None
    if len(content) > MAX_BYTES:
        raise InspectionError("Place exceeds the size limit.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeError:
        raise InspectionError("Place must be UTF-8 XML.") from None
    if "\x00" in text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise InspectionError("XML declarations with entities or a DTD are not accepted.")
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        raise InspectionError("Place is not valid XML.") from None
    if root.tag != "roblox" or root.get("version") != "4":
        raise InspectionError("Expected a Roblox version 4 XML place.")
    items = list(root.iter("Item"))
    if len(items) > MAX_INSTANCES:
        raise InspectionError("Place exceeds the instance limit.")
    counts = Counter(item.get("class", "") for item in items)
    # Do not return untrusted class names; even a malformed class can contain private text.
    familiar = {"Workspace", "Part", "SpawnLocation", "Model", "Folder", "Script",
                "LocalScript", "ModuleScript", "ServerScriptService", "ReplicatedStorage",
                "StarterPlayer", "StarterPlayerScripts", "Lighting", "HttpService"}
    summaries = {name: counts[name] for name in sorted(familiar) if counts[name]}
    source_count = sum(1 for node in root.iter() if node.get("name") == "Source")
    http_enabled = any(
        node.tag == "bool" and node.get("name") == "HttpEnabled"
        and (node.text or "").strip().lower() == "true"
        for item in items if item.get("class") == "HttpService" for node in item.iter()
    )
    return {
        "format": "roblox-xml-v4", "bytes": len(content), "instances": len(items),
        "known_class_counts": summaries,
        "other_class_instances": sum(count for name, count in counts.items() if name not in familiar),
        "embedded_source_properties": source_count,
        "http_service_enabled": http_enabled,
        "checks": {"xml_parsed": True, "bounded_input": True,
                   "luau_executed": False, "gameplay_tested": False,
                   "privacy_approved": False, "safe_to_publish_certified": False},
        "next_step": "Review source and assets privately, then test in the Roblox engine before release.",
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid inspector arguments; use --help. Argument values suppressed.\n")


def main() -> int:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("place", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_place(args.place), indent=2))
    except InspectionError as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
