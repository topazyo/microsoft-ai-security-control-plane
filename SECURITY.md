# Security Policy

<sub>Docs: [README](README.md) · [Matrix](matrix/capability-status-matrix.md) · [Cross-walk](crosswalk/framework-crosswalk.md) · [Checklist](checklists/capability-status-verification.md) · [Reading status](docs/how-to-read-status.md) · [Scope](docs/scope-and-out-of-scope.md) · [Cadence](docs/agent-cadence.md) · [Contributing](CONTRIBUTING.md) · **Security**</sub>

## What this policy covers

This repository is documentation and a small set of standard-library Python
automation scripts. It ships no service, no runtime, and no product.

**In scope for a report here:**

- A vulnerability in the automation under `scripts/` or `.github/workflows/`
  (for example: a workflow that could leak a token, an injection path into a
  workflow step, an unpinned or hijackable action reference).
- A confidentiality failure in the repository content itself — any tenant
  identifier, GUID, hostname, IP address, license count, internal URL, log
  excerpt, Message Center content, or NDA / private-preview material that has
  been committed. See `.claude/rules/security.md` and `disclaimer.md`.
- A supply-chain concern about this repository's own dependencies or actions.
- A concern about the AI-agent configuration this repository ships under
  `.claude/` (see "Opening this repository in an AI coding agent" below).

**Not in scope here — report these to Microsoft, not to this repository:**

- Any vulnerability in a Microsoft product, service, or Microsoft Learn page.
  Report those through the Microsoft Security Response Center at
  <https://msrc.microsoft.com/>.
- Any vulnerability in GitHub, OWASP, MITRE, NIST or CSA material. Use those
  organizations' own reporting channels.

A **wrong or outdated capability status** is not a security vulnerability —
open a status-correction issue instead (see
`.github/ISSUE_TEMPLATE/status-correction.md`). Status accuracy matters a great
deal here, but it is handled in the open.

## How to report

Use **GitHub private vulnerability reporting**: go to the repository's
**Security** tab and choose **Report a vulnerability**. That channel is private
until a fix is published.

Please do not open a public issue for a suspected confidentiality failure —
that would amplify the exposure. Report it privately so the content can be
removed and, where the content is already public, so the history rewrite can be
planned deliberately.

Include: what you found, where (file and line, or workflow and step), why you
believe it is a problem, and — for a confidentiality report — whether you
believe the material is already public elsewhere.

## Response expectations

This is a single-maintainer project with no service-level commitment. Expect an
acknowledgement within a week. Confidentiality failures are triaged first,
because the repository's public claim (`README.md`, "Confidentiality note") is
that no such material is present.

## No secrets, ever

This repository contains no secrets, tokens, passwords, API keys, certificates,
or private keys, and none may be added — not in code, not in workflows, not in
examples, not in test fixtures. The automation deliberately runs on the
auto-provided `GITHUB_TOKEN` where it can.

Two mechanical notes for contributors:

- **No literal email address anywhere in a scanned file** — `.md`, `.json`,
  `.ps1` or `.yml`. The
  confidentiality validator (`scripts/validate_bot_pr.py`) treats any address
  outside `example.*` as a possible tenant identifier and fails the build.
  Reference an organization by URL instead. This policy file follows its own
  rule — that is why MSRC appears above as a link.
- The validator scans `.md`, `.json`, `.ps1` and `.yml` files — the tracked
  PowerShell hooks and the workflow definitions are included because they are
  executable influence surfaces — and never reads commit messages, so the
  confidentiality rules apply to commit messages by review, not by automation. Write every commit message to the same public-safe bar as
  the content.

## Opening this repository in an AI coding agent

This repository ships Claude Code project configuration, and a clone carries
it with it. The OWASP GenAI Security Project's *Securing Agentic Applications
V2* (§5.5.1; CC BY-SA 4.0, see `LICENSE-CONTENT`) advises treating exactly
this kind of file as "an untrusted, execution-layer supply-chain vector", so
here is what it does. Read the files
yourself before you trust this folder in an agent; this list describes them, it
does not vouch for them.

- **`.claude/settings.json`** registers two hooks. Each runs `pwsh` on a tracked
  script under `.claude/hooks/`:
  - `instructions-loaded-log.ps1` runs when instructions load. It appends a
    timestamped line to `.claude/session-logs/instructions-load.log`.
  - `postcompact-wrap-up.ps1` runs after context compaction. It appends a line
    to `.claude/session-logs/compaction.log`. It then returns a reminder the agent
    receives as context, which reads in part: "Re-read the matrix's last-verified dates
    and CHANGELOG state before continuing status-verification work, and
    consider /wrap-up or /obsidian-save to persist tiered memory." Those two
    commands are the maintainer's own and are not shipped in this repository.

  Neither hook makes a network call. Neither reads any file; each reads only
  the JSON the agent passes it on standard input. `.claude/session-logs/` is
  gitignored.
- **`.claude/agents/`** defines two subagents. `evidence-analyst` is read-only.
  `status-adjudicator` can edit files and run shell commands, because it edits
  matrix rows and opens draft pull requests. Each file's `tools:` line is the
  authoritative list. `status-adjudicator`'s definition says it has "no network
  access". In a local session that is an instruction to the model, not an
  enforced restriction: it holds `Bash`, and `.claude/settings.json` sets no
  `permissions` that would stop a shell command from reaching the network. In
  the two workflows that run it, `claude_args` lists the commands that may
  change something and the paths it may edit. That narrows what it can do; it
  is not a sandbox. The branch rules on `main` are the separate control: they
  accept only a pull request with passing checks.
- **`.claude/rules/`** holds two instruction files the agent loads as context.
- **`.claude/skills/verify/`** holds one skill. Its script runs this repository's
  own tests and validators, and `actionlint` if it is installed. It makes no
  network call and changes no tracked file.
- The repository ships **no** `.mcp.json` and no MCP server configuration.

A change to any of these files changes what an agent does on a maintainer's
machine. Review it with the same care as a change to `.github/workflows/`.

## Threat model in short

What matters here is that no status is guessed and no confidential material is
published. The parties that are not trusted:

- **Text from watched pages.** It is stored and shown to an adjudicating agent,
  so treat it as data and never as instructions. Only URLs in the registry
  are requested, and `scripts/validate_bot_pr.py` limits which hosts can be cited.
- **Automated pull requests.** The workflow that opens one then runs the same
  script with `--bot`. The run fails if the pull request changes other paths or
  moves a row out of "Requires further validation". A person reviews and merges.
- **Pull requests from forks.** They run with `pull_request`, never
  `pull_request_target`, so they receive no secrets.

These are **not** threats here, so they need no new guard:

- Attacks on a running service, a login or a database. There is none.
- Secrets in the validation workflow. It uses none, and its token is read-only.
- Fetching a page that nobody registered. The watcher requests only the URLs in
  its registry. A redirect can lead elsewhere, and that text is still untrusted.
- A status that is out of date. Handle it in the open, as described above.

This list is not a reason to remove a check that exists.
