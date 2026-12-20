# AGENTS.md

**`README.md` is the source of truth** for what this project is, how it's
structured, how to build, test, release and self-host it, and how to add
tools. Read the relevant sections before working, and keep the README current
when you change any of that — don't duplicate it here. This file only adds the
rules and working conventions that the README doesn't cover.

## Hard rules

- **This repository is public.**
  - Never commit secrets (tokens, keys, deploy keys). Secrets belong in the
    hosting platform's secret store or in the user's local config, never in
    code, tests, fixtures, docs, commit messages or PR text.
  - **No personal data about any real person**: no athlete names/ids, activity
    ids, health metrics, note or goal contents, event names or dates. Tests and
    docs use synthetic data only. Describe needs generically ("a user logs
    weight daily").
  - Don't read the user's local config (`~/.config/train-with-gpt/`), and don't
    call Strava / intervals.icu / this server's tools with real credentials
    while developing.
- **This repo is a generic template.** Deployment specifics for a particular
  instance (app names, hosting config, the notes-repo URL, runbooks) live in
  that operator's own private deploy repo, not here. Keep docs and code
  provider-neutral and configured through environment variables.
- **Strava API policy** (API Agreement effective 2026-06-01, §5.3/§5.16
  restrict Strava data in AI apps / MCP servers): do not add new processing,
  aggregation, storage or caching of Strava data. New data features go on the
  intervals.icu path.
- Never merge PRs and never deploy — the maintainer does that.

## How work is organised

- **One task → one branch → one PR**, each in its own git worktree. Don't work
  in, or change the state of, the maintainer's main checkout. The git stash is
  shared across worktrees: never use a bare `git stash`/`git stash pop`
  (prefer a WIP commit).
- **Ideas, proposals and follow-ups are GitHub issues**, not PRs. This covers
  new ideas, findings deferred from a PR review, and "not in this PR" items.
  - One issue per item, labelled `bug` or `enhancement`. A follow-up links
    the PR (or issue) it came from. Describe the behaviour and why it matters, in functional terms
    and with no personal data (this repo is public).
  - A design or proposal is written in the issue itself (edit the body as it
    evolves; use comments for validation notes and discussion), not as a
    `docs/ideas/` file or a draft PR.
  - A PR starts only when the maintainer picks up an issue. It references the
    issue (`Fixes #N`), implements only the phase that was asked for, and
    updates the issue when the implementation diverges from the design.
- **Confirm external APIs against their official spec.** Any issue or PR
  that relies on an external API (intervals.icu: the OpenAPI spec at
  `https://intervals.icu/api/v1/docs`; Strava: its API reference) must fetch
  that spec and confirm every endpoint, field and behaviour it depends on.
  Forum posts, search results and memory only add context, and the text must
  say which claims come from them. Until this is done, an issue isn't planned
  and a PR isn't ready for review. If the spec can't be reached, say so in
  the issue or PR, leave it unplanned or in draft, and ask for access.
- **Bug fixes**: write the failing test first, confirm it fails without the
  fix, then fix.
- Keep edits to widely shared files small and localised; several PRs are often
  in flight at once.

### PR descriptions

The maintainer reviews mainly the description (and Copilot checks the diff
against it, see `.github/copilot-instructions.md`), so it must be an accurate
account of the change, and **short and simple**: a few bullets per section, no
walkthrough of every detail.

- **Describe functionality, not implementation**: what changes for users,
  operators and AI clients calling the tools; compatibility and migration risk
  (existing users, stored data, deployed instances, stdio vs hosted); anything
  an operator must do before deploying (new env vars/secrets). No file-by-file
  or class-by-class changelog.
- **Keep it in sync**: after every push, update the description so it matches
  the code — no stale claims from earlier iterations.
- **Every PR gets exactly one release label** when it's opened, because
  merging to `main` releases automatically (see `RELEASING.md`):
  `release:major`, `release:minor`, `release:patch` or `release:skip`
  (e.g. `gh pr create --label release:minor`, or `gh pr edit <N> --add-label ...`).
  Docs-only proposals and changes that shouldn't ship on their own use
  `release:skip`. Revisit the label when a PR's scope changes.
- **No "decisions" section for choices you could make yourself.** Pick a
  sensible default and move on; don't list non-critical choices or their
  alternatives, and drop a decision from the description once the maintainer
  has made it.
- **Critical decisions only** (any reasonable implementation would be thrown
  away; legal/policy, security-sensitive or irreversible; no sensible default),
  i.e. ones you can't proceed without: stop, push what's useful, keep the PR as
  a draft, and put a short "⚠️ Decision needed" section at the top.
- Sections: summary, compatibility (only if something changes for existing
  users or deployments), how to verify, and conflicts/dependencies with other
  open PRs.

### Review loop (poll → evaluate → fix)

As soon as you open a PR (draft or not), start watching it for comments,
reviews and CI without asking the maintainer first (e.g. in a Claude Code
cloud session, subscribe to the PR's activity), and handle what arrives as
below.

After pushing a PR that's ready for review:

1. **Never request or re-request a Copilot review yourself**; the maintainer
   does that. Tell them the PR is ready for review.
2. Poll every few minutes for a review on the latest head commit.
3. Evaluate **every** finding — inline comments *and* items that appear only in
   the review body (e.g. "Previously missed" / low-confidence notes):
   - valid → fix it, with a test that fails without the fix;
   - not valid → explain why;
   - description mismatch → update the PR description.
4. Reply on each inline thread with the fixing commit or the reasoning;
   answer body-only items with a PR comment.
5. Push without force, tell the maintainer it's ready for another review, and
   repeat when one arrives. Stop when a round has no new valid findings, or
   after 4 rounds (then list what's left in the PR).
6. Confirm CI is green.
