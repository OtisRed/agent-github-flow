# Worktree location and lifecycle

Use the primary checkout's ignored .worktrees/ and .tmp/ in every repository. Keep legacy locations until their owners migrate. Never nest or move an active checkout.

## Prepare each primary checkout

Read local instructions and check the origin and local remote-tracking refs.
From the primary checkout run the installed task.py as below, substituting
the verified owner/repository. Review the plan before applying per project.

```powershell
python -B $task project owner/repository
python -B $task project owner/repository --apply
```

The plan checks local origin, cached main and smoke refs and reserved paths.
Apply only prepares ignored local directories and missing Git excludes.
A clean plan does not establish branch freshness or authorize cleanup.
VSone defaults to the local adapter. For Windows registration only, run
`task.py project OtisRed/VSonenote-plugin --prepare-agf` in the primary
extension checkout, inspect pending paths, then repeat with `--apply`.
This prepares directories only. It neither enables the worker nor transfers ownership.
Check other local adapters explicitly. Never infer ownership of legacy
worktrees, including those for existing chats. Keep persistent deployments,
databases and recordings outside task scratch. Only queue a registered
release after checking its environment and all release conditions below.
Server reporting and archive evidence policies are separate opt-ins.

## One entry point

Run the trusted installed github-flow skill's `scripts/task.py` with Python 3.12+, Git and authenticated gh. Set `$task` to that absolute script path. Run from the primary checkout. Use this same command across repositories when adopting the lifecycle. Check origin, local instructions and host ownership first. Do not start a parallel lifecycle beside a mandatory project adapter.

```powershell
python -B $task start 123-fix
python -B $task register 123-fix --pr 456
python -B $task register 123-fix --disposable report.txt
python -B $task cleanup 123-fix
# Only after all release checks below and explicit authority
python -B $task cleanup 123-fix --apply --released --environment not-created
```

