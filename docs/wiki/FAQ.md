# Frequently asked questions

## Does native mode require FCC or other AI clients?

No. [Native mode](../NATIVE_CLAUDE.md) lets a Claude CLI parent coordinate Claude
CLI workers. Other optional clients and profiles are independent choices.

## Does a completed job mean the answer is correct?

No. Process completion, report validity, evidence predicates and independent
acceptance are separate. See [results](../RESULTS.md) and
[evidence contracts](../EVIDENCE_TASK_CONTRACTS.md).

## Can a loop improve a repository forever without supervision?

No general guarantee is possible. Use bounded attempts, explicit acceptance and
stop conditions, retained candidates and periodic host review. The
[campaign guide](../REPOSITORY_MAINTENANCE.md) explains 2/5/300-attempt and
supervised continuous variants without treating a prompt as an autonomous policy.

## Why can npm work in my terminal but fail in the agent?

Those are different process/network contexts. Check the actual failing process
and use the [direct terminal installer](../MODEL_ROUTING.md) if appropriate.
An `ENOTCONN` observation alone does not identify a VPN, firewall or npm bug.

## Is this the GitHub Wiki tab?

This is the wiki stored with the repository. A separate GitHub Wiki requires an
enabled wiki and a plan supporting it for the repository's visibility. See
[export and publication](../WIKI.md); the current private Free-plan repository
can use these pages without changing visibility or buying a plan.
