#!/usr/bin/env python3
"""Tests for the deterministic gates in scripts/validate_bot_pr.py, and for the
published instructions that must match them.

Standard library only. Run with `python3 -m unittest discover -s tests`.

The two registry-coverage checks came first, and they answer questions the
watcher's own validation cannot, because they need the matrix as well as the
registry: does every row have a source at all, and do the counts
`docs/agent-cadence.md` asserts in prose still hold? Both failed silently before
— rows 12 and 13 were unwatched through a full release while the doc claimed
coverage of "every matrix row", and three of the doc's figures had drifted, one
of them by seven.

The rest of the file grew from the same principle applied to the other gates and
to the prose describing them: the exact-key column contract, the confidentiality
scan's scope, the `--bot` path allowlist, the escalation-direction gate, GitHub
Docs containment, the workflow path filters, the published suite size, and the
contributor-facing command lists. Several of those are not registry checks at
all; what they share is that each was a place where something could report a
pass over work it had not done, or a document could describe a rule the code no
longer had.
"""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import io
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_script(name: str):
    path = REPO_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - import plumbing
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


validate = load_script("validate_bot_pr")


class MatrixRowIdTests(unittest.TestCase):
    def test_row_ids_are_read_from_the_committed_matrix(self):
        rows = validate.matrix_row_ids(validate.MATRIX.read_text(encoding="utf-8"))
        self.assertEqual(rows, list(range(1, len(rows) + 1)))
        self.assertGreaterEqual(len(rows), 13)

    def test_a_table_that_cannot_be_parsed_yields_no_rows(self):
        """An unparseable table must yield nothing, so the check fails loudly.

        Returning [] here is what turns a broken table into a reported error in
        check_source_coverage rather than a vacuous pass over zero rows.
        """
        self.assertEqual(validate.matrix_row_ids("# not a matrix\n\nsome prose\n"), [])


class ClaimedRowTests(unittest.TestCase):
    def test_only_integers_are_read_as_matrix_rows(self):
        entries = [{"matrix_rows": [1, 2]}, {"matrix_rows": ["3"]}, {}]
        self.assertEqual(validate.claimed_rows(entries), {1, 2})

    def test_only_strings_are_read_as_crosswalk_rows(self):
        entries = [{"crosswalk_rows": ["NIST row"]}, {"crosswalk_rows": [7]}, {}]
        self.assertEqual(validate.claimed_crosswalk_rows(entries), {"NIST row"})


class ColumnContractTests(unittest.TestCase):
    """`matrix_table_rows` locates the table; `column_indexes` keys it exactly.

    The two use different rules on purpose, and that mismatch was a silent
    fail-open: renaming a header cell to "Last verified (UTC)" still finds
    every data row while resolving no index, so each check body was guarded
    out, every failure counter stayed 0, and the run printed "all 13 row(s)"
    for three checks that examined none. A check that could not run is an
    error, never a pass.
    """

    HEADER = "| # | Capability | Status | Primary source | Last verified |"
    DIVIDER = "|---|---|---|---|---|"
    ROW = "| 1 | Something | **GA** | https://learn.microsoft.com/x | 2026-09-01 |"

    def matrix(self, header: str) -> str:
        return "\n".join([header, self.DIVIDER, self.ROW, ""])

    def check_matrix_against(self, text: str) -> "validate.Findings":
        findings = validate.Findings()
        validate.check_matrix(findings, text=text)
        return findings

    def test_indexes_are_keyed_on_the_exact_header_text(self):
        indexes = validate.column_indexes(self.matrix(self.HEADER))
        self.assertEqual(indexes["Status"], 2)
        self.assertEqual(indexes["Last verified"], 4)

    def test_a_reworded_header_resolves_no_index(self):
        """The precondition for the fail-open, pinned so the fix has a reason."""
        reworded = self.HEADER.replace("Last verified", "Last verified (UTC)")
        indexes = validate.column_indexes(reworded)
        self.assertIsNone(indexes.get("Last verified"))

    def test_the_table_is_still_located_when_a_header_is_reworded(self):
        """Both halves of the mismatch, so neither can be 'fixed' in isolation."""
        reworded = self.HEADER.replace("Last verified", "Last verified (UTC)")
        self.assertEqual(len(validate.matrix_table_rows(self.matrix(reworded))), 1)

    def test_a_clean_matrix_passes_and_notes_what_it_checked(self):
        findings = self.check_matrix_against(self.matrix(self.HEADER))
        self.assertEqual(findings.errors, [])
        self.assertTrue(
            any("status labels: all 1 row(s)" in n for n in findings.notes), findings.notes
        )

    def test_a_reworded_column_is_an_error_not_a_silent_pass(self):
        reworded = self.HEADER.replace("Last verified", "Last verified (UTC)")
        findings = self.check_matrix_against(self.matrix(reworded))
        self.assertTrue(
            any("header column 'Last verified' not found" in e for e in findings.errors),
            findings.errors,
        )

    def test_a_reworded_column_emits_no_reassuring_note(self):
        """The defect was the note, not only the missing error."""
        reworded = self.HEADER.replace("Status", "Status (label)")
        findings = self.check_matrix_against(self.matrix(reworded))
        self.assertEqual([n for n in findings.notes if "status labels" in n], [])

    def test_a_missing_header_does_not_mask_the_other_checks(self):
        """One fault must not hide another.

        An early return here would mean a header rename plus a genuinely
        missing ISO date surface as a single error: the maintainer repairs the
        header, re-runs, and only then learns about the date. That is the same
        masking `orphan_claims` is reported above its own early return to avoid.
        """
        reworded = self.HEADER.replace("Status", "Status (label)")
        undated = self.ROW.replace("2026-09-01", "sometime")
        findings = self.check_matrix_against(
            "\n".join([reworded, self.DIVIDER, undated, ""])
        )
        self.assertTrue(
            any("header column 'Status' not found" in e for e in findings.errors),
            findings.errors,
        )
        self.assertTrue(
            any("no ISO date in 'Last verified'" in e for e in findings.errors),
            findings.errors,
        )

    def test_an_unresolved_column_is_reported_once_not_twice(self):
        """A missing header is one fault, not a header error plus a count error."""
        reworded = self.HEADER.replace("Status", "Status (label)")
        findings = self.check_matrix_against(self.matrix(reworded))
        self.assertEqual(
            [e for e in findings.errors if "have a 'Status' cell to check" in e], []
        )

    def test_the_checks_that_did_run_still_report(self):
        """A disabled check must not silence the ones that worked."""
        reworded = self.HEADER.replace("Status", "Status (label)")
        findings = self.check_matrix_against(self.matrix(reworded))
        self.assertTrue(
            any("last-verified dates: all 1 row(s)" in n for n in findings.notes),
            findings.notes,
        )

    def test_a_row_too_short_to_carry_a_column_is_reported(self):
        text = "\n".join([self.HEADER, self.DIVIDER, self.ROW, "| 2 | Short |", ""])
        findings = self.check_matrix_against(text)
        self.assertTrue(
            any("of 2 capability row(s) have a" in e for e in findings.errors), findings.errors
        )


class ConfidentialityScopeTests(unittest.TestCase):
    """The scan's own note must be scoped to what it read.

    check_confidentiality skips every file that is not `.md`/`.json`, so a
    pull request touching only `scripts/`, `tests/` or `.github/workflows/`
    scanned nothing and still reported "no tenant-shaped identifiers or
    out-of-scope content found" — an unscoped absence claim, which is the one
    thing this repository does not permit itself elsewhere.
    """

    def scan(self, files: list[str]) -> "validate.Findings":
        findings = validate.Findings()
        validate.check_confidentiality(files, findings)
        return findings

    def test_a_python_only_change_does_not_claim_a_clean_scan(self):
        findings = self.scan(["scripts/validate_bot_pr.py"])
        note = " ".join(findings.notes)
        self.assertIn("no changed file this check can read", note)
        self.assertNotIn("no tenant-shaped identifiers or out-of-scope content found", note)

    def test_the_tracked_agent_configuration_is_scanned(self):
        """`.claude/**` is in the workflow's path filters, so it must be read.

        A hooks-only pull request otherwise produced a green `Validate matrix`
        that had read nothing — a present-but-vacuous check, which reads as
        validation the same way an absent one reads as green.
        """
        findings = self.scan(
            [".claude/hooks/instructions-loaded-log.ps1", ".claude/agents/status-adjudicator.md"]
        )
        note = " ".join(findings.notes)
        self.assertIn("across 2 file(s)", note)
        self.assertIn(".claude/hooks/instructions-loaded-log.ps1", note)

    def test_a_workflow_change_is_scanned(self):
        findings = self.scan([".github/workflows/stale-guard.yml"])
        self.assertIn("across 1 file(s)", " ".join(findings.notes))

    def test_a_deleted_file_is_counted_rather_than_dropped(self):
        """Every changed file lands in exactly one bucket.

        A path that is scannable but no longer exists — a deletion, or the old
        side of a rename — used to fall through with no bookkeeping, so
        `scanned + skipped` silently understated the diff and the note could
        claim there was nothing to scan.
        """
        findings = self.scan(["docs/a-file-that-was-deleted.md"])
        note = " ".join(findings.notes)
        self.assertIn("no longer exist and were not read", note)
        self.assertIn("docs/a-file-that-was-deleted.md", note)

    def ipv4_hits(self, text: str) -> list[str]:
        pattern = dict(validate.CONFIDENTIALITY_PATTERNS)["IPv4 address"]
        return [
            m.group(0)
            for m in pattern.finditer(text)
            if not validate.looks_like_a_version(text, m.start())
        ]

    def test_a_real_address_is_still_reported(self):
        """Pin the positive case first: a filter that excludes everything is worse."""
        self.assertEqual(self.ipv4_hits("host at 192.168.0.1 today"), ["192.168.0.1"])

    def test_a_four_part_version_is_not_an_address(self):
        """Idiomatic in the two file types the scan was just widened to cover.

        The guard this replaces was dead code -- it re-tested the match against
        the shape that produced it -- so `ModuleVersion = '1.0.0.0'` in a
        tracked PowerShell hook would have been a hard confidentiality failure.
        """
        self.assertEqual(self.ipv4_hits("ModuleVersion = '1.0.0.0'"), [])
        self.assertEqual(self.ipv4_hits("ver 1.0.0.0"), [])

    def test_an_impossible_octet_is_not_an_address(self):
        self.assertEqual(self.ipv4_hits("build 999.1.2.3"), [])

    def test_a_v_initial_word_does_not_suppress_a_real_address(self):
        """The hole an earlier, wider form of this filter opened.

        It allowed 12 free characters after a bare `\\bv`, so any v-initial
        word within that window disabled the confidentiality check for the
        address after it -- and "VPN", "VM" and "via" are all idiomatic in this
        domain. A filter in a confidentiality gate that quietly widens is worse
        than no filter at all, so each of these is pinned.
        """
        for text, expected in (
            ("VPN gateway 10.0.0.1", "10.0.0.1"),
            ("the connector VM at 10.0.0.5", "10.0.0.5"),
            ("traffic via 10.1.2.3", "10.1.2.3"),
            ("value 10.2.3.4", "10.2.3.4"),
            ("vendor: 10.9.8.7", "10.9.8.7"),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.ipv4_hits(text), [expected])

    def test_only_an_adjacent_version_marker_suppresses(self):
        for text in ("version 1.0.0.0", "ver=1.0.0.0", "v1.0.0.0", "ModuleVersion = '1.0.0.0'"):
            with self.subTest(text=text):
                self.assertEqual(self.ipv4_hits(text), [])

    def test_the_committed_hooks_and_workflows_are_clean_under_the_widened_scan(self):
        """The widening must not redden the tree it was added for."""
        findings = self.scan(
            [
                ".claude/hooks/instructions-loaded-log.ps1",
                ".claude/hooks/postcompact-wrap-up.ps1",
                ".github/workflows/source-watch.yml",
                ".github/workflows/monthly-refresh.yml",
                ".github/workflows/stale-guard.yml",
                ".github/workflows/validate-matrix.yml",
            ]
        )
        self.assertEqual(findings.errors, [])

    def test_the_no_diff_fallback_reads_the_machine_written_state(self):
        """With no diff this list is the whole scan.

        `fingerprints.json` is machine-written and holds text taken verbatim
        from upstream pages, so it is the file most worth scanning — and on a
        push whose base ref resolves to the pushed commit, the fallback is all
        that runs.
        """
        findings = self.scan([])
        note = " ".join(findings.notes)
        self.assertIn(".github/watch-state/fingerprints.json", note)
        self.assertIn(".github/watch-state/sources.json", note)

    def test_a_markdown_change_names_the_files_it_read(self):
        findings = self.scan(["docs/agent-cadence.md"])
        note = " ".join(findings.notes)
        self.assertIn("across 1 file(s)", note)
        self.assertIn("docs/agent-cadence.md", note)

    def test_skipped_changed_files_are_named_rather_than_ignored(self):
        findings = self.scan(["docs/agent-cadence.md", "scripts/stale_guard.py"])
        note = " ".join(findings.notes)
        self.assertIn("outside this check", note)
        self.assertIn("scripts/stale_guard.py", note)