- Start checks both branches as below and prints checkout, scratch directory and exact base. Use a unique key per task. For quickfix use e.g. `quickfix-unique42`, then register `--issue 123 --pr 456` before review. Immediately register every draft. Use one key per PR. For multiple PRs or machines per issue reconcile all resources manually before one combined receipt.
- Keep one-off outputs exclusively in the printed primary `.tmp/<key>/`. Register each disposable file by basename once final. Only flat, regular, single-link files matching recorded SHA-256 are eligible. Unknown files, nested directories or changes require inspection. Do not put credentials, user data or persistent environments here.
- The checkout normally lives at `.worktrees/<key>/`. In enrolled projects use the Windows handoff below. Only when the host explicitly requires a managed location, record that requirement, check for existing work and use `start 123-fix --codex --host-required` and attach the printed path to the chat. The flag attests a host requirement. Delay, backlog, or a previous chat using Codex is not such a requirement. Never duplicate a prepared checkout. Always find it via primary `.worktrees/<key>.json`. Keep this local record for retries. Never commit it, copy it between clones or reuse a completed key. After interrupted creation or a legacy lock, inspect the actual refs, record, directory and running processes before any repair.
- Plan is read-only. Fetch beforehand if remote-tracking refs may lag. Only after verifying done, exclusive use, no protected/shared branch, no other PR resources, no unrecorded leftovers and full authority, pass `--released`. This is the operator's attestation, not automatic process detection. Release managed folders through their host first, subject only to the [legacy exception](#one-time-release-of-an-unadopted-legacy-git-worktree). Never force removal. Choose `--environment not-created`, `removed` after separate verified teardown, or `retained` only for an agreed persistent environment.
- Apply synchronizes main and smoke, verifies closure and merged PR, removes eligible resources and posts the current cycle receipt as the authenticated trusted user. Read back the issue. If blocked, record the reason per the contract below and retry after resolution. For legacy/unregistered work, no-code, transfers, detached active chats or ambiguous cases use the manual checks below. Never post success for partial work. A completed record prevents reusing the key. See [Windows retries](#windows-retries-after-release) for explicit opt-in.

## Independent Windows preparation (AGF pilot only)

For operators outside a mandatory host, run the trusted installed script
from the clean AGF primary checkout after project preparation. Never use
this route to bypass a host creation or attachment requirement. Do not
enqueue from repository content, GitHub comments or an untrusted clone.

Run install-cleanup.ps1 with -PrepareRoot (Get-Location).Path and
-PythonPath set to the standalone Python of AGF cleanup. Inspect the
definition, then repeat with -Install once to register the separate
on-demand AGF prepare task. This does not replace AGF cleanup.

~~~powershell
$owner = [guid]::NewGuid().ToString('N') # retain for this task only
python -B $task request 123-fix --owner $owner
Start-ScheduledTask -TaskName 'AGF prepare'
# Wait for the worker to finish and inspect the record before editing.
Get-Content .worktrees/123-fix.json
~~~

The worker processes pending requests from this primary only. Check
state active, reservation held by your exact owner ID, no remaining
.request, the registered path and HEAD against base before accepting
the directory. Use explicit working directories. No chat attachment
is needed for this independent route. Register PR and disposable files
as usual. The ID coordinates cooperating clients under one Windows
account, not access control. Never borrow another client's ID.
A stale or interrupted reservation needs manual investigation. No TTL.
After all consumers have finished, relinquish the directory permanently:

~~~powershell
python -B $task release 123-fix --owner $owner
python -B $task cleanup 123-fix
# Only after accepted closure and all release checks, for no environment:
python -B $task cleanup 123-fix --queue --released --environment not-created
~~~

AGF cleanup retries independently. Release alone does not authorize deletion.
To roll back, stop submitting requests, let preparation finish, disable
AGF prepare, inspect pending requests and finish reservations with this
version before downgrading. Older scripts do not enforce reservations.

## Windows preparation from confirmed handoffs

Use one trusted Windows machine. After promotion, deploy the controller
with scheduling enabled first. Verify the service account can read the
workspace_ready table. Check the installed task.py ready_snapshot()
through the scheduled user's existing mikrus SSH alias (BatchMode,
pinned host key, no prompts). Only confirmed trusted agent-ready FLOW
handoffs for enrolled repositories are eligible. Pending generations, uncertain writes,
errors and closed issues do not qualify. An existing handoff can qualify
at the next reconciliation. Never manufacture a transition or use this
worker to bypass host worktree or attachment rules.

From the prepared AGF primary, preview the installed install-cleanup.ps1
with -PrepareRoot (Get-Location).Path, -WatchReady and -PythonPath set
to the same standalone interpreter as AGF cleanup. If AGF workspace
requests already exists, confirm the prior action is that interpreter
running the installed task.py watch-once in this checkout. Export its XML
to private scratch for rollback, disable it, wait until idle and unregister
only that task. Register the preview with -Install. Restore the old XML
on failure. Leave AGF cleanup and AGF prepare unchanged.

Every minute poll-ready reads one SSH snapshot when idle, without a
GitHub request. Inspect .worktrees/.ready-status and .ready-last-error
for stage, timestamp and blocked keys. Missing schema or failed SSH
stops preparation. No polling of labels. For explicit owner requests,
run task.py watch-once manually when authorized for all pending labels.
It checks the owner event and open issue and removes workspace-requested
after preparation. Retry the same event after an acknowledgement failure.
Inspect incomplete records and conflicts before retrying.

AGF remains the single scheduler root. Optional enrollment lives outside
all checkouts in the Windows user's ~/.agf-workspaces.json. By default
only AGF is active. Include only enrolled projects, with verified absolute
primary checkout paths. Example:

~~~json
{
  "1444254170": "C:/path/to/autotranskrypcja",
  "1445437304": "C:/path/to/Dydaktyka",
  "1450293166": "C:/path/to/Jedzenie",
  "1465201818": "C:/path/to/Przewodnik UEP",
  "1389497586": "C:/path/to/SEcosystem",
  "1462623765": "C:/path/to/automatyzacje",
  "1177770130": "C:/path/to/Reflex/extensions/onenote"
}
~~~

