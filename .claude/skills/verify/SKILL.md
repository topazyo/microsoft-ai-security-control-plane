---
name: verify
description: Run this repository's own checks (script tests, matrix and confidentiality validation, workflow lint) and report what passed, failed or could not run. Use after changing the matrix, docs, scripts or workflows and before pushing or saying that work is done.
---

# Verify a change

1. Commit first. The validator compares commits with `origin/main`, so the script does not run it while there are uncommitted changes. If you run this skill before a commit, NOT RUN for the validator is expected: commit, then run the skill again before you push.
2. From the repository root, run:

   ```bash
   bash .claude/skills/verify/verify.sh
   ```

3. Act on the exit code:
   - `0`: every check passed.
   - `1`: a check failed. Other checks may also be NOT RUN, so read the whole summary. Fix the cause. Never loosen a rule, change a status label or move a date to make a check pass.
   - `3`: a check could not run. Report it as not run. Do not change content to fix this.

4. Read the validator's line that says how many files it scanned. If your changed file has a type it does not scan, such as `.sh` or `.py`, review that file for confidential content yourself.
5. A stale row is information, not a failure. To refresh one, check the source again. Never change only the date.
6. After you push, the `Validate matrix` workflow runs only if the change matches its path filters. Read the check runs for the last commit, and report a missing check as missing, not as passed.

What the script cannot prove: that a status is correct. That needs the primary source, as `docs/how-to-read-status.md` describes.

In your report, copy the summary lines.