class PathAllowlistTests(unittest.TestCase):
    """In --bot mode the allowlist is the gate, so an empty diff is a failure.

    The bot workflows diff `origin/<ref>...HEAD`, which sees committed work
    only, so an adjudicator whose edits were still uncommitted cleared the one
    check that confines it to its allowed paths.
    """

    def check(self, files: list[str], bot: bool) -> "validate.Findings":
        findings = validate.Findings()
        validate.check_paths(files, findings, bot=bot)
        return findings

    def test_an_empty_diff_with_uncommitted_work_is_an_error_in_bot_mode(self):
        """The dangerous case: edits the diff cannot see.

        `check_escalation_direction` reads the working tree for its "after"
        state while the allowlist reads the committed diff, so uncommitted
        edits are judged by the label gate and skipped by the allowlist.
        """
        original = validate.uncommitted_governed_changes
        validate.uncommitted_governed_changes = lambda: " M matrix/capability-status-matrix.md"
        try:
            findings = self.check([], bot=True)
        finally:
            validate.uncommitted_governed_changes = original
        self.assertTrue(
            any("the allowlist did not run over them" in e for e in findings.errors),
            findings.errors,
        )
        self.assertTrue(
            any("matrix/capability-status-matrix.md" in e for e in findings.errors),
            findings.errors,
        )

    def test_an_empty_diff_with_no_governed_changes_is_not_an_error_in_bot_mode(self):
        """Writing nothing is often the correct automated outcome.

        The adjudicator's permission table requires an issue and never a pull
        request for a move out of "Requires further validation", so failing an
        empty diff would manufacture a red daily run on exactly the path
        operators most need to trust.
        """
        original = validate.uncommitted_governed_changes
        validate.uncommitted_governed_changes = lambda: ""
        try:
            findings = self.check([], bot=True)
        finally:
            validate.uncommitted_governed_changes = original
        self.assertEqual(findings.errors, [])
        self.assertTrue(
            any("no automated change was committed" in n for n in findings.notes),
            findings.notes,
        )

    def test_an_uninspectable_tree_is_not_reported_as_clean(self):
        """"Clean" and "could not look" must not be the same answer.

        A failing `git status` is exactly the case where uncommitted edits are
        invisible to both the diff and this probe -- the situation the check
        exists to catch -- so answering with a reassuring note would assert a
        state nobody observed.
        """
        original = validate.uncommitted_governed_changes
        validate.uncommitted_governed_changes = lambda: None
        try:
            findings = self.check([], bot=True)
        finally:
            validate.uncommitted_governed_changes = original
        self.assertTrue(
            any("could not be inspected" in e for e in findings.errors), findings.errors
        )
        self.assertEqual(findings.notes, [])

    def test_the_dirtiness_probe_is_scoped_to_governed_paths(self):
        """Unscoped, it was dirty on every single automated run.

        `git status --porcelain` reports untracked files, and both bot
        workflows leave an untracked `evidence/` directory inside the checkout.
        An unscoped probe therefore failed the exact correct-outcome path the
        check exists to keep green. This asserts the pathspec is really passed,
        against the real subprocess call rather than a stand-in.
        """
        seen = {}

        def fake_run(command, **kwargs):
            seen["command"] = command

            class Result:
                stdout = ""

            return Result()

        original = validate.subprocess.run
        validate.subprocess.run = fake_run
        try:
            validate.uncommitted_governed_changes()
        finally:
            validate.subprocess.run = original
        self.assertIn("--", seen["command"])
        for governed in validate.GOVERNED_PATHS:
            with self.subTest(path=governed):
                self.assertIn(governed, seen["command"])

    def test_the_governed_paths_match_the_allowlist(self):
        """The pathspec and PATH_ALLOWLIST must describe the same content.

        If they drift, the probe either misses an edit the allowlist governs or
        trips on one it does not.
        """
        # The allowlist is extension-specific -- `.github/watch-state` admits
        # `.json` only, the content directories `.md` -- so the probe uses the
        # extension each path actually carries.
        suffixes = {".github/watch-state": ".json"}
        for governed in validate.GOVERNED_PATHS:
            if governed.endswith(".md"):
                probe = governed
            else:
                probe = f"{governed}/x{suffixes.get(governed, '.md')}"
            with self.subTest(path=probe):
                self.assertTrue(
                    any(p.match(probe) for p in validate.PATH_ALLOWLIST),
                    f"{probe} is in GOVERNED_PATHS but not PATH_ALLOWLIST",
                )

    def test_the_evidence_bundle_is_ignored_rather_than_merely_unscoped(self):
        """Belt and braces: the artifact must not be committable either.

        Scoping the probe stops it failing the run; gitignoring the bundle
        stops an adjudicator's `git add -A` committing upstream page text to a
        path outside the allowlist.
        """
        ignored = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("evidence/", ignored)

    def test_an_empty_diff_is_only_a_note_for_a_human(self):
        findings = self.check([], bot=False)
        self.assertEqual(findings.errors, [])
        self.assertTrue(
            any("no changed files to check" in n for n in findings.notes), findings.notes
        )

    def test_a_path_outside_the_allowlist_is_an_error_in_bot_mode(self):
        findings = self.check(["scripts/watch_sources.py"], bot=True)
        self.assertTrue(
            any("outside the paths an automated change may modify" in e for e in findings.errors),
            findings.errors,
        )

    def test_a_path_outside_the_allowlist_is_reported_not_enforced_for_a_human(self):
        findings = self.check(["scripts/watch_sources.py"], bot=False)
        self.assertEqual(findings.errors, [])
        self.assertTrue(
            any("human change - not enforced" in n for n in findings.notes), findings.notes
        )


class CrosswalkRowNameTests(unittest.TestCase):
    """The authoritative list of cross-walk row names, derived not assumed.

    `crosswalk_rows` values are free strings, so before this there was nothing
    to check them against. They are not arbitrary: each is the framework's own
    name in the "Framework versions cited" table of
    crosswalk/framework-crosswalk.md plus a fixed suffix -- the same first
    column scripts/stale_guard.py already treats as that table's row
    identifier, which is why the two scripts now agree on what a cross-walk
    row is called.
    """

    EXPECTED = {
        "OWASP Top 10 for LLM Applications framework-versions row",
        "MITRE ATLAS framework-versions row",
        "NIST AI 600-1 framework-versions row",
        "CSA AI Controls Matrix (AICM) framework-versions row",
    }

    def names(self) -> set[str]:
        return validate.crosswalk_row_names(validate.CROSSWALK.read_text(encoding="utf-8"))

    def test_names_are_derived_from_the_committed_crosswalk(self):
        """Subset, not equality: adding a framework row is legitimate and
        unclaimed cross-walk rows are deliberately allowed. Deleting,
        renaming, or mis-parsing any of these four still fails, which is the
        property the parser needs pinned."""
        self.assertLessEqual(self.EXPECTED, self.names())

    def test_every_registered_crosswalk_claim_is_one_of_them(self):
        registry = validate.load_registry(validate.Findings())
        claimed = validate.claimed_crosswalk_rows(
            registry["sources"] + registry["human_only_sources"]
        )
        self.assertEqual(claimed - self.names(), set())

    def test_an_unparseable_table_yields_no_names(self):
        """Empty must become a loud error upstream, not 'nothing to check'."""
        self.assertEqual(validate.crosswalk_row_names("# no table here\n\nprose\n"), set())

    def test_the_item_level_crosswalk_table_is_not_mistaken_for_it(self):
        """Only the framework-versions table may define these names."""
        text = (
            "| Microsoft control (matrix row) | OWASP LLM 2026 item | Notes (synthesis) |\n"
            "|---|---|---|\n"
            "| Row 1 - something | LLM02:2026 | prose |\n"
        )
        self.assertEqual(validate.crosswalk_row_names(text), set())

    def test_a_blank_line_inside_the_table_does_not_truncate_it(self):
        """The two parsers must agree on what a cross-walk row is called.

        `stale_guard.parse_table_dates` skips blank lines inside a table. This
        one used to stop at the first, so a stray line after the first data row
        left it seeing one name while the guard still saw four -- and three
        legitimate registry entries would have been reported as claiming
        cross-walk rows that do not exist, blaming the registry for a stray line
        in a markdown file.
        """
        text = (
            "| Framework | Version / edition cited | Primary source | Last verified |\n"
            "|---|---|---|---|\n"
            "| First Framework | v1 | url | 2026-01-01 |\n"
            "\n"
            "| Second Framework | v2 | url | 2026-01-02 |\n"
        )
        self.assertEqual(
            validate.crosswalk_row_names(text),
            {
                "First Framework framework-versions row",
                "Second Framework framework-versions row",
            },
        )

    def test_a_second_table_under_the_same_heading_is_not_absorbed(self):
        """Skipping blank lines must not let a following table in.

        Markdown separates adjacent tables with a blank line -- exactly the
        construct that no longer ends the scan -- so without a width check the
        second table's rows, and its `|---|---|` separator, would become valid
        `crosswalk_rows` values that `stale_guard` never tracks.
        """
        text = (
            "| Framework | Version / edition cited | Primary source | Last verified |\n"
            "|---|---|---|---|\n"
            "| Real Framework | v1 | url | 2026-01-01 |\n"
            "\n"
            "| Other column | Second |\n"
            "|---|---|\n"
            "| Not A Framework | x |\n"
        )
        self.assertEqual(
            validate.crosswalk_row_names(text), {"Real Framework framework-versions row"}
        )

    def test_a_separator_row_never_becomes_a_name(self):
        text = (
            "| Framework | Version / edition cited | Primary source | Last verified |\n"
            "|---|---|---|---|\n"
            "| Real Framework | v1 | url | 2026-01-01 |\n"
            "\n"
            "|---|---|---|---|\n"
        )
        self.assertNotIn("--- framework-versions row", validate.crosswalk_row_names(text))

    def test_the_two_parsers_agree_on_the_committed_crosswalk(self):
        """Asserted against the real file, both directions, no hard-coded list."""
        guard = load_script("stale_guard")
        text = validate.CROSSWALK.read_text(encoding="utf-8")
        from_guard = {
            identifier + validate.CROSSWALK_ROW_SUFFIX
            for identifier, _ in guard.parse_table_dates(text, "Last verified")
        }
        self.assertEqual(from_guard, validate.crosswalk_row_names(text))

    def test_parsing_stops_at_the_end_of_the_table(self):
        text = (
            "| Framework | Version / edition cited | Primary source | Last verified |\n"
            "|---|---|---|---|\n"
            "| Some Framework | v1 | url | 2026-01-01 |\n"
            "\n"
            "> A blockquote that is not a framework.\n"
        )
        self.assertEqual(
            validate.crosswalk_row_names(text), {"Some Framework framework-versions row"}
        )


