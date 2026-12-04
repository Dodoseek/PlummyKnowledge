"""The audit log page names every action the backend records, in every interface language.

The frontend keeps its own list (``AUDIT_ACTIONS`` in ``features/audit/auditApi.ts``) for the action filter;
this test keeps it equal to ``AuditAction`` and every action translated (``auditAction.<code>``).
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "apps/backend/src/plummy/domain/audit.py"
FRONTEND = ROOT / "apps/frontend/src/features/audit/auditApi.ts"
LOCALES = ROOT / "apps/frontend/src/i18n/locales"


def backend_actions() -> set[str]:
    source = BACKEND.read_text(encoding="utf-8")
    body = source.split("class AuditAction(StrEnum):", 1)[1].split("\nclass ", 1)[0]
    return set(re.findall(r'^\s+[A-Z_]+ = "([a-z_.]+)"', body, re.MULTILINE))


def frontend_actions() -> list[str]:
    source = FRONTEND.read_text(encoding="utf-8")
    body = source.split("export const AUDIT_ACTIONS = [", 1)[1].split("] as const", 1)[0]
    return re.findall(r"'([a-z_.]+)'", body)


class AuditActionsTest(unittest.TestCase):
    def test_the_frontend_lists_every_backend_action_once(self) -> None:
        listed = frontend_actions()
        self.assertEqual(len(listed), len(set(listed)), "duplicate actions in AUDIT_ACTIONS")
        self.assertEqual(set(listed), backend_actions())

    def test_every_action_has_a_name_in_every_language(self) -> None:
        actions = backend_actions()
        self.assertTrue(actions)
        for catalog in sorted(LOCALES.glob("*.json")):
            messages = json.loads(catalog.read_text(encoding="utf-8"))
            missing = sorted(a for a in actions if f"auditAction.{a}" not in messages)
            self.assertEqual(missing, [], f"{catalog.name}: actions without a name")


if __name__ == "__main__":
    unittest.main()
