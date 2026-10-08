# Virtual environments in Workbench

The optional macOS backend creates dedicated Lima virtual machines using Apple's
Virtualization.framework (`VZ`). Each has its own Linux kernel and filesystem.
It imports a bounded snapshot of a local repository instead of mounting that
repository or the owner's home directory. This is a stronger project boundary
than a Git worktree; it is not network isolation or a multi-tenant security product.

The browser service and its authentication still run on the Mac. Existing host
FCC, OpenCode and agy jobs retain their normal host behavior. A VM project runs
only the explicitly configured anonymous **VM · OpenCode MiMo free** route.
Host subscription credentials are not copied into the guest.

## Install and create a VM

1. Install [Workbench](WORKBENCH.md) and Lima. The reviewed local Lima version is
   2.2.0; the generated template requires at least 2.0.0. Check the installed
   version before using a different release:

   ```bash
   brew install lima
   limactl --version
   ```

   The backend requires macOS on Apple Silicon or Intel with VZ support. It is
   not the Linux remote-deployment backend. No Docker or Colima installation is
   needed, and Workbench does not select their existing environments.
2. In Workbench select a small, committed host repository. Save any changes you
   intend to import in Git first. Select **New VM**, enter a name, and create it.
   The browser starts a background provisioning operation and reports progress
   through the environment's status. Initial provisioning downloads a Linux
   image, packages and the pinned OpenCode executable; allow several minutes.
3. Wait until the environment is **running**. Select its new project entry,
   choose **Open workspace**, then open **Shell**. Run:

   ```bash
   pwd
   uname -s
   ```

   The working directory should be `/home/workbench/workspace` and the system
   should report Linux. The directory contains the selected source commit's
   snapshot, not live files from the Mac.
4. Submit one small job with **VM · OpenCode MiMo free**, or create a
   [bounded plan](WORKBENCH_PLANS.md) using this route for both planning and
   execution. FCC and agy are intentionally unavailable for VM projects.
5. Inspect outputs through the guest terminal, **Read file**, or the command-line
   `read` operation below. The read helper accepts a relative path only inside
   the guest workspace and caps a read at 1 MiB.
   Workbench does not automatically copy changes back to the host repository.
6. Before stopping the VM, end its terminals and cancel or finish its jobs and
   plans. Resolve uncertain jobs after inspection. Select **Stop VM** to preserve
   the guest disk while turning off its computation; **Start VM** boots that same
   environment again. These actions do not create a replacement VM.

There is no destructive Delete action in the browser. At most two environment
records may be created per Workbench instance, including stopped or failed
provisioning records. Inspect and preserve needed files before managing old
Lima instances or archived Workbench state manually.

## What is isolated, copied and allowed

- Each VM receives two virtual CPUs, 2 GiB of memory and a 10 GiB sparse disk.
- The Ubuntu 24.04 image is pinned to the July 5, 2026 release and a SHA-256
  digest for the host architecture. The guest OpenCode 1.18.35 archive also has
  an explicit digest. Provisioning installs ordinary Ubuntu packages from its
  repositories; this is not a fully reproducible package lock.
- The source is `git archive` of committed `HEAD`, bounded to 20 MiB and 10,000
  archive entries. Uncommitted files and Git history are not imported. Symlinks,
  special files, unsafe paths and `.git` entries are rejected rather than
  rewritten. The guest initializes its own Git repository around the snapshot.
- No owner-home or repository mounts, SSH agent forwarding, owner SSH public-key
  loading, automatic guest-port forwarding, copied host proxy environment, or
  owner provider credentials are configured. Lima creates its own private
  connection credentials in Workbench's namespace.
- The guest has ordinary outbound networking for package installation and its
  model provider. It can potentially reach network services available from that
  network. The VM is not an egress firewall or a promise that internal hosts are
  inaccessible. No public web preview is automatically exposed.
- Interactive shells run as the guest's `workbench` user with the normal Lima
  guest administrative facilities. Queued jobs add a systemd user service with
  `NoNewPrivileges`, but this does not isolate hostile jobs from other processes
  belonging to the same guest user. Use separate VMs for separate trust domains.
- The free OpenCode model is pinned for primary and auxiliary agents, sharing
  is disabled, and project configuration and automatic updates are disabled.
  Free availability and provider limits can still change. A model failure never
  silently activates a paid fallback or copies a host subscription into the VM.

## Process lifetime and uncertainty

A guest job has a unique durable ID and runs in a systemd service with a time
limit and cgroup cleanup. Losing its host-side SSH client must not grant
unlimited execution time. Cancellation writes a guest cancellation marker and
stops the guest service; the host needs confirmation before treating cleanup
as complete. If it cannot confirm termination, the original job remains
uncertain and blocks that project. An SSH disconnect does not prove that guest
code stopped.

The guest keeps launch intents and cancellation markers so that a lost
acknowledgement cannot replay the same job. A stopped guest retains files, but
live shells and jobs are not preserved across VM shutdown. Closing a browser
only detaches its terminal; stopping the VM is different.

Provisioning and starting are leased operations. After a server restart, an
interrupted operation is reported for inspection rather than automatically
recreating a VM or repeating provisioning. A failed first provisioning cannot
be repaired merely by clicking Start; inspect the stored error and the actual
Lima state first. The browser prevents power changes while known work or live
terminals remain attached to that environment.

## State paths and command-line inspection

By default the registry is under
`~/.local/state/harness-workbench/environments/`. The separate Lima home is a
short sibling named `vm-<hash>`, derived from that registry path. This avoids the
macOS Unix-socket pathname limit and keeps Workbench away from `~/.lima` and
Colima. Choose a short Workbench state path if a socket-length error occurs.
Moving the registry changes that derived namespace; do not relocate a running
instance as though it were a plain configuration file.

Use the same Python environment and checkout as the Workbench service. Replace
`env-0123456789ab` with an actual ID from `list`, and choose a different
`--state-dir` only for a deliberately separate Workbench instance:

```bash
python -m workbench.environments list
python -m workbench.environments status env-0123456789ab
python -m workbench.environments read env-0123456789ab backoff.py
python -m workbench.environments stop env-0123456789ab
python -m workbench.environments start env-0123456789ab
```

For an owner-operated command-line creation, using a real source path:

```bash
python -m workbench.environments create /absolute/path/to/repository --name 'Small experiment'
```

The CLI is an operator tool; it does not inspect the browser's live job/terminal
registry before a power operation. Prefer browser controls during ordinary use,
and finish known work before issuing the command-line Stop. File reads write
raw bytes to stdout; redirect deliberately when inspecting a binary file.

Remote Linux deployment remains documented in [Workbench](WORKBENCH.md#linux-server-deployment-through-ssh).
It does not provision these Mac VZ guests remotely. See [Validation](VALIDATION.md)
for actual local VM, provider and recovery observations; implementation and
fixture coverage alone do not establish provider readiness.
