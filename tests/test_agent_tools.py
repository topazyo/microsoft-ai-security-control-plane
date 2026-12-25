"""Pin the tools the two model steps may use.

Both steps hold an API key and a token that can write. Their settings are
compared whole, so widening one is a visible change to this file and not a one-word edit.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ("source-watch.yml", "monthly-refresh.yml")

CLAUDE_ARGS = [
    '--allowedTools "Read,Grep,Glob"',
    '--allowedTools "Edit(/matrix/**),Edit(/crosswalk/**),Edit(/checklists/**),'
    'Edit(/CHANGELOG.md),Edit(/.github/watch-state/**)"',
    '--allowedTools "Bash(python3 scripts/validate_bot_pr.py *),'
    'Bash(python3 scripts/changelog_entry.py *)"',
    '--allowedTools "Bash(git switch -c refresh/*),Bash(git add *),'
    'Bash(git commit -m *),Bash(git push -u origin HEAD)"',
    '--allowedTools "Bash(gh pr create --draft *),Bash(gh issue create *)"',
    '--disallowedTools "WebFetch,WebSearch,Read(//proc/**)"',
]
# Any other input, such as `settings` or `allowed_tools`, could add permissions.
INPUTS = ["anthropic_api_key", "github_token", "claude_args", "prompt"]


def model_step(text: str) -> str:
    """Return the `with:` block of the step that runs the model."""
    match = re.search(
        r"^        uses: anthropics/claude-code-action@.*\n        with:\n((?:          .*\n|[ ]*\n)+)",
        text,
        flags=re.MULTILINE,
    )
    if match is None:
        raise AssertionError("no model step found")
    return match.group(1)


class AgentToolsTest(unittest.TestCase):
    def test_each_model_step_has_exactly_the_pinned_settings(self) -> None:
        for name in WORKFLOWS:
            with self.subTest(workflow=name):
                text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
                self.assertEqual(text.count("anthropics/"), 1)
                block = model_step(text)
                self.assertEqual(re.findall(r"^          ([\w-]+):", block, flags=re.MULTILINE), INPUTS)
                args = block.split("claude_args: >-\n", 1)[1].split("          prompt:", 1)[0]
                self.assertEqual([line.strip() for line in args.splitlines()], CLAUDE_ARGS)

    def test_nothing_else_grants_a_model_permissions(self) -> None:
        settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("permissions", settings)
        for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
            if path.name not in WORKFLOWS:
                with self.subTest(workflow=path.name):
                    self.assertNotIn("anthropics/", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
