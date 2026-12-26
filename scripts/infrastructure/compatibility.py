import json
from typing import NotRequired, cast

from domain.models import AppCompatibility, BundleCatalog, BundleHeader, CatalogBundle, PatchFields, ProcessedPatch


class StoredPatch(PatchFields):
    compatiblePackagesKey: NotRequired[int]


class StoredBundle(BundleHeader):
    patches: list[StoredPatch]
    compatibilities: list[list[AppCompatibility]]


def restore_catalog(saved: dict[str, StoredBundle]) -> BundleCatalog:
    catalog: BundleCatalog = {}
    for repo_id, bundle in saved.items():
        targets = bundle.get("compatibilities", [])
        patches: list[ProcessedPatch] = []
        for stored in bundle.get("patches", []):
            fields = stored.copy()
            key = fields.pop("compatiblePackagesKey", None)
            patch = cast(ProcessedPatch, fields)
            if key is not None:
                patch["compatiblePackages"] = targets[key]
            patches.append(patch)
        header = dict(bundle)
        header.pop("compatibilities", None)
        catalog[repo_id] = cast(CatalogBundle, {**header, "patches": patches})
    return catalog


def store_catalog(catalog: BundleCatalog) -> dict[str, StoredBundle]:
    saved: dict[str, StoredBundle] = {}
    for repo_id, bundle in catalog.items():
        indices: dict[str, int] = {}
        targets: list[list[AppCompatibility]] = []
        patches: list[StoredPatch] = []
        for patch in bundle["patches"]:
            fields = patch.copy()
            packages = fields.pop("compatiblePackages", None)
            stored = cast(StoredPatch, fields)
            if packages:
                identity = json.dumps(packages, sort_keys=True)
                if identity not in indices:
                    indices[identity] = len(targets)
                    targets.append(packages)
                stored["compatiblePackagesKey"] = indices[identity]
            patches.append(stored)
        saved[repo_id] = {**bundle, "patches": patches, "compatibilities": targets}
    return saved
