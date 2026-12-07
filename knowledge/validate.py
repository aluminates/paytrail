"""Validate the knowledge base: YAML loads, every source id resolves, every
legal_basis id in the deduction playbook exists, and format helpers self-test.

Run: python knowledge/validate.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
STATUSES = {"primary", "secondary", "background", "judgement"}


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        factor = 1 if i % 2 == 0 else 2  # 1-based odd positions -> factor 1
        p = GSTIN_ALPHABET.index(ch) * factor
        total += p // 36 + p % 36
    return GSTIN_ALPHABET[(36 - total % 36) % 36]


def gstin_valid(gstin: str, regex: str) -> bool:
    return bool(re.fullmatch(regex, gstin)) and gstin_check_char(gstin[:14]) == gstin[14]


def pan_holder_type(pan: str) -> str:
    return pan[3]


def load(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def main() -> int:
    errors: list[str] = []
    sources = load(ROOT / "sources.yaml")["sources"]

    rule_ids: set[str] = set()
    rules_by_file = {}
    for path in sorted((ROOT / "rules").glob("*.yaml")):
        data = load(path)
        rules_by_file[path.name] = data
        for rid, rule in data["rules"].items():
            if rid in rule_ids:
                errors.append(f"duplicate rule id {rid}")
            rule_ids.add(rid)
            st = rule.get("status")
            if st not in STATUSES:
                errors.append(f"{path.name}:{rid} bad status {st!r}")
            for sid in rule.get("sources", []):
                if sid not in sources:
                    errors.append(f"{path.name}:{rid} unknown source {sid}")

    playbook = load(ROOT / "playbooks" / "deductions.yaml")
    for tag, spec in playbook["tags"].items():
        for rid in spec.get("legal_basis", []):
            if rid not in rule_ids:
                errors.append(f"deductions:{tag} unknown legal_basis {rid}")
        if not spec.get("verdict_rules"):
            errors.append(f"deductions:{tag} has no verdict_rules")

    # context briefs may only cite existing rule ids
    for md in (ROOT / "context").glob("*.md"):
        for rid in re.findall(r"`\[([a-z_.0-9]+)\]`", md.read_text(encoding="utf-8")):
            if rid not in rule_ids:
                errors.append(f"{md.name} cites unknown rule {rid}")

    models = load(ROOT / "sie_models.yaml")
    for role in ("ocr", "speech", "translate", "extract", "decide", "detect", "guard", "pii"):
        if role not in models["models"]:
            errors.append(f"sie_models.yaml: missing role {role}")
    extraction = load(ROOT / "extraction.yaml")
    for name in extraction["doc_type_order"]:
        if name not in extraction["doc_type_keywords"]:
            errors.append(f"extraction.yaml: {name} in doc_type_order has no keywords")
    agents = load(ROOT / "agents.yaml")
    if not agents.get("model"):
        errors.append("agents.yaml: no model")
    families = set(playbook["meta"].get("families", {})) | {"receivable"}
    for tag, spec in playbook["tags"].items():
        if spec.get("family") not in families:
            errors.append(f"deductions:{tag} family {spec.get('family')} not in meta.families")

    # bill tailoring rules: known tags, attachment kinds and conditions
    packet = load(ROOT / "playbooks" / "bill_packet.yaml")
    kinds = {"declaration", "pod_image", "weighbridge_image", "gate_pass_image", "timestamp_sheet"}
    for name, spec in packet["rules"].items():
        for tag in spec.get("from_tags", []):
            if tag not in playbook["tags"]:
                errors.append(f"bill_packet:{name} unknown tag {tag}")
        for kind in spec.get("attach", []):
            if kind not in kinds:
                errors.append(f"bill_packet:{name} unknown attachment {kind}")
        if spec.get("only_if") not in (None, "bill_has_detention", "pod_unstamped"):
            errors.append(f"bill_packet:{name} unknown condition {spec.get('only_if')}")
        if not spec.get("reason"):
            errors.append(f"bill_packet:{name} has no reason")

    # every tag has a plain-language label for the owner's dashboard
    labels = load(ROOT / "labels.yaml")
    for tag in playbook["tags"]:
        if tag not in labels["tags"]:
            errors.append(f"labels.yaml: no plain label for tag {tag}")

    # format self-tests from documents.yaml
    g = rules_by_file["documents.yaml"]["rules"]["doc.gstin"]
    for ok in g["checksum"]["test_pass"]:
        if not gstin_valid(ok, g["regex"]):
            errors.append(f"GSTIN self-test should pass: {ok}")
    for bad in g["checksum"]["test_fail"]:
        if gstin_valid(bad, g["regex"]):
            errors.append(f"GSTIN self-test should fail: {bad}")
    tds = rules_by_file["tds.yaml"]["rules"]["tds.pan.holder_type"]
    if pan_holder_type("AAPFU0939F") not in tds["rate_class"]["other"]:
        errors.append("PAN holder-type self-test failed (AAPFU0939F should be a firm)")

    by_status: dict[str, int] = {}
    for data in rules_by_file.values():
        for rule in data["rules"].values():
            by_status[rule["status"]] = by_status.get(rule["status"], 0) + 1

    print(f"rules: {len(rule_ids)}  sources: {len(sources)}  deduction tags: {len(playbook['tags'])}")
    print("by status:", dict(sorted(by_status.items())))
    if errors:
        print("ERRORS:")
        for e in errors:
            print("  -", e)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