For VSone, register the extension repository, not its parent workspace.
Check for existing VSone-<number> directories and AGF reservations before
starting work. Claim an AGF checkout only once. Never run the local creation
helper for the same task. Follow VSone instructions for dependencies and
keep the local cleanup helper for worktrees it owns.

For Dydaktyka, Chef (OtisRed/Jedzenie), Przewodnik UEP
(OtisRed/przewodnik-uep), SEcosystem (OtisRed/SEcosystem), Automatyzacje
(OtisRed/automatyzacje) and VSone (OtisRed/VSonenote-plugin), the worker reads each project's open PRs once
per pass only when a new workspace is eligible. A primary checkout can
stay on an older branch. Do not switch it for automatic preparation.
A standalone Refs #N line blocks a duplicate even on an unnumbered branch.
The first claim repeats this check in case a PR appeared while waiting.
Inspect the PR and handoff if the issue appears in blocked. Unlinked
work in an unnumbered checkout still requires a manual check.
Use task.py project first. Check for older worktrees, local changes,
and occupied main or smoke needing synchronization. Bring occupied refs
up to date separately when safe. The worker refuses to update an occupied
ref in the additional repository. Do not start a transcription queue,
inspect recordings or change the runtime to prepare a checkout.
Never source local paths from issue text. Disable new requests at source
and settle reservations before removing the mapping. A disabled project
cannot claim or release through this route.

Each repository has its own ignored task records and reservations.
The snapshot groups by repository ID before looking up issue numbers.
Use claim and release from the corresponding primary. Manual labels and
request/prepare remain AGF only. A matching number in a legacy checkout
name or branch is a reason to inspect before creating another directory.
Missing roots and origin mismatches are reported in blocked. Fix the
mapping instead of copying a record to another repository.

Up to three unclaimed workspaces wait per project, with a fleet budget
of eight for automatic preparation. A confirmed
handoff uses <issue>-ready-<commentID>. A label uses <issue>-workspace.
After 24 hours only untouched, unpublished automatic workspaces with
empty scratch and unchanged base may expire. Keep their completion
records to suppress replay. Label reservations do not expire.

For each issue, including a batch, submit the authorized [FLOW] handoff to
`agent-ready` before creating a branch. Wait for confirmation and a completed
Windows poll that started after confirmation. A poll may take several minutes.
Look in the registered primary for `.worktrees/<issue>-ready-<commentID>.json`.
Check the grant and ready reservation, claim and verify HEAD against fresh
origin/smoke. Stop on a held reservation or stale base. Do not start a copy.

If missing, inspect AGF workspace requests, the **AGF primary's**
`.worktrees/.ready-status` and `.ready-last-error`, the project mapping,
capacity, existing records, branches and linked PRs. Wait for a running
poll or resolve the blocker. Never fall back to manual start because of a
timeout. Issue-less quickfix work keeps its separate procedure.

Where the host permits using a prepared checkout, claim before editing:

~~~powershell
$owner = [guid]::NewGuid().ToString('N')
python -B $task claim 123-ready-456 --owner $owner
~~~

Keep this owner ID. Claim rechecks the handoff and fetches main and smoke.
Only an untouched, waiting checkout can fast-forward. Confirm the printed
path and origin/smoke SHA. Register, release and clean up as above.
Disable-ScheduledTask -TaskName 'AGF workspace requests' stops polling.
Resolve outstanding reservations before reverting the installed skill.

## Before creating a task worktree

1. Verify the origin repository. Fetch main and smoke in one operation and record the full SHAs of refs/remotes/origin/main and refs/remotes/origin/smoke. Stop if the fetch or either remote ref is unavailable.
2. Compare each local branch with its fetched counterpart. An equal branch needs no write, including a dirty main whose commit already matches. For a branch that is strictly behind and checked out, first confirm that checkout is clean, then fast-forward it with git merge --ff-only using the fetched SHA. For a branch that is behind and unoccupied, recheck the worktree registry and use git update-ref with its expected old SHA. A missing, unoccupied local branch can be created as a tracking branch from the fetched ref once its SHA matches the recorded value. If either branch is ahead, diverged, dirty and needs an update, unavailable, or changes during verification, report the discrepancy and stop before creating the worktree. Preserve existing edits and commits.
3. Re-read both local and remote-tracking refs and confirm they match the recorded SHAs for their respective branches. Create the worktree from the exact recorded origin/smoke SHA using the applicable worktree tool, then verify the new worktree HEAD equals that SHA.

