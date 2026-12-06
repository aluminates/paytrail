"""POD-to-Payment: a receivables agent for small Indian truck operators.

Layers (see docs/ARCHITECTURE.md):
  channel/ + orchestrator/   1. intake
  read/                      2. SIE small models read
  verify/ billing/ ...       3. Python checks and computes
  agents/                    4. Claude drafts (never sends)
  outbox/                    5. the owner approves; only the outbox sends
"""

__version__ = "0.1.0"
