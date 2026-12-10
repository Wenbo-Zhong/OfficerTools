"""Stage pinned independent crop-confirmation models for every offline release."""
import json
import shutil
from pathlib import Path
from officertools_build.build_support import sha256


def prepare_confirmation(lock, runtime, cache, fetch):
    """fetch(url, path, sha256) supplies a hash-checked, cached upstream file."""
    selected = lock["confirmation"]
    target = Path(runtime) / "confirmation"
    target.mkdir(parents=True, exist_ok=True)
    records = {}
    for language, item in selected["models"].items():
        path = Path(cache) / ("tessdata-best-" + selected["revision"] + "-" + language + ".traineddata")
        path = Path(fetch(item["url"], path, item["sha256"]))
        if path.stat().st_size != item["bytes"]:
            raise RuntimeError("Unexpected confirmation model size: " + language)
        if sha256(path) != item["sha256"]:
            raise RuntimeError("SHA256 mismatch for confirmation model: " + language)
        shutil.copy2(path, target / (language + ".traineddata"))
        records[language] = dict(item)
    license_item = selected["license"]
    path = Path(fetch(license_item["url"], Path(cache) / ("tessdata-best-" + selected["revision"] + "-LICENSE"),
                      license_item["sha256"]))
    if sha256(path) != license_item["sha256"]:
        raise RuntimeError("SHA256 mismatch for confirmation model license")
    shutil.copy2(path, target / "LICENSE")
    # Numeric config selectors work without config files. Named hOCR/TSV output
    # configs are shared with the unchanged primary detector.
    configs = Path(runtime) / "tessdata/configs"
    if configs.is_dir():
        shutil.copytree(configs, target / "configs", dirs_exist_ok=True)
    manifest = dict(version=selected["version"], revision=selected["revision"],
                    purpose="Independent crop confirmation after primary geometry rejection",
                    license=license_item, models=records)
    candidates = selected.get("gap_candidates", [])
    manifest.update(gap_candidates=candidates, primary_version=lock["version"],
                    primary_models={item["language"]: dict(lock["models"][item["language"]])
                                    for item in candidates})
    (target / "MODELS.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return target
