"""Targeted NRCeS snapshot assertions for synthetic documents, never a certification validator."""
import json
import os
import tarfile
from functools import lru_cache
from pathlib import Path
from xml.etree.ElementTree import fromstring


@lru_cache
def snapshots(path: str) -> dict[str, list[dict]]:
    result = {}
    with tarfile.open(path, "r:gz") as archive:
        for item in archive:
            if item.name.startswith("package/StructureDefinition-") and item.name.endswith(".json"):
                stream = archive.extractfile(item)
                assert stream and item.size < 10_000_000
                definition = json.load(stream)
                if "snapshot" in definition:
                    result[definition["url"]] = definition["snapshot"]["element"]
    return result


def check_fields(resource: dict, rules: list[dict]) -> None:
    for rule in rules:
        if ":" in rule["id"]:
            continue
        fields = rule["path"].split(".")[1:]
        if not fields:
            continue
        parents = [resource]
        for index, part in enumerate(fields):
            children = []
            for obj in parents:
                if not isinstance(obj, dict):
                    continue
                names = [part]
                if part.endswith("[x]"):
                    names = [name for name in obj if name.startswith(part[:-3])]
                values: list = []
                for name in names:
                    if name in obj:
                        values.extend(obj[name] if isinstance(obj[name], list) else [obj[name]])
                if index == len(fields) - 1:
                    assert len(values) >= rule["min"], rule["id"]
                    assert rule["max"] == "*" or len(values) <= int(rule["max"]), rule["id"]
                    for k, fixed in rule.items():
                        if k.startswith("fixed"):
                            assert all(value == fixed for value in values), rule["id"]
                children.extend(values)
            parents = children


def check_document(bundle: dict) -> None:
    """Assert graph, XHTML and basic profile rules. Slicing, binding and FHIRPath need the full validator."""
    assert bundle["type"] == "document" and bundle["entry"][0]["resource"]["resourceType"] == "Composition"
    entries = {entry["fullUrl"]: entry["resource"] for entry in bundle["entry"]}
    assert len(entries) == len(bundle["entry"])
    path = os.environ.get("HMS_NRCE_PROFILE_PACKAGE")
    if path:
        profiles = snapshots(str(Path(path)))
        for resource in [bundle, *entries.values()]:
            check_fields(resource, profiles[resource["meta"]["profile"][0]])
    for item in entries.values():
        assert fromstring(item["text"]["div"]).tag == "{http://www.w3.org/1999/xhtml}div"
    def walk(node):
        if isinstance(node, dict):
            if "reference" in node:
                assert entries[node["reference"]]["resourceType"] == node["type"]
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)
    walk(bundle)
