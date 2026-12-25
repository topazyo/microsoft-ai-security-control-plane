"""Pin the tools the two model steps may use.

Both steps hold an API key and a token that can write. The lists are compared
whole, so widening one is a visible change to this file and not a one-word edit.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ("source-watch.yml", "monthly-refresh.yml")

ALLOWED = {
    "Read",
    "Grep",
    "Glob",
    "Edit(/matrix/**)",
    "Edit(/crosswalk/**)",
    "Edit(/checklists/**)",
    "Edit(/CHANGELOG.md)",
    "Edit(/.github/watch-state/**)",
    "Bash(python3 scripts/validate_bot_pr.py *)",
    "Bash(python3 scripts/changelog_entry.py *)",
    "Bash(git switch -c refresh/*)",
    "Bash(git add *)",
    "Bash(git commit -m *)",
    "Bash(git push -u origin HEAD)",
    "Bash(gh pr create --draft *)",
    "Bash(gh issue create *)",
}
DENIED = {"WebFetch", "WebSearch", "Read(//proc/**)"}


def tool_rules(text: str, flag: str) -> set[str]:
    """Return every rule passed with `flag` in a workflow's text."""
    values = re.findall(rf'^\s+--{flag} "([^"]*)"\s*$', text, flags=re.MULTILINE)
    return {rule.strip() for value in values for rule in value.split(",")}


class AgentToolsTest(unittest.TestCase):
    def test_each_model_step_has_exactly_the_pinned_tools(self) -> None:
        for name in WORKFLOWS:
            with self.subTest(workflow=name):
                text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
                self.assertEqual(text.count("claude_args:"), 1)
                self.assertEqual(tool_rules(text, "allowedTools"), ALLOWED)
                self.assertEqual(tool_rules(text, "disallowedTools"), DENIED)
                # A flag in any other form would escape the two checks above.
                self.assertEqual(len(re.findall(r"allowed-?tools", text, flags=re.IGNORECASE)), 6)

    def test_no_other_workflow_runs_a_model(self) -> None:
        for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
            if path.name not in WORKFLOWS:
                with self.subTest(workflow=path.name):
                    self.assertNotIn("claude_args", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