class OrphanClaimTests(unittest.TestCase):
    """The converse of the coverage check: a claim that points at nothing.

    `check_source_coverage` asked only "is every matrix row claimed?", so
    `"matrix_rows": [99]` on a thirteen-row matrix passed every gate and both
    scripts exited 0. Every consumer of the claimed sets filters by the matrix,
    so a matrix orphan changed no output at all; a cross-walk orphan is
    filtered by nothing and inflates a published count.

    These are the break tests. The orphan registry is injected as a dict
    through check_source_coverage's `registry` parameter -- the matrix and the
    cross-walk are still read from the committed files -- because the defect is
    a registry state this repository must never be in, so it cannot be
    exercised against the tree as committed.
    """

    def registry(
        self,
        extra_matrix=(),
        extra_crosswalk=(),
        drop_row=None,
        human_matrix=(),
        human_crosswalk=(),
    ):
        rows = validate.matrix_row_ids(validate.MATRIX.read_text(encoding="utf-8"))
        claimed = [r for r in rows if r != drop_row]
        return {
            "sources": [
                {
                    "id": "watched",
                    "matrix_rows": claimed + list(extra_matrix),
                    "crosswalk_rows": list(extra_crosswalk),
                }
            ],
            "human_only_sources": [
                {
                    "id": "human-only",
                    "matrix_rows": list(human_matrix),
                    "crosswalk_rows": list(human_crosswalk),
                }
            ],
        }

    def coverage(self, registry) -> "validate.Findings":
        findings = validate.Findings()
        validate.check_source_coverage(findings, registry=registry)
        return findings

    def test_a_clean_registry_still_passes(self):
        """A gate that cannot pass is a tripwire; pin the negative case first."""
        findings = self.coverage(
            self.registry(extra_crosswalk=["MITRE ATLAS framework-versions row"])
        )
        self.assertEqual(findings.errors, [])

    def test_a_claim_on_a_matrix_row_that_does_not_exist_is_an_error(self):
        findings = self.coverage(self.registry(extra_matrix=[99]))
        self.assertTrue(
            any("entry 'watched' (sources) claims matrix row 99" in e for e in findings.errors),
            findings.errors,
        )

    def test_a_human_only_entry_is_checked_too(self):
        """Both arrays, or the array that backs the residue is the unchecked one."""
        findings = self.coverage(self.registry(human_matrix=[99]))
        self.assertTrue(
            any(
                "entry 'human-only' (human_only_sources) claims matrix row 99" in e
                for e in findings.errors
            ),
            findings.errors,
        )

    def test_a_claim_on_a_crosswalk_row_that_does_not_exist_is_an_error(self):
        findings = self.coverage(
            self.registry(human_crosswalk=["Imaginary Framework framework-versions row"])
        )
        self.assertTrue(
            any(
                "claims cross-walk row 'Imaginary Framework framework-versions row'" in e
                for e in findings.errors
            ),
            findings.errors,
        )

    def test_a_typo_of_an_existing_crosswalk_name_is_caught(self):
        """The quietest case, and the one that passed before this check.

        A typo of an existing human-only name keeps the residue set's
        cardinality, so the derived 'N of the dated items' count stays 4 and
        check_doc_counts stays green while the registry names a row that does
        not exist.
        """
        findings = self.coverage(
            self.registry(human_crosswalk=["NIST AI 600-01 framework-versions row"])
        )
        self.assertTrue(
            any("NIST AI 600-01 framework-versions row" in e for e in findings.errors),
            findings.errors,
        )

    def test_an_orphan_is_reported_alongside_a_genuine_gap(self):
        """Ordering: `if uncovered: return` must not mask the orphan.

        Renumbering a row is the likeliest way to create an orphan and it
        creates both faults in one edit, so if the orphan check sat below that
        early return the masking case would be the common case -- the
        maintainer would close the visible gap and leave the stale claim.
        """
        rows = validate.matrix_row_ids(validate.MATRIX.read_text(encoding="utf-8"))
        last = rows[-1]
        findings = self.coverage(self.registry(extra_matrix=[99], drop_row=last))
        self.assertTrue(
            any(f"matrix row {last} is claimed by no entry" in e for e in findings.errors),
            findings.errors,
        )
        self.assertTrue(
            any("claims matrix row 99" in e for e in findings.errors), findings.errors
        )

    def test_an_error_suppresses_the_coverage_notes(self):
        """No reassuring note beside a failure.

        The residue note is a set difference with no authoritative filter of
        its own, so an orphan cross-walk claim would make the note assert a
        dated item that does not exist.
        """
        findings = self.coverage(self.registry(extra_matrix=[99]))
        self.assertEqual(findings.notes, [])

    def test_an_unreadable_crosswalk_fails_rather_than_skips(self):
        """A parse failure must not degrade to a vacuous pass."""
        original = validate.CROSSWALK
        validate.CROSSWALK = validate.REPO_ROOT / "crosswalk" / "does-not-exist.md"
        try:
            findings = self.coverage(self.registry())
        finally:
            validate.CROSSWALK = original
        self.assertTrue(any("not found" in e for e in findings.errors), findings.errors)


class LiveRepositoryTests(unittest.TestCase):
    """The committed repository must pass both checks.

    Written against the real files deliberately: these two checks exist to catch
    drift between three files that are edited separately, and a test on fixtures
    only would not notice that drift.
    """

    def run_check(self, check) -> validate.Findings:
        findings = validate.Findings()
        check(findings)
        return findings

    def test_every_matrix_row_is_claimed_by_a_registry_entry(self):
        findings = self.run_check(validate.check_source_coverage)
        self.assertEqual(findings.errors, [])

    def test_the_human_only_residue_is_reported_on_every_run(self):
        """The invariant needed to read stale_guard output correctly."""
        findings = self.run_check(validate.check_source_coverage)
        residue = [n for n in findings.notes if "human-only sources" in n]
        self.assertEqual(len(residue), 1)
        self.assertIn("[12, 13]", residue[0])
        self.assertIn("can never be advanced by an agent run", residue[0])

    def test_the_documented_counts_match_the_repository(self):
        findings = self.run_check(validate.check_doc_counts)
        self.assertEqual(findings.errors, [])

    def test_every_documented_count_claim_is_present_in_the_doc(self):
        """A removed sentence must fail, not silently disable the check."""
        doc = validate.CADENCE_DOC.read_text(encoding="utf-8")
        for name, pattern in validate.DOC_COUNT_CLAIMS:
            with self.subTest(claim=name):
                self.assertTrue(pattern.search(doc), f"no '{name}' claim in the checked form")