Before first use verify both directories are untracked and ignored. Start adds missing local rules to Git info/exclude. Prefer anchored /.worktrees/ and /.tmp/ entries in the project .gitignore for all clones.

When an issue reaches verified `done`, promptly inspect its associated worktree, not every worktree in the repository. A PR merge, passing CI, age, or an old snapshot alone is not `done`. Re-read the live issue/Project state, PR and branch relationship; a failed read is unknown. Confirm the registry and exact canonical path, repository ownership, no lock, no running consumer, clean tracked and untracked state, no unpreserved work or unique commits, and integration/preservation of the branch. Check ignored files and junctions too: normal `git status` can miss user data. Treat secrets, user-created files, unknown ignored data, unverified status, dirty or locked worktrees, active PRs and active consumers as needs-review; do not delete them merely because the issue says done.

If the worktree is clean, fully integrated, inactive and any ignored data is proven disposable or preserved, use the project's existing authorized worktree lifecycle owner; otherwise use `git worktree remove <exact-path>` without `--force` under the appropriate authority. Re-read state immediately before removal and verify the worktree registry and directory after it. Never recursively delete the directory directly, prune unrelated registrations, detach a junction's target, or broaden an uncertain selection. If validation or removal fails, stop and report the specific reason. The active-chat case below can release a verified branch while the host keeps the folder. Schedule or hook-based cleanup is not implied by this instruction.

For VSone, establish the owner from the records before acting. Match the
repository, issue, branch and path against `git worktree list --porcelain`.
For a matching AGF task record, check its reservation and use only AGF
claim, register, release and queued cleanup. For a checkout recorded by
`agent:worktree`, use only the local procedure supported by that checkout
after confirmed `done`. Include the former external root in the inventory.
If ownership is missing, conflicting or preparation is pending, stop and
resolve it before creating or cleaning anything. Never adopt old directories
or run both procedures for the same task.

The local VSone adapter's cleanup checks that the worktree branch is an ancestor of `smoke`. A squash or rebase merge may leave the branch outside that ancestry and therefore require manual review even when its changes are integrated. Preserve the branch and do not bypass the guard; when the repository permits it, retain branch ancestry during merge if later automatic cleanup is intended.

## At closure after merge to smoke

1. Verify the PR was merged into this repository's smoke. Record its head repository, task branch and full merged PR head SHA. Fetch origin/smoke. In the clean checkout actually on smoke, run `git pull --ff-only origin smoke`. If smoke is not checked out, create the local tracking branch when missing, or fast-forward the unoccupied local ref with an expected-old-SHA update after verifying ancestry and rechecking the worktree registry. Verify local smoke equals the freshly fetched origin/smoke. Preserve local changes or divergence and report any remaining step.
2. Apply the done and worktree checks above. Only retire the same-repository task branch when the recorded PR head is an ancestor of origin/smoke and each existing task ref still matches that head. Exclude main, smoke, protected, shared and promotion branches, branches used by another worktree or open PR (including as its base), and forks. Preserve ambiguous squash/rebase cases for review.
3. Release the task branch by archiving or removing its worktree, or use the active-chat procedure below when Codex protects its own primary worktree. Once the branch is no longer checked out, delete the exact remote ref with an explicit lease: `git push --force-with-lease=refs/heads/<task>:<merged-PR-head-SHA> origin :refs/heads/<task>`. For the verified local branch use a compare-and-delete against the same SHA (`git update-ref -d refs/heads/<task> <merged-PR-head-SHA>`) after rechecking that it is unoccupied. A changed tip or rejected deletion ends that attempt. An already absent ref is complete. Verify local and remote absence and smoke equality; report any retained ref and reason.

