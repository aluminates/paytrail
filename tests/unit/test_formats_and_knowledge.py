import subprocess
import sys

from paytrail.settings import ROOT
from paytrail.verify import formats
from paytrail.verify.engine import HANDLERS


def test_gstin_checksum(k):
    assert formats.gstin_valid("27AAPFU0939F1ZV", k)
    assert not formats.gstin_valid("27AABCU9603R1ZM", k)  # widely copied example with a wrong check char
    made = formats.make_gstin("29", "AABCM4821K")
    assert formats.gstin_valid(made, k)
    assert formats.gstin_pan(made) == "AABCM4821K"


def test_pan_holder_type_is_the_fourth_character(k):
    assert formats.pan_holder_type("AHKPR4821L", k) == "P"
    assert formats.pan_rate_class("AHKPR4821L", k) == "individual_huf"
    assert formats.pan_rate_class("AABCM4821K", k) == "other"  # C = company
    assert formats.pan_rate_class("AAFFD7310Q", k) == "other"  # F = firm


def test_eway_and_refs(k):
    assert formats.eway_number_ok("351200004501", k)
    assert not formats.eway_number_ok("3512-0000", k)
    assert formats.normalize_ref("LR-04521") == formats.normalize_ref("lr 4521")


def test_knowledge_validator_passes():
    result = subprocess.run([sys.executable, str(ROOT / "knowledge" / "validate.py")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_every_tag_has_a_handler_and_a_family(k):
    assert set(k.tags) <= set(HANDLERS)
    families = set(k.playbook["meta"]["families"]) | {"receivable"}
    for tag, spec in k.tags.items():
        assert spec.get("family") in families, tag
        for rule_id in spec.get("legal_basis", []):
            k.rule(rule_id)


def test_model_roles_resolve(k):
    for role in ("ocr", "speech", "translate", "extract", "decide", "detect", "guard", "pii"):
        assert "/" in k.model(role)
