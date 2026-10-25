# Operations and recovery

Use [maintenance](../MAINTENANCE.md) for routine commands and
[troubleshooting](../TROUBLESHOOTING.md) for symptom-specific recovery.

- Lost dispatch acknowledgement: inspect the original job/key and its evidence.
  Do not create a new idempotency key just to retry a potentially executed action.
- Stale MCP connection: compare runtime identity from the affected client and
  follow [client reconnection](../INSTALLATION.md#reconnect-the-parent-mcp-client).
- Native authentication failure: inspect Claude authentication; starting an FCC
  proxy cannot repair a native-only account.
- Local model: follow [the explicit lifecycle](../LOCAL_MODELS.md). It is not
  started or downloaded by ordinary harness setup.
- Optional gateway: follow [routing installation and recovery](../MODEL_ROUTING.md).
  The direct terminal installer retains logs and runs synthetic checks. A build,
  a healthy process and a successful real model task are separate checks.

- Optional [Browsentic](../BROWSENTIC.md): install the pinned runtime separately, pair the intended browser, select the explicit profile and inspect uncertain page effects before retrying.

Preserve `.state`, retained runs and referenced artifacts before repair. A backup
of a database alone may omit candidate code or evidence needed to interpret it.
Review [installation backups and upgrades](../INSTALLATION.md) before replacing
source used by existing clients.