## Release a merged branch while the chat still uses its worktree

Use this path only for the active chat’s own Codex-managed worktree when the host protects it from archival and continued access to the folder is needed. First apply the closure and branch checks above. Require a clean index and worktree, including an explicit check of untracked and ignored data, no running operations or other consumers, and HEAD exactly at the verified merged PR head. Keep unknown files or a changed ref for review.

1. Record the canonical checkout path, full HEAD SHA and tree. In that exact checkout run `git switch --detach <verified-merged-PR-head-SHA>` without force. Recheck the same path, SHA, tree and clean status. Confirm the chat still points to the same checkout and the Git registry no longer lists the task branch as checked out. Stop if any check fails.
2. Use the same exact-ref deletion with a lease and compare-and-delete as above. Read back local and remote absence and the equality of `smoke` with `origin/smoke`. Record branch deletion separately from worktree archival. While Codex still protects the checkout, report `Worktrees: blocked` and, after verification, `Branches: removed`.
3. Keep the detached checkout available for reading. Start the next implementation in its own task worktree from fresh `smoke`. When the host later releases the old folder, archive it with Codex and update the cleanup proof. The same-commit detach is not a way to remove or move a host-protected folder.

The [AGF #338 pilot](https://github.com/OtisRed/agent-github-flow/issues/338#issuecomment-7272905971) proved the branch release and preserved chat access. Archival remained pending.

## Potwierdzenie sprzątania dla archiwizacji

Po zakończeniu prac przeprowadź odczyt na tej samej maszynie, na której
znajdowały się worktree lub jednorazowe artefakty. Zapisz w komentarzu issue
wynik zgodnie z sekcją „Potwierdzenie sprzątania przed archiwizacją” w
`docs/controller-deployment-profile.md` repozytorium Agent GitHub Flow.
Jeśli krok jest nierozstrzygnięty, zgłoś `blocked`. Zachowane trwałe środowisko
wymaga jawnej decyzji. Nie wklejaj do publicznej karty ścieżek, nazw prywatnych
plików ani wartości poświadczeń.

## Codex worktree records

After every attachment attempt, record the observed result from the trusted
skill. Use the same key as start. Record pending while waiting and update it
after confirmation. Use failed for an explicit rejection (including a full
attachment list), unknown if the result cannot be established.

```powershell
python -B $task register 123-fix --attachment attached
```

- created_by=git records creation by this helper. The managed flag indicates
  a protected Codex location. It does not prove that the host adopted it.
  The attachment field records only the last reported outcome for this chat.
  Older records without these fields are unknown. No outcome grants deletion.
- Only a missing directory **and** no matching path or branch in the Git
  worktree registry establish absence. The plan reports host_release as
  waiting or absent for Codex locations. Cleanup records absence when it
  proceeds. Detached, locked, dirty, reused and ambiguous paths stay blocked.
- Never interrupt, switch, archive or unlink a chat to unblock a retry. Do
  not infer release from elapsed time, process lists or missing attachments.
  Use host release except for the narrow manual exception below. Leave the approval in place only while
  it remains valid. Do not edit records or tickets to bypass these checks.

### One-time release of an unadopted legacy Git worktree

This exception is a manual operator decision for one named legacy checkout.
It never changes what the scheduled worker may remove. Never apply it to a
host-created, attached, reserved, or currently used checkout.

1. Require the owner's explicit end-of-work confirmation and separate
   permission for this exact path. Verify Git creation in the original
   record, the host's managed list (including the correct repository),
   available chat directories and attachments, processes, and reservations.
   Missing metadata alone is insufficient. Stop on any conflicting evidence,
   unresolved consumer, or host restriction. Do not manipulate chats.
2. Run the normal cleanup plan. Only host release may be pending. Match
   the existing ticket, closure cycle, merged PR head, local and remote
   branch, and unique Git registration. Verify integration, no dependent PR,
   no lock, nested tree, redirect, or changes including ignored files.
3. With exclusive use, recheck immediately and only if the host permits,
   run ordinary `git worktree remove` from the primary checkout on the exact
   verified path. Never force, prune, unlock, edit records or tickets, or
   retry a denial via another mechanism. Stop on error or partial removal.
4. Verify absence on disk and in Git before allowing the standard queued
   retry to handle branches and receipt. Confirm both refs are gone, the
   ticket is retired and exactly one receipt exists for this closure.
   Do not extend an individual approval to other paths.

## Windows retries after release

One scheduled task serves all participating repositories on this Windows account. Run the trusted installed skill from PowerShell. Use a trusted standalone Python 3.12+ outside WindowsApps. If PATH selects the Store launcher, pass the full interpreter path with `-PythonPath` for preview and installation. Preview first, install once after acceptance. Never point a persistent task at a worktree.

```powershell
$dir = Join-Path $HOME '.codex/skills/github-flow/scripts'
$task = Join-Path $dir 'task.py'
& "$dir/install-cleanup.ps1"
& "$dir/install-cleanup.ps1" -Install
Get-ScheduledTaskInfo -TaskName 'AGF cleanup'
```

For all three scheduled actions pass the console python.exe as -PythonPath.
The installer requires its sibling pythonw.exe and uses that for the scheduler.
After updating the trusted installed skill, preview each action as above.
For existing idle tasks use -UpdateAction instead of -Install with the same
parameters (cleanup, -PrepareRoot for prepare, and -PrepareRoot with -WatchReady
for polling). This changes only the executable of a matching action.
Keep the existing triggers and principal. To roll back, restore the original
python.exe actions before reverting the installed script.

The windowless launcher runs the CLI with CREATE_NO_WINDOW and disconnected
standard streams. Check the last run and most recent failure under
%LOCALAPPDATA%/AGF/last-<action>.json and error-<action>.json for retry,
prepare and poll-ready. These bounded records contain timestamps and status,
not command output. Check queue-status, pending requests and .ready-status
for details. A launch failure before Python starts requires Task Scheduler
diagnostics.

On Windows `cleanup --queue`, `retry` and `queue-status` read the registered AGF cleanup action before accessing the inbox. They automatically switch to the associated console python.exe, even when started through Microsoft Store Python. A missing or mismatched task blocks queue access. Check the action and installed path before retrying. Do not copy tickets by hand. Other operations do not require Task Scheduler.

The scheduler runs at interactive logon and daily at noon, ignores overlapping starts and does not store a password. It runs only the local retry queue. No repository discovery, background scanning of disks, GitHub card archival or automatic authorization from closed issues.

After the owner accepts and closes an issue, verify done, fetch the refs, run the read-only plan and do the release checks above. Prefer immediate cleanup when possible. For an enrolled task with deferred release, record one explicit approval from the primary checkout. Example for a task with no environment:

```powershell
python -B $task cleanup 123-fix --queue --released --environment not-created
```

- Confirm permanent end of work and no live consumers before queuing. A Git lock or a remaining managed checkout postpones deletion. After authorized release (including the legacy exception), the next retry repeats all checks. A chat attachment by itself is not a Git lock. Never reassign a queued checkout or unlock another user's work.
- The private ticket under `%LOCALAPPDATA%\AGF\cleanup` binds the checkout, registered resources, PR head, closure cycle, account and environment. Do not edit tickets. The retry verifies current Git and GitHub state and leaves blocked entries pending. A branch protection change, new closure cycle or changed files require investigation. A sleeping or logged-out computer may delay processing.
- Use `python -I -B $task queue-status` to read current ticket IDs and the
  last retry snapshot (timestamp, ticket ID, task key when verified, reason
  and available binding details). It does not start cleanup. A null snapshot
  means no report yet. Compare the ticket IDs before acting on past failures.
  The local file `%LOCALAPPDATA%/AGF/cleanup-last-retry.json` is a diagnostic
  snapshot only. It never authorizes or schedules work.
- Inspect the printed ticket and the task record on failure. A clean managed checkout awaiting host release remains pending as
  `waiting-host`. Waiting alone exits successfully. A blocked ticket or execution
  error still fails the run, including in a mixed queue. Inspect `waiting_host`
  and `blocked` in the last retry report even after a successful run.
- Run `python -I -B $task queue-status --inspect-local` for a fresh read-only
  snapshot in `local`. It checks registration, reservation, checkout and scratch
  files without GitHub or cleanup. `needs-verification` only means the regular
  retry can proceed to its remaining checks. It is never permission to delete.
  The host must release protected worktrees. Never infer abandonment from a
  quiet chat, a clean diff or a missing attachment. After checking **all** pending releases, `python -I -B $task retry` runs the same queue once. After a successful receipt the ticket disappears. The local completed record remains for idempotent verification.
- To retry one approved entry, get its full ticket ID from `queue-status` and
  run `python -I -B $task retry --ticket <ID>`. It uses the same approval,
  locks, account and cleanup checks as a scheduled retry. It does not process
  other entries or run Docker retention. A blocked entry stays queued. The
  report's `scope` identifies the last attempt and other entries retain their
  prior diagnostics until they are retried. The `stage` on a blocked row
  identifies where it stopped without recording command arguments or output.

- To withdraw approval, disable the task, wait until no retry is running, verify the exact ticket identity and remove only that ticket. Inspect any partial cleanup before resuming. To uninstall, use `Unregister-ScheduledTask -TaskName 'AGF cleanup'`. This does not undo completed cleanup.

## Local Docker Desktop

Prefer the project's shared smoke. Keep shared smoke, persistent data, SonarQube,
research captures and any real session outside automatic teardown. Never run
a global volume or network prune. Do not start Docker for maintenance.

Only for a new disposable SEcosystem or Dydaktyka Compose environment using
the project's standard smoke definition, from the primary checkout after
claiming the task, run once (PowerShell 7):

~~~powershell
$key = '123-example'
$file = ".tmp/$key/docker.json"
$overlay = python -I -B $task docker-overlay $key
if ($LASTEXITCODE) { throw 'Review task registration' }
$overlay | Set-Content -Encoding utf8NoBOM -LiteralPath $file
$name = ($overlay | ConvertFrom-Json).name
python -I -B $task register $key --disposable docker.json
docker --context desktop-linux compose -p $name -f $definition -f $file config --quiet
~~~

Set $definition to the task checkout's deploy/smoke/compose.yml (SEcosystem)
or deploy/local-smoke/compose.yaml (Dydaktyka) and supply the project's
synthetic configuration first. Use the same explicit -p and both -f options
for up and stop, with free local ports. Do not reuse a shared launcher with
a fixed project name. If the port is occupied, use shared smoke or wait.
Never use external or shared mounts for this registration.
Stop only the owned sandbox before release. After owner acceptance, done,
exclusive release and the usual resource checks use cleanup with
--queue --released --environment docker. The retry worker verifies the
ticket and labels, refuses live or shared resources and reports removed
after teardown. If Docker is off, the ticket waits for a later retry.

For housekeeping run task.py docker-plan first. On Windows opt in by creating
an empty file %LOCALAPPDATA%/AGF/docker.enabled next to the cleanup folder.
Remove that file to disable housekeeping. AGF cleanup records docker-last.json.
It inspects local desktop-linux only, reports old stopped containers for review,
and removes unused single-tag project smoke images older than seven days
only with a matching commit and Dockerfile in an enrolled checkout.
Build cache is eligible after seven days with a 2 GB target, not a hard cap.
Legacy containers, volumes and networks require manual ownership checks.

### Cleanup contention and read-only files

Cleanup retries only repository lock acquisition after 0.2, 0.5, 1 and 2 seconds. A busy repository remains queued with its task key. Access and deletion failures remain blocking. On Windows a registered read-only scratch file requires exclusive access, one link, matching file identity and SHA-256. Delete through the verified handle without changing permissions. Never force cleanup of a protected checkout.