class DocumentedTestCommandTests(unittest.TestCase):
    """The command `docs/agent-cadence.md` publishes must be the one CI runs.

    It was not. The doc shipped `python3 -m unittest discover -s tests -t .`,
    which fails with `ImportError: Start directory is not importable` because
    `tests/` has no `__init__.py`, while the workflow ran the working form — so
    CI stayed green and only the human following the documentation hit the
    error. Same failure class as the drifted counts above: an instruction
    nobody executes is not checked by being written down.
    """

    WORKFLOW = REPO_ROOT / ".github" / "workflows" / "validate-matrix.yml"
    COMMAND = re.compile(r"python3? -m unittest discover[^\n#]*")

    def documented_command(self) -> str:
        found = self.COMMAND.findall(validate.CADENCE_DOC.read_text(encoding="utf-8"))
        self.assertEqual(len(found), 1, "expected exactly one published unittest command")
        return " ".join(found[0].split())

    def workflow_command(self) -> str:
        found = self.COMMAND.findall(self.WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(len(found), 1, "expected exactly one unittest command in the workflow")
        return " ".join(found[0].split())

    def test_the_documented_command_matches_the_one_ci_runs(self):
        """Equal apart from -v, which is a CI log-verbosity choice, not a flag."""
        self.assertEqual(
            self.documented_command(),
            self.workflow_command().replace(" -v", ""),
        )

    def test_the_documented_command_does_not_use_an_unimportable_top_level(self):
        """`-t .` is the exact spelling that shipped broken. Pin it."""
        self.assertNotIn("-t .", self.documented_command())


class EscalationDirectionTests(unittest.TestCase):
    """The repository's hardest control, and both of its fail-open doors.

    A row may never be moved out of "Requires further validation" by an
    automated run. The column-resolution door was closed earlier in this branch;
    the row-lookup door was still open. `new.get(row_id, [])` returned an empty
    list for a row that could not be found, `if new_labels and ...`
    short-circuited, and the run printed "no row moved out of 'Requires further
    validation'" over a comparison it never made -- so renaming the identifier
    was enough to escape the check, and `matrix_row_ids` strips non-digits, so
    `5` -> `5a` left `check_source_coverage` clean as well.
    """

    HEADER = "| # | Capability | Status | Primary source | Last verified |"
    DIVIDER = "|---|---|---|---|---|"

    def matrix(self, identifier: str, status: str) -> str:
        row = f"| {identifier} | Thing | {status} | https://learn.microsoft.com/x | 2026-09-01 |"
        return "\n".join([self.HEADER, self.DIVIDER, row, ""])

    def check(self, before: str, after: str, bot: bool = True) -> "validate.Findings":
        findings = validate.Findings()
        validate.check_escalation_direction(
            "base", findings, bot, before_text=before, after_text=after
        )
        return findings

    def test_an_unchanged_row_passes(self):
        text = self.matrix("5", "**Requires further validation**")
        findings = self.check(text, text)
        self.assertEqual(findings.errors, [])
        self.assertTrue(
            any("no row moved out" in n for n in findings.notes), findings.notes
        )

    def test_a_direct_transition_is_caught(self):
        findings = self.check(
            self.matrix("5", "**Requires further validation**"), self.matrix("5", "**GA**")
        )
        self.assertTrue(
            any("was moved out of 'Requires further validation'" in e for e in findings.errors),
            findings.errors,
        )

    def test_renaming_the_identifier_does_not_escape_the_check(self):
        """The fail-open: `5` -> `5a` used to be a silent pass."""
        findings = self.check(
            self.matrix("5", "**Requires further validation**"), self.matrix("5a", "**GA**")
        )
        self.assertTrue(
            any("no row with that identifier exists" in e for e in findings.errors),
            findings.errors,
        )

    def test_deleting_the_row_does_not_escape_the_check(self):
        findings = self.check(
            self.matrix("5", "**Requires further validation**"),
            "\n".join([self.HEADER, self.DIVIDER, ""]),
        )
        self.assertTrue(
            any("no row with that identifier exists" in e for e in findings.errors),
            findings.errors,
        )

    def test_an_unreadable_status_cell_does_not_escape_the_check(self):
        findings = self.check(
            self.matrix("5", "**Requires further validation**"), self.matrix("5", "")
        )
        self.assertTrue(
            any("yields no legend label" in e for e in findings.errors), findings.errors
        )

    def test_no_reassuring_note_beside_any_of_them(self):
        for after in (
            self.matrix("5a", "**GA**"),
            self.matrix("5", ""),
            "\n".join([self.HEADER, self.DIVIDER, ""]),
        ):
            with self.subTest(after=after[:40]):
                findings = self.check(self.matrix("5", "**Requires further validation**"), after)
                self.assertEqual(
                    [n for n in findings.notes if "no row moved out" in n], []
                )

    def test_a_human_gets_a_note_rather_than_a_hard_failure(self):
        """Only an automated run is blocked; a human may have done the work."""
        findings = self.check(
            self.matrix("5", "**Requires further validation**"),
            self.matrix("5", "**GA**"),
            bot=False,
        )
        self.assertEqual(findings.errors, [])
        self.assertTrue(
            any("Reviewer must confirm" in n for n in findings.notes), findings.notes
        )


class HumanOnlyContainmentTests(unittest.TestCase):
    """GitHub Docs may be cited, but never watched.

    CONTRIBUTING.md and the new-row-proposal template both publish this to
    contributors as a guarantee -- "registered under `human_only_sources` in
    `.github/watch-state/sources.json`, never under `sources`" -- while nothing
    enforced it. Per the registry's own
    reason the page is "perfectly fetchable, and that is exactly why the rule
    matters": the containment is what keeps GitHub Docs page content away from
    the model tier.

    Scoped to GitHub Docs deliberately, matching the docstring on the check
    itself. The watched array is not Learn-only -- one entry fetches MITRE's
    ATLAS data from `raw.githubusercontent.com`, one the OWASP GenAI site and one
    the public Microsoft 365 Roadmap -- so "non-Learn content" claims a containment
    this check does not provide.
    """

    def check(self, registry: dict) -> "validate.Findings":
        findings = validate.Findings()
        validate.check_human_only_containment(findings, registry=registry)
        return findings

    def test_the_committed_registry_passes(self):
        findings = validate.Findings()
        validate.check_human_only_containment(findings)
        self.assertEqual(findings.errors, [])

    def test_a_github_docs_url_in_the_watched_array_is_an_error(self):
        findings = self.check(
            {
                "sources": [
                    {"id": "sneaky", "url": "https://docs.github.com/en/copilot/x"}
                ],
                "human_only_sources": [],
            }
        )
        self.assertTrue(
            any("is a docs.github.com source in the watched" in e for e in findings.errors),
            findings.errors,
        )

    def test_a_github_docs_cite_url_is_caught_too(self):
        """A watched entry can carry a fetch URL and a different citation URL."""
        findings = self.check(
            {
                "sources": [
                    {
                        "id": "sneaky",
                        "url": "https://raw.githubusercontent.com/x/y",
                        "cite_url": "https://docs.github.com/en/copilot/x",
                    }
                ],
                "human_only_sources": [],
            }
        )
        self.assertTrue(any("cite_url" in e for e in findings.errors), findings.errors)

    def test_a_human_only_github_docs_source_is_fine(self):
        """The permitted placement must not be reported."""
        findings = self.check(
            {
                "sources": [],
                "human_only_sources": [
                    {"id": "gh", "cite_url": "https://docs.github.com/en/copilot/x"}
                ],
            }
        )
        self.assertEqual(findings.errors, [])

    def test_the_citation_allowlist_and_the_gate_share_one_pattern(self):
        """Or the condition could drift away from the admission it qualifies."""
        self.assertIn(validate.GITHUB_DOCS_HOST, validate.ALLOWED_SOURCE_HOSTS)

    def test_the_error_message_states_the_scope_the_check_enforces(self):
        """The message a maintainer reads must not claim more than the gate does.

        This check inspects `sources` entries for `docs.github.com` and nothing
        else, so "GitHub Docs page content" is the containment it provides. The
        message said "non-Learn page content", which is a strictly larger claim
        and a false one -- the watched array fetches from
        `raw.githubusercontent.com`, the OWASP GenAI site and the Roadmap API,
        none of them Learn and none of them stopped by this gate.
        """
        findings = self.check(
            {
                "sources": [
                    {"id": "sneaky", "url": "https://docs.github.com/en/copilot/x"}
                ],
                "human_only_sources": [],
            }
        )
        message = "\n".join(findings.errors)
        self.assertIn("GitHub Docs page content reaches the model tier", message)
        self.assertNotIn("non-Learn", message)

    # Scanned surfaces: the gate's own message, the workflow that pastes this
    # reasoning into every staleness issue, and this file. `.claude/plans/` is
    # untracked and deliberately out of scope.
    CONTAINMENT_SURFACES = (
        REPO_ROOT / "scripts" / "validate_bot_pr.py",
        REPO_ROOT / "tests" / "test_validate_bot_pr.py",
        REPO_ROOT / ".github" / "workflows" / "stale-guard.yml",
        REPO_ROOT / "README.md",
        REPO_ROOT / "docs" / "agent-cadence.md",
        REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "new-row-proposal.md",
    )

    # Matched on adjacency, not co-occurrence. `[^.]` stops the match at a
    # sentence end while still crossing newlines, because the workflow builds
    # this sentence from two consecutive `echo` lines -- a line-scoped pattern
    # saw neither half and would have passed vacuously. The two legitimate uses
    # name the rejected phrase only in order to reject it, and each closes its
    # sentence before naming the tier, so neither trips this.
    OVERSTATED_CONTAINMENT = re.compile(r"non-Learn[^.]{0,200}?model tier", re.IGNORECASE)

    def test_no_published_surface_overstates_what_the_containment_covers(self):
        """The replaced wording, pinned so it cannot come back.

        The check's own docstring already said it is "Scoped to GitHub Docs, not
        to 'non-Learn content'" while the error message it emitted three lines
        below claimed exactly that -- so the code documented the right scope and
        published the wrong one. The same sentence was pasted into every
        staleness issue by `stale-guard.yml`.
        """
        for path in self.CONTAINMENT_SURFACES:
            with self.subTest(document=path.name):
                found = self.OVERSTATED_CONTAINMENT.search(
                    path.read_text(encoding="utf-8")
                )
                self.assertIsNone(
                    found,
                    f"{path.name} claims the containment covers non-Learn content: "
                    f"{found.group(0) if found else ''!r}",
                )

    def test_the_guard_matches_the_wording_it_was_written_to_catch(self):
        """A detector that matches nothing passes over everything.

        The exact string that shipped, including the two-line `echo` form the
        workflow used, so this guard is known to be load-bearing rather than
        vacuous.
        """
        # Assembled at runtime rather than written out. This file is itself one
        # of the scanned surfaces, so a literal fixture would be caught by the
        # very guard it exists to exercise -- which is exactly what happened on
        # the first run, along with the comment written to explain the pattern.
        banned = "non-" + "Learn"
        shipped_inline = (
            f"so no automated run fetches it and no {banned} page content "
            "reaches the model tier. Move the entry."
        )
        shipped_across_echoes = (
            f'echo "path **by design**, so that no {banned} page content reaches"\n'
            'echo "the model tier. In every case their staleness means a human is"'
        )
        for sample in (shipped_inline, shipped_across_echoes):
            with self.subTest(sample=sample[:40]):
                self.assertIsNotNone(self.OVERSTATED_CONTAINMENT.search(sample))


class StatedRationaleTests(unittest.TestCase):
    """A stated rationale is a claim, and this repository keeps publishing false ones.

    Three instances now, the same shape every time, and not one of them
    reachable by testing the code:

    1. `relevance_filter`'s page-level justification, which explained the rule
       by the page-wide banner it was keeping in scope while a chrome heading
       owned that banner and the rule reached breadcrumbs (retracted, 2026-09).
    2. `check_human_only_containment`'s error message, which claimed a scope
       its own docstring three lines above correctly denied (`HumanOnlyContainmentTests`).
    3. `uncommitted_governed_changes`' docstring, which justified scoping the
       probe to `GOVERNED_PATHS` by observing that the workflows' evidence
       directory was not ignored -- when the commit that added the sentence
       added the ignore rule for it.

    The code was right all three times; only the explanation was wrong, and an
    explanation is exactly what an assertion about behaviour cannot reach. So
    it is pinned the way a quote is: the retracted sentence may not come back,
    and the replacement's supporting fact is re-derived from git rather than
    transcribed. The general lesson is in the docstring being guarded here --
    prefer a rationale that rests on the design over one that rests on an
    observation about the environment, because the second expires.
    """

    # This file is scanned too, which is why the banned phrase is never written
    # out as a literal anywhere below.
    SCANNED = (
        REPO_ROOT / "scripts" / "validate_bot_pr.py",
        REPO_ROOT / "scripts" / "watch_sources.py",
        REPO_ROOT / "scripts" / "stale_guard.py",
        REPO_ROOT / "tests" / "test_validate_bot_pr.py",
        REPO_ROOT / "docs" / "agent-cadence.md",
        REPO_ROOT / "CONTRIBUTING.md",
    )

    # Naming a retracted claim in order to retract it is the one legitimate
    # use, and the same allowance `ContributorInstructionTests` makes with
    # "used to say". Kept to three unambiguous markers: anything vaguer would
    # let a fresh false rationale sit next to an innocent "no longer" and pass.
    RETRACTION_CUES = ("used to say", "earlier version", "was false")
    CUE_WINDOW = 400

    @staticmethod
    def unignored_bundle_claim() -> "re.Pattern[str]":
        """Assembled at runtime, because this file is one of the scanned surfaces.

        PR #38's guard learned this on its first run: a literal fixture written
        to exercise a surface scanner is itself a surface, and the scanner
        correctly fired on the comment explaining it.

        Matched on adjacency rather than co-occurrence, bounded by a *paragraph*
        rather than by a sentence. The first draft of this pattern borrowed
        `[^.]` from `OVERSTATED_CONTAINMENT` above and was vacuous: the shipped
        sentence names `evidence/evidence.json`, and that filename's own dot
        stopped the match dead. The positive control below is the only reason
        that was caught, which is the argument for having one.

        The negative lookahead is what replaces it -- the artifact and the claim
        about it have to be in the same paragraph -- and it still crosses
        newlines, because the claim shipped inside a wrapped docstring where a
        line-scoped pattern would have seen neither half.

        Every gap inside the claim is `\\s+` for the same reason, found the same
        way: the first attempt spelled "neither of which is" as a literal, which
        held only because the shipped line happened not to wrap there. Re-wrap
        the paragraph by one word and the detector goes silent while the claim
        stays on the page.
        """
        ignored = "git" + "ignored"
        return re.compile(
            r"evidence(?:(?!\n\s*\n)[\s\S]){0,200}?"
            r"(?:neither\s+of\s+which\s+is|is\s+not|are\s+not|never)\s+" + ignored,
            re.IGNORECASE,
        )

    def test_no_scanned_file_claims_an_evidence_bundle_escapes_the_ignore_rules(self):
        pattern = self.unignored_bundle_claim()
        for path in self.SCANNED:
            with self.subTest(document=path.name):
                text = path.read_text(encoding="utf-8")
                for match in pattern.finditer(text):
                    preceding = text[max(0, match.start() - self.CUE_WINDOW) : match.start()]
                    if any(cue in preceding.lower() for cue in self.RETRACTION_CUES):
                        continue
                    self.fail(
                        f"{path.name} asserts that an evidence bundle is not ignored, "
                        f"with no retraction marker near it: {match.group(0)!r}"
                    )

    def test_the_guard_matches_the_wording_it_was_written_to_catch(self):
        """A detector that matches nothing passes over everything.

        Both the spelling that shipped and the same sentence re-wrapped, since
        a docstring's line breaks move whenever anyone edits the paragraph
        around it.
        """
        ignored = "git" + "ignored"
        as_shipped = (
            "An\n    unscoped `git status --porcelain` reports untracked files "
            "too, and both bot\n    workflows leave an untracked `evidence/` "
            "directory inside the checkout --\n    `--evidence-out "
            "evidence/evidence.json` in the monthly refresh, and the\n    "
            "downloaded artifact in the source watch -- neither of which is "
            f"{ignored}."
        )
        rewrapped = (
            "both bot workflows leave an untracked evidence directory "
            f'"neither of which\n    is {ignored}", so the unscoped form was '
            "dirty on every single run."
        )
        for sample in (as_shipped, rewrapped):
            with self.subTest(sample=sample[-48:]):
                self.assertIsNotNone(self.unignored_bundle_claim().search(sample))

    def test_the_retraction_allowance_does_not_swallow_a_fresh_claim(self):
        """The escape hatch must not be a hole.

        Same sentence, same claim, no retraction marker in front of it: the
        guard has to still fire, or the allowance would have quietly disabled
        it for every file that mentions a past correction anywhere.
        """
        ignored = "git" + "ignored"
        fresh = f"The evidence bundle is not {ignored}, so the probe must be scoped."
        pattern = self.unignored_bundle_claim()
        match = pattern.search(fresh)
        self.assertIsNotNone(match)
        preceding = fresh[max(0, match.start() - self.CUE_WINDOW) : match.start()]
        self.assertFalse(any(cue in preceding.lower() for cue in self.RETRACTION_CUES))

    def test_both_spellings_of_the_evidence_bundle_are_ignored(self):
        """The replacement rationale's supporting fact, derived rather than asserted.

        `uncommitted_governed_changes` now explains its scoping partly by
        saying the documented local run writes a root-level `evidence.json`
        that an unscoped probe would trip on. That is a statement about the
        design, but it is worth nothing if the file is committable -- an
        adjudicator's `git add -A` would publish upstream page text.

        Asked of git rather than read out of `.gitignore`, because reading the
        ignore file back is transcription: it would pass on a rule that a later
        negation pattern overrides.
        """
        for candidate in ("evidence.json", "evidence/evidence.json"):
            with self.subTest(path=candidate):
                completed = subprocess.run(
                    ["git", "check-ignore", "--quiet", "--", candidate],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(
                    completed.returncode,
                    128,
                    f"git could not answer whether {candidate} is ignored: "
                    f"{completed.stderr.strip()}",
                )
                self.assertEqual(
                    completed.returncode,
                    0,
                    f"{candidate} is not ignored; the documented local run writes it "
                    "into the checkout and it carries verbatim upstream page text",
                )
class SharedTableParserTests(unittest.TestCase):
    """The two scripts must name a dated item the same way.

    `check_date_corroboration` joins three files on one key: the cross-walk row
    name as `stale_guard.parse_table_dates` reads it, as `crosswalk_row_names`
    validates it, and as `sources.json` spells it. The cost of those drifting is
    already on record -- a blank line inside the table once left one parser
    seeing a single row while the other saw four, and three valid registry
    entries were reported as claiming rows that "do not exist".

    So the parser is now imported rather than reimplemented, and this asserts
    the two still agree on the committed files. It is deliberately run against
    the live cross-walk: a fixture would prove the parsers agree about a
    fixture.
    """

    CROSSWALK = REPO_ROOT / "crosswalk" / "framework-crosswalk.md"
    MATRIX = REPO_ROOT / "matrix" / "capability-status-matrix.md"

    def test_validate_imports_the_guards_parser_rather_than_copying_it(self):
        """A copy would pass this file's tests and drift in production.

        Identity of the function object is not the assertion, and cannot be:
        `load_sibling_script` deliberately execs a fresh module rather than
        reusing a `sys.modules` entry, so every load yields a different object
        for the same source. What must hold is that the code being run comes
        out of `scripts/stale_guard.py` -- a reimplementation inside
        `validate_bot_pr.py` would report this file instead.
        """
        expected = str(REPO_ROOT / "scripts" / "stale_guard.py")
        self.assertEqual(
            validate.stale_guard.parse_table_dates.__code__.co_filename, expected
        )

    def test_both_parsers_see_the_same_crosswalk_rows(self):
        text = self.CROSSWALK.read_text(encoding="utf-8")
        from_guard = {
            identifier + validate.CROSSWALK_ROW_SUFFIX
            for identifier, _ in validate.stale_guard.parse_table_dates(
                text, validate.LAST_VERIFIED_COLUMN
            )
        }
        self.assertTrue(from_guard, "the guard's parser read no cross-walk row")
        self.assertEqual(from_guard, validate.crosswalk_row_names(text))

    def test_both_parsers_see_the_same_matrix_rows(self):
        text = self.MATRIX.read_text(encoding="utf-8")
        from_guard = {
            identifier
            for identifier, _ in validate.stale_guard.parse_table_dates(
                text, validate.LAST_VERIFIED_COLUMN
            )
        }
        self.assertTrue(from_guard, "the guard's parser read no matrix row")
        self.assertEqual(from_guard, {str(row) for row in validate.matrix_row_ids(text)})

    def test_the_edition_column_is_readable_on_the_committed_crosswalk(self):
        """R-c reads a column by name; an unresolvable name is a silent miss."""
        header = validate.framework_versions_header(
            self.CROSSWALK.read_text(encoding="utf-8")
        )
        self.assertIn(validate.EDITION_COLUMN, header)


class DateCorroborationTests(unittest.TestCase):
    """Fixtures, because the states this must catch are states the tree never has.

    Every scenario below is a matrix or cross-walk whose last-verified date
    moved forward with some particular corroboration available or missing. The
    committed tree must never be in most of them, so they are injected through
    the same seams `check_matrix` and `check_escalation_direction` use.
    """

    CROSS_ROW = "Example Framework"
    MATRIX_HEADER = "| # | Capability | Status | Primary source | Last verified |"
    MATRIX_DIVIDER = "|---|---|---|---|---|"
    CROSS_HEADER = "| Framework | Version / edition cited | Primary source | Last verified |"
    CROSS_DIVIDER = "|---|---|---|---|"
    EDITION_2026 = "**2026 edition (v1.0)**"
    NO_EDITION_YEAR = "dataset, dist v5.6.0"

    def matrix(self, date_cell: str) -> str:
        return "\n".join(
            [
                self.MATRIX_HEADER,
                self.MATRIX_DIVIDER,
                f"| 1 | Thing | **GA** | https://learn.microsoft.com/x | {date_cell} |",
                "",
            ]
        )

    def crosswalk(self, date_cell: str, edition: str) -> str:
        return "\n".join(
            [
                "## Framework versions cited",
                "",
                self.CROSS_HEADER,
                self.CROSS_DIVIDER,
                f"| {self.CROSS_ROW} | {edition} | https://learn.microsoft.com/y | {date_cell} |",
                "",
            ]
        )

    def registry(self) -> dict:
        return {
            "sources": [
                {"id": "watched-one", "matrix_rows": [1]},
                {
                    "id": "version-one",
                    "mode": "version",
                    "crosswalk_rows": [self.CROSS_ROW + validate.CROSSWALK_ROW_SUFFIX],
                },
            ],
            "human_only_sources": [],
        }

    def fingerprints(self, checked_at: str, ok: bool = True, versions=("LLM01:2026",)) -> dict:
        return {
            "sources": {
                "watched-one": {"ok": ok, "checked_at": checked_at},
                "version-one": {
                    "ok": ok,
                    "checked_at": checked_at,
                    "signals": {"versions": list(versions)},
                },
            }
        }

    def run_check(
        self,
        before_matrix: str = "2026-10-01",
        after_matrix: str = "2026-10-01",
        before_cross: str = "2026-10-01",
        after_cross: str = "2026-10-01",
        edition: str = EDITION_2026,
        registry: dict | None = None,
        fingerprints: dict | None = None,
        evidence: dict | None = None,
        bot: bool = True,
    ) -> "validate.Findings":
        findings = validate.Findings()
        validate.check_date_corroboration(
            "origin/main",
            findings,
            bot,
            before_texts={
                "matrix row": self.matrix(before_matrix),
                "cross-walk row": self.crosswalk(before_cross, edition),
            },
            after_texts={
                "matrix row": self.matrix(after_matrix),
                "cross-walk row": self.crosswalk(after_cross, edition),
            },
            registry=self.registry() if registry is None else registry,
            fingerprints=(
                self.fingerprints("2026-10-06T09:00:00Z") if fingerprints is None else fingerprints
            ),
            evidence=evidence,
        )
        return findings

    def joined(self, findings) -> str:
        return "\n".join(findings.errors + findings.notes)

    # -- nothing moved ----------------------------------------------------

    def test_an_unchanged_date_is_not_corroborated_or_flagged(self):
        findings = self.run_check()
        self.assertEqual(findings.errors, [])
        self.assertIn("nothing to corroborate", self.joined(findings))

    def test_a_date_that_moves_backwards_is_not_treated_as_an_advance(self):
        """Only forward movement claims a fresh verification."""
        findings = self.run_check(before_matrix="2026-10-06", after_matrix="2026-10-01")
        self.assertEqual(findings.errors, [])
        self.assertIn("nothing to corroborate", self.joined(findings))

    # -- R-b: the fetch ---------------------------------------------------

    def test_a_fetch_on_the_stamped_day_corroborates(self):
        findings = self.run_check(after_matrix="2026-10-06")
        self.assertEqual(findings.errors, [])
        message = self.joined(findings)
        self.assertIn("R-a corroborated", message)
        self.assertIn("R-b corroborated", message)
        self.assertIn("all 1 advanced date(s) corroborated", message)

    def test_a_fetch_on_the_previous_day_corroborates(self):
        """The fetch and the commit may fall either side of a UTC midnight."""
        findings = self.run_check(
            after_matrix="2026-10-06",
            fingerprints=self.fingerprints("2026-10-05T23:50:00Z"),
        )
        self.assertEqual(findings.errors, [])
        self.assertIn("R-b corroborated", self.joined(findings))

    def test_a_fetch_the_day_after_the_stamp_does_not_corroborate(self):
        """The tolerance is one-sided, and this is the shape that made it so.

        Every `checked_at` in the committed fingerprints once read a day *after*
        the rows they are supposed to back, because the re-baseline was a
        separate commit from the refresh. A later fetch is a different run than
        the one the stamp claims, so it is not evidence for it.
        """
        findings = self.run_check(
            after_matrix="2026-10-06",
            fingerprints=self.fingerprints("2026-10-07T09:00:00Z"),
        )
        self.assertTrue(findings.errors)
        self.assertIn("R-b contradicted", self.joined(findings))

    def test_a_stale_fetch_does_not_corroborate(self):
        findings = self.run_check(
            after_matrix="2026-10-06",
            fingerprints=self.fingerprints("2026-09-10T15:07:07Z"),
        )
        self.assertTrue(findings.errors)
        self.assertIn("last fetched 2026-09-10", self.joined(findings))

    def test_a_failed_fetch_does_not_corroborate(self):
        findings = self.run_check(
            after_matrix="2026-10-06",
            fingerprints=self.fingerprints("2026-10-06T09:00:00Z", ok=False),
        )
        self.assertTrue(findings.errors)
        self.assertIn("ok=False", self.joined(findings))

    def test_a_missing_fetch_record_is_contradiction_not_not_applicable(self):
        """An unparsed input is never corroboration, and never a shrug either."""
        findings = self.run_check(after_matrix="2026-10-06", fingerprints={"sources": {}})
        self.assertTrue(findings.errors)
        message = self.joined(findings)
        self.assertIn("R-b contradicted", message)
        self.assertIn("no fetch record", message)

    def test_an_unreadable_checked_at_is_contradiction_not_corroboration(self):
        findings = self.run_check(
            after_matrix="2026-10-06",
            fingerprints={"sources": {"watched-one": {"ok": True, "checked_at": "last Tuesday"}}},
        )
        self.assertTrue(findings.errors)
        self.assertIn("unreadable checked_at", self.joined(findings))

    def test_the_evidence_bundle_corroborates_when_the_baseline_is_stale(self):
        """The documented local run does not update the baseline.

        Without this the check would flag every row of its own first refresh:
        `docs/agent-cadence.md` runs the watcher without `--update-baseline`, so
        the committed `checked_at` is the previous baseline's by construction.
        """
        findings = self.run_check(
            after_matrix="2026-10-06",
            fingerprints=self.fingerprints("2026-09-10T15:07:07Z"),
            evidence=self.fingerprints("2026-10-06T06:30:00Z"),
        )
        self.assertEqual(findings.errors, [])
        message = self.joined(findings)
        self.assertIn("R-b corroborated", message)
        self.assertIn("evidence bundle", message)

    # -- R-a: who can corroborate at all ----------------------------------

    def test_a_human_only_row_that_advances_is_contradicted(self):
        registry = {
            "sources": [],
            "human_only_sources": [{"id": "github-docs-page", "matrix_rows": [1]}],
        }
        findings = self.run_check(after_matrix="2026-10-06", registry=registry)
        self.assertTrue(findings.errors)
        message = self.joined(findings)
        self.assertIn("R-a contradicted", message)
        self.assertIn("github-docs-page", message)
        self.assertIn("R-b not applicable", message)

    def test_an_unclaimed_row_that_advances_is_contradicted(self):
        registry = {"sources": [], "human_only_sources": []}
        findings = self.run_check(after_matrix="2026-10-06", registry=registry)
        self.assertTrue(findings.errors)
        self.assertIn("no registry entry claims this row", self.joined(findings))

    def test_a_human_gets_a_note_where_an_automated_run_gets_an_error(self):
        """Rows 12 and 13 advance exactly this way, and must keep being able to."""
        registry = {
            "sources": [],
            "human_only_sources": [{"id": "github-docs-page", "matrix_rows": [1]}],
        }
        findings = self.run_check(after_matrix="2026-10-06", registry=registry, bot=False)
        self.assertEqual(findings.errors, [])
        self.assertIn("R-a contradicted", self.joined(findings))

    # -- R-c: the cited edition -------------------------------------------

    def test_a_cited_edition_present_in_the_captured_tokens_corroborates(self):
        findings = self.run_check(after_cross="2026-10-06")
        self.assertEqual(findings.errors, [])
        self.assertIn("R-c corroborated", self.joined(findings))

    def test_a_cited_edition_absent_from_the_captured_tokens_is_contradicted(self):
        """The real OWASP lag: the row cites 2026 while the watched page serves 2025."""
        findings = self.run_check(
            after_cross="2026-10-06",
            fingerprints=self.fingerprints("2026-10-06T09:00:00Z", versions=("LLM01:2025",)),
        )
        self.assertTrue(findings.errors)
        message = self.joined(findings)
        self.assertIn("R-c contradicted", message)
        self.assertIn("2026", message)

    def test_a_row_stating_no_edition_year_says_so_rather_than_nothing(self):
        """MITRE, NIST and CSA all land here, and silence would read as a pass."""
        findings = self.run_check(after_cross="2026-10-06", edition=self.NO_EDITION_YEAR)
        self.assertEqual(findings.errors, [])
        self.assertIn("R-c not applicable (no edition year stated", self.joined(findings))

    def test_an_unreadable_versions_signal_is_contradiction_not_a_pass(self):
        findings = self.run_check(
            after_cross="2026-10-06",
            fingerprints={
                "sources": {"version-one": {"ok": True, "checked_at": "2026-10-06T09:00:00Z"}}
            },
        )
        self.assertTrue(findings.errors)
        self.assertIn("no readable `signals.versions`", self.joined(findings))

    def test_a_matrix_row_reports_r_c_as_not_applicable_with_its_reason(self):
        findings = self.run_check(after_matrix="2026-10-06")
        self.assertIn(
            "R-c not applicable (not a cross-walk row backed by a version-mode source)",
            self.joined(findings),
        )

    # -- structural failures are errors in both modes ----------------------

    def test_an_unparseable_working_tree_table_is_an_error_not_a_pass(self):
        findings = validate.Findings()
        validate.check_date_corroboration(
            "origin/main",
            findings,
            False,
            before_texts={
                "matrix row": self.matrix("2026-10-01"),
                "cross-walk row": self.crosswalk("2026-10-01", self.EDITION_2026),
            },
            after_texts={"matrix row": "# not a matrix\n", "cross-walk row": "# neither\n"},
            registry=self.registry(),
            fingerprints=self.fingerprints("2026-10-06T09:00:00Z"),
        )
        self.assertTrue(findings.errors)
        self.assertIn("cannot be reported as clean", "\n".join(findings.errors))

    def test_an_unreadable_date_at_the_base_ref_is_an_error(self):
        """`ISO_DATE` matches 2026-13-45 at the base ref; nothing can compare it.

        Deliberately an impossible date rather than free text. A cell reading
        "sometime" yields no entry from `parse_table_dates` at all, so the row
        looks *absent* at the base -- the case below -- and only a regex-valid
        but non-calendar date reaches this branch.
        """
        findings = self.run_check(before_matrix="2026-13-45", after_matrix="2026-10-06", bot=False)
        self.assertTrue(findings.errors)
        self.assertIn("unreadable date at the base ref", "\n".join(findings.errors))

    def test_a_row_with_no_readable_date_at_the_base_ref_still_needs_corroboration(self):
        """Absent at the base is treated as a fresh stamp, not as unchanged.

        The conservative direction: a row whose date cell could not be read
        before and carries one now is asserting a verification, and asserting it
        from a state nobody could compare against.
        """
        findings = self.run_check(before_matrix="not a date", after_matrix="2026-10-06")
        self.assertEqual(findings.errors, [])
        self.assertIn("matrix row 1 → 2026-10-06", self.joined(findings))

    def test_an_impossible_date_in_the_working_tree_is_an_error(self):
        """`ISO_DATE` accepts 2026-13-45; `date.fromisoformat` does not."""
        findings = self.run_check(after_matrix="2026-13-45", bot=False)
        self.assertTrue(findings.errors)
        self.assertIn("not a calendar date", "\n".join(findings.errors))

    def test_an_empty_registry_contradicts_rather_than_passing_vacuously(self):
        """A registry that claims nothing must not read as "nothing to check".

        This is the shape every fail-open in this file has taken: an empty
        collection iterated zero times, no violation counted, and a reassuring
        note printed over a comparison that never happened.
        """
        findings = self.run_check(
            after_matrix="2026-10-06", registry={"sources": [], "human_only_sources": []}
        )
        self.assertTrue(findings.errors)
        self.assertIn("no registry entry claims this row", "\n".join(findings.errors))
        self.assertEqual([n for n in findings.notes if "corroborated" in n], [])

    def test_no_base_ref_is_reported_as_skipped_rather_than_clean(self):
        findings = validate.Findings()
        validate.check_date_corroboration(None, findings, True)
        self.assertEqual(findings.errors, [])
        self.assertIn("skipped (no base ref supplied)", "\n".join(findings.notes))

    def test_an_unparseable_matrix_does_not_hide_a_crosswalk_finding(self):
        """One fault must not mask another.

        The first version returned on the first unreadable table, so a broken
        matrix would have stopped the cross-walk from being looked at at all --
        fix the table, re-run, and only then learn a framework row advanced with
        nothing behind it.
        """
        findings = validate.Findings()
        validate.check_date_corroboration(
            "origin/main",
            findings,
            True,
            before_texts={
                "matrix row": self.matrix("2026-10-01"),
                "cross-walk row": self.crosswalk("2026-10-01", self.EDITION_2026),
            },
            after_texts={
                "matrix row": "# not a matrix\n",
                "cross-walk row": self.crosswalk("2026-10-06", self.EDITION_2026),
            },
            registry=self.registry(),
            fingerprints=self.fingerprints("2026-09-01T09:00:00Z"),
        )
        message = "\n".join(findings.errors)
        self.assertIn("cannot be reported as clean", message)
        self.assertIn("cross-walk row Example Framework", message)

    def test_matrix_rows_are_reported_in_numeric_order(self):
        """These lines are pasted into a refresh pull request and counted by eye."""
        pairs = [("10", "x"), ("2", "x"), ("1", "x"), ("MITRE ATLAS", "x")]
        self.assertEqual(
            [key for key, _ in sorted(pairs, key=validate.table_order)],
            ["1", "2", "10", "MITRE ATLAS"],
        )

    def test_main_actually_calls_the_check(self):
        """Wiring, not behaviour — and the gap every test above would miss.

        Each scenario here calls `check_date_corroboration` directly. Delete the
        one line in `main()` that invokes it and all of them still pass while the
        gate does nothing, which is the present-but-unreachable shape this file
        keeps finding elsewhere. Asserting the evidence path is passed too: the
        check silently degrades to the committed fingerprints without it.
        """
        source = inspect.getsource(validate.main)
        self.assertIn("check_date_corroboration(", source)
        self.assertIn("args.evidence", source.split("check_date_corroboration(")[1][:120])

    def test_every_advanced_row_reports_all_three_rules(self):
        """Three outcomes, three rules, every time -- never two."""
        findings = self.run_check(after_matrix="2026-10-06", after_cross="2026-10-06")
        for line in findings.notes + findings.errors:
            if "→" not in line:
                continue
            for rule in ("R-a", "R-b", "R-c"):
                with self.subTest(line=line[:60], rule=rule):
                    self.assertIn(rule, line)


class BaseRefArgumentTests(unittest.TestCase):
    def test_an_option_is_refused_before_git_runs(self):
        argv = ["validate_bot_pr.py", "--base-ref=--output=scripts/a"]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(subprocess, "run") as run:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                validate.main()
        self.assertEqual(raised.exception.code, 2)
        run.assert_not_called()


class PublishedTestCountTests(unittest.TestCase):
    """A test total stated in prose must be derived, not transcribed.

    `CHANGELOG.md` advertises the size of this suite. That number was written by
    hand and was wrong within one commit -- the entry said 196 while the suite
    ran 208 -- which is the same defect class `check_doc_counts` exists to stop
    for the registry-derived figures, in the one place no check was looking.

    Pinning it here rather than in `DOC_COUNT_CLAIMS` because the count is a
    property of the test tree, not of the registry, and this is the only file
    that can ask the loader for it.
    """

    CHANGELOG = REPO_ROOT / "CHANGELOG.md"
    CLAIM = re.compile(r"The suite is \*\*(\d+)\*\* tests")

    def discovered(self) -> int:
        """The number of tests unittest actually collects."""
        loader = unittest.TestLoader()
        suite = loader.discover(str(REPO_ROOT / "tests"), top_level_dir=str(REPO_ROOT / "tests"))
        self.assertEqual(loader.errors, [], "test discovery reported import errors")
        return suite.countTestCases()

    def test_the_changelog_states_the_suite_size_in_the_checked_form(self):
        """A removed sentence must fail, not silently disable the check."""
        self.assertIsNotNone(
            self.CLAIM.search(self.CHANGELOG.read_text(encoding="utf-8")),
            "CHANGELOG.md no longer states the suite size in the checked form; "
            "the sentence may be reworded but not removed",
        )

    def test_the_published_suite_size_matches_the_suite(self):
        stated = self.CLAIM.search(self.CHANGELOG.read_text(encoding="utf-8"))
        self.assertEqual(int(stated.group(1)), self.discovered())

    def test_the_matrix_heading_row_count_is_derived(self):
        """The heading advertises a row count that only a human re-derives.

        CONTRIBUTING has to ask for it to be "re-derived by counting the table",
        which is the instruction-in-prose pattern `check_doc_counts` exists to
        replace. The authoritative count is already computed by
        `matrix_row_ids`.
        """
        text = validate.MATRIX.read_text(encoding="utf-8")
        heading = re.search(r"^## The matrix \([^)]*?(\d+) rows", text, re.MULTILINE)
        self.assertIsNotNone(heading, "the matrix heading no longer states a row count")
        self.assertEqual(int(heading.group(1)), len(validate.matrix_row_ids(text)))

    def test_the_documented_phrase_count_matches_the_watcher(self):
        """"Nine status-bearing phrases" is asserted in two files and derived in none.

        It drifts silently the moment a phrase is added to or removed from
        `STATUS_PHRASES`, in a file neither sentence lives in.
        """
        watch = load_script("watch_sources")
        expected = len(watch.STATUS_PHRASES)
        words = {
            1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
            6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
        }
        # Two files, two spellings: "nine status-bearing phrases" in the matrix
        # and "nine status phrases" in the cadence doc.
        stated = re.compile(r"which of (\w+) status(?:[- ]bearing)? phrases")
        found = 0
        for path in (validate.CADENCE_DOC, validate.MATRIX):
            for match in stated.finditer(path.read_text(encoding="utf-8")):
                found += 1
                with self.subTest(document=path.name, stated=match.group(1)):
                    self.assertEqual(match.group(1), words.get(expected, str(expected)))
        self.assertGreaterEqual(found, 2, "the phrase-count sentence has moved or gone")


class PathFilterTests(unittest.TestCase):
    """The two trigger lists in validate-matrix.yml must stay identical.

    They were not: `.github/watch-state/**` sat in the `pull_request` list and
    was missing from the `push` list, so a class of push to main ran no
    validation at all. The remedy for that was a comment saying the lists must
    match -- which is the same unguarded-prose failure the drift itself was, one
    level up. The next entry added to one list and not the other reproduces the
    silent skip, and an absent check reads as a green one.
    """

    WORKFLOW = REPO_ROOT / ".github" / "workflows" / "validate-matrix.yml"

    def paths_for(self, event: str) -> list[str]:
        """The `paths:` list under `on.<event>`, read as text.

        Text rather than a YAML parser because the suite is stdlib-only, and
        the same precedent is already set by DocumentedTestCommandTests.
        """
        lines = self.WORKFLOW.read_text(encoding="utf-8").splitlines()
        start = next(
            (i for i, l in enumerate(lines) if l.strip() == f"{event}:"), None
        )
        self.assertIsNotNone(start, f"no `{event}:` trigger in {self.WORKFLOW.name}")
        collected: list[str] = []
        in_paths = False
        for line in lines[start + 1 :]:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped == "paths:":
                in_paths = True
                continue
            if in_paths:
                if stripped.startswith("- "):
                    collected.append(stripped[2:].strip().strip("'\""))
                    continue
                break
            if not line.startswith(" " * 2) or stripped.endswith(":") and not line.startswith(" " * 4):
                break
        self.assertTrue(collected, f"no paths parsed for `{event}`")
        return collected

    CONTRIBUTOR_DOCS = (
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / ".github" / "pull_request_template.md",
        REPO_ROOT / "SECURITY.md",
    )

    def test_no_document_states_a_narrower_scan_scope_than_the_code(self):
        """The scan's scope is a published property of a security control.

        It was widened to `.ps1` and `.yml` when `.claude/**` entered the path
        filters, while four reader-facing surfaces went on saying `.md`/`.json`
        only — telling a contributor that a literal address in a tracked hook is
        safe when it now fails the build.
        """
        stale = re.compile(r"`\.md`\s*(?:/|or|and)\s*`\.json`\s*files?")
        for path in self.CONTRIBUTOR_DOCS:
            with self.subTest(document=path.name):
                self.assertIsNone(
                    stale.search(path.read_text(encoding="utf-8")),
                    f"{path.name} still states the pre-widening scan scope",
                )

    def test_the_documented_suffixes_match_the_code(self):
        """Where a document enumerates the suffixes, the list must be the live one."""
        for path in self.CONTRIBUTOR_DOCS:
            text = path.read_text(encoding="utf-8")
            if ".ps1" not in text:
                continue
            for suffix in sorted(validate.SCANNED_SUFFIXES):
                with self.subTest(document=path.name, suffix=suffix):
                    self.assertIn(f"`{suffix}`", text)

    def test_contributing_lists_every_path_filter_it_claims_to(self):
        """A real check reported as absent is the mirror of an absent one.

        A contributor whose pull request touches only `tests/` or `.claude/`
        used to read this list, conclude the check would not appear, and take
        the template's escape hatch.
        """
        text = (REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        marker = "does not trigger on every path"
        self.assertIn(marker, text)
        section = text[text.index(marker) : text.index(marker) + 900]
        for required in ("tests/", ".claude/", "scripts/", ".github/watch-state/"):
            with self.subTest(path=required):
                self.assertIn(required, section)

    def test_the_two_trigger_lists_are_identical(self):
        self.assertEqual(self.paths_for("pull_request"), self.paths_for("push"))

    def test_both_lists_cover_the_machine_written_state(self):
        """The specific entry whose absence caused the original silent skip."""
        for event in ("pull_request", "push"):
            with self.subTest(event=event):
                self.assertIn(".github/watch-state/**", self.paths_for(event))

    def test_both_lists_cover_the_tracked_agent_configuration(self):
        """`.claude/**` holds executable influence surfaces and is tracked."""
        for event in ("pull_request", "push"):
            with self.subTest(event=event):
                self.assertIn(".claude/**", self.paths_for(event))


class ContributorInstructionTests(unittest.TestCase):
    """The contributor-facing gate lists must match the gates CI runs.

    `CONTRIBUTING.md` and the pull-request template both listed three validator
    commands while `Validate matrix` ran four: the test suite was missing from
    both for two releases, so a contributor following the instructions could not
    reproduce the gate that would fail their pull request.

    Adding the line is only half a fix. `DocumentedTestCommandTests` above pins
    the command in `docs/agent-cadence.md` against the workflow's, but it reads
    neither of these files -- so without this class the two new lines would be
    unguarded prose, free to drift from CI exactly as the doc's `-t .` spelling
    did. An instruction nobody executes is not checked by being written down.
    """

    WORKFLOW = REPO_ROOT / ".github" / "workflows" / "validate-matrix.yml"
    TARGETS = (
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / ".github" / "pull_request_template.md",
    )
    COMMAND = re.compile(r"python3? -m unittest discover[^\n`)]*")

    @staticmethod
    def normalise(command: str) -> str:
        """Compare the discovery arguments, not the interpreter spelling.

        CI runs `python3` because it runs on Linux; these two documents say
        `python` throughout, which is what a Windows contributor has. That
        difference is deliberate and not drift. `-v` is a CI log-verbosity
        choice, not a flag that changes what runs. Everything else -- above all
        the `-s tests` target, whose `-t .` variant shipped broken -- must match.
        """
        return " ".join(command.split()).replace(" -v", "").replace("python3 ", "python ")

    def ci_command(self) -> str:
        found = self.COMMAND.findall(self.WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(len(found), 1, "expected exactly one unittest command in the workflow")
        return self.normalise(found[0])

    def test_each_contributor_document_lists_the_test_suite(self):
        for path in self.TARGETS:
            with self.subTest(document=path.name):
                found = self.COMMAND.findall(path.read_text(encoding="utf-8"))
                self.assertTrue(found, f"{path.name} does not tell a contributor to run the tests")

    def test_the_listed_command_is_the_one_ci_runs(self):
        expected = self.ci_command()
        for path in self.TARGETS:
            for raw in self.COMMAND.findall(path.read_text(encoding="utf-8")):
                with self.subTest(document=path.name, command=raw):
                    self.assertEqual(self.normalise(raw), expected)

    def test_no_contributor_document_uses_the_unimportable_top_level(self):
        """`-t .` is the exact spelling that shipped broken in the cadence doc."""
        for path in self.TARGETS:
            with self.subTest(document=path.name):
                for raw in self.COMMAND.findall(path.read_text(encoding="utf-8")):
                    self.assertNotIn("-t .", raw)

    def test_neither_document_still_promises_zero_stale_items(self):
        """The replaced wording, pinned so it cannot come back.

        "Expect zero stale items" was false whenever the recurring human step
        was merely due rather than skipped, and an instruction to expect an
        impossible state teaches a reader to scroll past the real findings.
        """
        for path in self.TARGETS:
            with self.subTest(document=path.name):
                # Asterisks stripped so the original "**zero** stale" is caught,
                # and matched on adjacency rather than co-occurrence: the phrase
                # "non-zero requires --fail-on-stale" is a true statement about
                # the exit code and must not trip this.
                text = path.read_text(encoding="utf-8").replace("*", "")
                offenders = [
                    line
                    for line in text.splitlines()
                    if "zero stale" in line and "used to say" not in line
                ]
                self.assertEqual(offenders, [])

    def test_each_document_points_at_where_the_residue_is_enumerated(self):
        """A cross-reference that names no location is not a cross-reference."""
        for path in self.TARGETS:
            with self.subTest(document=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn("capability-status-verification.md", text)
                self.assertIn("framework-crosswalk.md", text)

    def test_the_referenced_checklist_actually_enumerates_the_residue(self):
        """And the location it names must still contain the list.

        Otherwise both documents would point a contributor at a section that no
        longer says what they were sent there to read.

        Anchored on the Group 9 *heading*, not on the string "Group 9": the
        first occurrence of that string is a cross-reference inside Group 1, so
        slicing from it covered almost the whole document and every assertion
        below passed against unrelated prose.
        """
        checklist = (
            REPO_ROOT / "checklists" / "capability-status-verification.md"
        ).read_text(encoding="utf-8")
        heading = re.search(r"^\*\*Group 9 [^\n]*$", checklist, re.MULTILINE)
        self.assertIsNotNone(heading, "no Group 9 heading in the checklist")
        rest = checklist[heading.end() :]
        # Stop at the footer stamp, which recaps every group and would otherwise
        # satisfy these assertions on its own.
        footer = re.search(r"^\*Version \d", rest, re.MULTILINE)
        group_nine = rest[: footer.start()] if footer else rest
        self.assertLess(
            len(group_nine), len(checklist) // 2, "the Group 9 slice is not a section"
        )
        for expected in ("12", "13", "NIST", "CSA"):
            with self.subTest(item=expected):
                self.assertIn(expected, group_nine)


class GlanceIndexTests(unittest.TestCase):
    """The "At a glance" index publishes every status a second time; pin it.

    Failure cases run on a small synthetic matrix, never the committed one. A
    test that mutated a live row's label would break the moment that row was
    legitimately re-adjudicated, and an automated pull request cannot repair
    `tests/`. The committed matrix is used only for positive controls, which
    hold for any consistent matrix.
    """

    FIXTURE = "\n".join(
        [
            "# Capability-Status Matrix",
            "",
            "## At a glance",
            "",
            "Labels only.",
            "",
            "| Row | Capability | Product | Status |",
            "|---|---|---|---|",
            "| [1](#row-1--alpha-control) | Alpha control | P1 | **GA** |",
            "| [2](#row-2--beta-control-preview) | Beta control (preview) | P2 | Split: **GA** / **Public Preview** |",
            "| [3](#row-3--gamma-control) | Gamma control | P3 | **Requires further validation** |",
            "",
            "## The matrix (v0 — 3 rows, expanding)",
            "",
            "| # | Capability | Status | Primary source | Last verified |",
            "|---|---|---|---|---|",
            '| 1 | A | **GA** (Roadmap status **"Launched"**) | https://learn.microsoft.com/a | 2026-11-01 |',
            "| 2 | B | **GA**; one part: **Public Preview** | https://learn.microsoft.com/b | 2026-11-01 |",
            "| 3 | C | **Requires further validation** | https://learn.microsoft.com/c | 2026-11-01 |",
            "",
            "## Row details",
            "",
            "### Row 1 — Alpha control",
            "",
            "### Row 2 — Beta control (preview)",
            "",
            "### Row 3 — Gamma control",
            "",
        ]
    )

    def errors(self, text: str) -> list[str]:
        findings = validate.Findings()
        validate.check_glance_index(findings, text=text)
        return findings.errors

    def mutate(self, old: str, new: str, count: int = 1) -> str:
        self.assertEqual(self.FIXTURE.count(old), count, f"mutation target count is wrong: {old!r}")
        changed = self.FIXTURE.replace(old, new)
        self.assertNotEqual(changed, self.FIXTURE, "the mutation changed nothing")
        return changed

    def assertFails(self, text: str, fragment: str) -> None:
        errors = self.errors(text)
        self.assertTrue(any(fragment in e for e in errors), f"{fragment!r} not in {errors}")

    # Positive controls.

    def test_the_fixture_passes(self):
        self.assertEqual(self.errors(self.FIXTURE), [])

    def test_the_committed_matrix_passes(self):
        findings = validate.Findings()
        validate.check_glance_index(findings)
        self.assertEqual(findings.errors, [])
        self.assertTrue(any("glance index: all" in n for n in findings.notes), findings.notes)

    def test_the_committed_index_covers_every_table_row(self):
        text = validate.MATRIX.read_text(encoding="utf-8")
        rows, problems = validate.glance_index_rows(text)
        self.assertEqual(problems, [])
        self.assertEqual(len(rows), len(validate.matrix_row_ids(text)))

    def test_bold_words_outside_the_legend_are_not_carried_over(self):
        """Row 1's table cell bolds "Launched"; the index carries GA alone and passes."""
        self.assertIn('**"Launched"**', self.FIXTURE)
        self.assertEqual(self.errors(self.FIXTURE), [])

    # Labels.

    def test_an_index_label_that_disagrees_with_the_table_fails(self):
        changed = self.mutate(
            "| P3 | **Requires further validation** |", "| P3 | **GA** |"
        )
        self.assertFails(changed, "index row 3 carries ['GA']")

    def test_a_status_change_in_the_table_alone_fails(self):
        changed = self.mutate(
            "| 1 | A | **GA** (Roadmap", "| 1 | A | **Public Preview** (Roadmap"
        )
        self.assertFails(changed, "index row 1 carries ['GA']")

    def test_a_dropped_half_of_a_split_status_fails(self):
        changed = self.mutate("Split: **GA** / **Public Preview**", "**GA**")
        self.assertFails(changed, "index row 2 carries ['GA']")

    def test_prose_in_the_status_cell_fails(self):
        changed = self.mutate(
            "| P3 | **Requires further validation** |",
            "| P3 | GA in practice; **Requires further validation** |",
        )
        self.assertFails(changed, "must hold legend labels only")

    def test_a_non_legend_bold_word_in_the_index_fails(self):
        changed = self.mutate("| P1 | **GA** |", '| P1 | **GA** / **Retiring** |')
        self.assertFails(changed, "must hold legend labels only")

    def test_two_labels_without_split_fails(self):
        changed = self.mutate("Split: **GA** / **Public Preview**", "**GA** / **Public Preview**")
        self.assertFails(changed, "must hold legend labels only")

    # Rows.

    def test_a_missing_row_fails(self):
        changed = self.mutate("| [3](#row-3--gamma-control) | Gamma control | P3 | **Requires further validation** |\n", "")
        self.assertFails(changed, "the index lists rows ['1', '2']")

    def test_reordered_rows_fail(self):
        one = "| [1](#row-1--alpha-control) | Alpha control | P1 | **GA** |"
        three = "| [3](#row-3--gamma-control) | Gamma control | P3 | **Requires further validation** |"
        changed = self.mutate(one, "@@").replace(three, one).replace("@@", three)
        self.assertFails(changed, "once each and in that order")

    def test_a_duplicated_row_fails(self):
        one = "| [1](#row-1--alpha-control) | Alpha control | P1 | **GA** |"
        changed = self.mutate(one, one + "\n" + one)
        self.assertFails(changed, "once each and in that order")

    def test_a_row_the_table_does_not_have_fails(self):
        three = "| [3](#row-3--gamma-control) | Gamma control | P3 | **Requires further validation** |"
        extra = three + "\n| [4](#row-4--delta) | Delta | P4 | **GA** |"
        changed = self.mutate(three, extra)
        self.assertFails(changed, "index row 4 has no '### Row 4")

    def test_a_short_row_fails(self):
        changed = self.mutate("| Gamma control | P3 | **Requires further validation** |", "| Gamma control |")
        self.assertFails(changed, "is not of the form")

    def test_a_row_without_a_link_fails(self):
        changed = self.mutate("| [1](#row-1--alpha-control) |", "| 1 |")
        self.assertFails(changed, "is not of the form")

    # Headings and anchors.

    def test_a_broken_anchor_fails(self):
        changed = self.mutate("(#row-1--alpha-control)", "(#row-1-alpha-control)")
        self.assertFails(changed, "index row 1 links to")

    def test_a_reworded_capability_fails(self):
        changed = self.mutate("| Gamma control | P3 |", "| Gamma | P3 |")
        self.assertFails(changed, "index row 3 names the capability 'Gamma'")

    def test_a_row_with_no_heading_fails(self):
        changed = self.mutate("### Row 3 — Gamma control\n", "")
        self.assertFails(changed, "index row 3 has no '### Row 3")

    def test_a_duplicated_heading_fails(self):
        changed = self.mutate("### Row 3 — Gamma control\n", "### Row 3 — Gamma control\n\n### Row 3 — Gamma control\n")
        self.assertFails(changed, "'### Row 3 — ...' appears more than once")

    def test_a_heading_with_markup_fails(self):
        changed = self.mutate("Gamma control", "`Gamma` control", count=2)
        self.assertFails(changed, "carries markdown or HTML")

    def test_the_slug_matches_githubs_for_a_heading_with_punctuation(self):
        self.assertEqual(
            validate.github_heading_slug("Row 8 — Generative-AI app discovery (shadow AI)"),
            "row-8--generative-ai-app-discovery-shadow-ai",
        )

    # Structure.

    def test_deleting_the_index_is_an_error_not_a_pass(self):
        changed = self.mutate("## At a glance", "## Something else")
        self.assertFails(changed, "no '## At a glance' section")

    def test_an_index_with_no_rows_fails(self):
        start = self.FIXTURE.index("| [1]")
        end = self.FIXTURE.index("\n\n## The matrix")
        changed = self.FIXTURE[:start] + self.FIXTURE[end + 1 :]
        self.assertNotEqual(changed, self.FIXTURE)
        self.assertFails(changed, "has no index rows")

    def test_a_reworded_header_fails(self):
        changed = self.mutate("| Row | Capability | Product | Status |", "| Row | Capability | Status | Product |")
        self.assertFails(changed, "it must be exactly")

    def test_a_missing_separator_fails(self):
        changed = self.mutate("| Row | Capability | Product | Status |\n|---|---|---|---|\n", "| Row | Capability | Product | Status |\n")
        self.assertFails(changed, "not followed by a |---| separator")

    def test_a_second_table_in_the_section_fails(self):
        changed = self.mutate("\n\n## The matrix", "\n\n| x | y |\n|---|---|\n| 1 | **GA** |\n\n## The matrix")
        self.assertFails(changed, "more than one table")

    def test_a_fenced_index_fails(self):
        changed = self.mutate("| Row | Capability | Product | Status |", "```\n| Row | Capability | Product | Status |")
        self.assertFails(changed, "code fence")

    def test_a_second_index_section_fails(self):
        changed = self.mutate("## Row details", "## At a glance\n\n## Row details")
        self.assertFails(changed, "appears 2 times")

    def test_an_index_after_the_table_fails(self):
        section_start = self.FIXTURE.index("## At a glance")
        section_end = self.FIXTURE.index("## The matrix")
        section = self.FIXTURE[section_start:section_end]
        moved = self.FIXTURE.replace(section, "").replace("## Row details", section + "## Row details")
        self.assertFails(moved, "must come before the capability table")

    def test_a_missing_capability_table_fails(self):
        changed = self.mutate("| # | Capability | Status | Primary source | Last verified |", "| # | Thing | State |")
        self.assertFails(changed, "could not be located")


class TableLocatorAgreementTests(unittest.TestCase):
    """`column_indexes` must find the same header `matrix_table_rows` does.

    The glance index above the capability table has Capability and Status
    columns but no Last verified column. With the old two-word locator,
    `column_indexes` keyed on the index's header while `matrix_table_rows` read
    the capability table, so Status resolved to the wrong column.
    """

    def test_the_committed_matrix_resolves_the_capability_tables_header(self):
        text = validate.MATRIX.read_text(encoding="utf-8")
        indexes = validate.column_indexes(text)
        for name in ("Status", "Last verified", "Primary source", "Notes / caveats"):
            self.assertIn(name, indexes)

    def test_a_preceding_table_without_last_verified_is_skipped(self):
        text = "\n".join(
            [
                "| Row | Capability | Product | Status |",
                "|---|---|---|---|",
                "| [1](#row-1--x) | X | P | **GA** |",
                "",
                "| # | Capability | Status | Primary source | Last verified |",
                "|---|---|---|---|---|",
                "| 1 | X | **GA** | https://learn.microsoft.com/x | 2026-09-01 |",
                "",
            ]
        )
        self.assertEqual(validate.column_indexes(text)["Status"], 2)
        self.assertEqual(len(validate.matrix_table_rows(text)), 1)


if __name__ == "__main__":
    unittest.main()
