"""Load knowledge/ once: rules, deduction playbook, extraction schemas, model ids, agent settings.

Every decision row stores `Knowledge.version` (a hash of every file), so a rule change can be
replayed against old trips and an audit can say which rules produced which verdict.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from paytrail.settings import get_settings


class KnowledgeError(KeyError):
    pass


@dataclass
class Knowledge:
    root: Path
    rules: dict[str, dict[str, Any]] = field(default_factory=dict)
    rule_file: dict[str, str] = field(default_factory=dict)
    playbook: dict[str, Any] = field(default_factory=dict)
    bill_packet: dict[str, Any] = field(default_factory=dict)
    extraction: dict[str, Any] = field(default_factory=dict)
    models: dict[str, Any] = field(default_factory=dict)
    agents: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, Any] = field(default_factory=dict)
    labels: dict[str, Any] = field(default_factory=dict)  # plain words for the owner's dashboard
    version: str = ""

    # --- rules -------------------------------------------------------------------------------
    def rule(self, rule_id: str) -> dict[str, Any]:
        try:
            return self.rules[rule_id]
        except KeyError as error:
            raise KnowledgeError(f"unknown rule id {rule_id!r}") from error

    def value(self, rule_id: str, *path: str | int) -> Any:
        """knowledge.value('tds.contractor.rate', 'rate', 'individual_huf') -> 0.01"""
        node: Any = self.rule(rule_id)
        for key in path:
            try:
                node = node[key]
            except (KeyError, IndexError, TypeError) as error:
                raise KnowledgeError(f"{rule_id}: no {'/'.join(map(str, path))}") from error
        return node

    def status(self, rule_id: str) -> str:
        return str(self.rule(rule_id).get("status", ""))

    def citation(self, rule_id: str) -> str:
        """Short human citation for a rule: its section, or its id."""
        rule = self.rule(rule_id)
        return str(rule.get("section") or rule_id)

    def assertable(self, rule_id: str) -> bool:
        """primary/secondary may be asserted; background only 'subject to verification';
        judgement never goes into a draft as fact."""
        return self.status(rule_id) in {"primary", "secondary"}

    # --- playbook ----------------------------------------------------------------------------
    @property
    def tags(self) -> dict[str, dict[str, Any]]:
        return self.playbook["tags"]

    def tag(self, tag: str) -> dict[str, Any]:
        try:
            return self.tags[tag]
        except KeyError as error:
            raise KnowledgeError(f"unknown deduction tag {tag!r}") from error

    @property
    def defaults(self) -> dict[str, Any]:
        return self.playbook["meta"]["defaults"]

    # --- models ------------------------------------------------------------------------------
    def model(self, role: str) -> str:
        return str(self.models["models"][role])

    def model_options(self, role: str) -> dict[str, Any]:
        return dict(self.models.get("options", {}).get(role, {}))


def _hash_dir(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in {".yaml", ".md"}:
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def load_knowledge(root: Path) -> Knowledge:
    k = Knowledge(root=root)
    for path in sorted((root / "rules").glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        for rule_id, rule in data["rules"].items():
            if rule_id in k.rules:
                raise KnowledgeError(f"duplicate rule id {rule_id}")
            k.rules[rule_id] = rule
            k.rule_file[rule_id] = path.name
    k.playbook = yaml.safe_load((root / "playbooks" / "deductions.yaml").read_text(encoding="utf-8"))
    k.bill_packet = yaml.safe_load((root / "playbooks" / "bill_packet.yaml").read_text(encoding="utf-8"))
    k.extraction = yaml.safe_load((root / "extraction.yaml").read_text(encoding="utf-8"))
    k.models = yaml.safe_load((root / "sie_models.yaml").read_text(encoding="utf-8"))
    k.agents = yaml.safe_load((root / "agents.yaml").read_text(encoding="utf-8"))
    k.sources = yaml.safe_load((root / "sources.yaml").read_text(encoding="utf-8"))["sources"]
    k.labels = yaml.safe_load((root / "labels.yaml").read_text(encoding="utf-8"))
    k.version = _hash_dir(root)
    return k


@lru_cache
def get_knowledge() -> Knowledge:
    return load_knowledge(get_settings().knowledge_dir)


def brief(name: str) -> str:
    """A context brief (legal_brief, glossary, domain, landscape) as text for a system prompt."""
    path = get_settings().knowledge_dir / "context" / f"{name}.md"
    return path.read_text(encoding="utf-8")
