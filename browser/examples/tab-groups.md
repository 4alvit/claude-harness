Create and verify a temporary group of Google Chrome tabs.

1. Call `browser_status`. If Chrome is disconnected, stop with a blocker and
   refer to `browser/README.md`. Do not bypass permissions.
2. Open exactly two new tabs: `https://example.com` and `https://example.org`,
   both with `groupTitle` set to `🧪 Claude smoke` and color `cyan`. Do not
   change focus.
3. Call `browser_tabs` with scope `owned`. Verify that both returned tabs belong
   to one group with the requested name and color. Do not use other tabs.
4. Use `browser_group_update` to rename the group to `✅ Claude smoke` and set
   its color to `green`. Call `browser_tabs` again and verify both properties.
5. Close exactly the two tab IDs created by this task. Call `browser_tabs` and
   verify that they are absent. Do not close any tab you did not create.
6. Return a JSON report following `WORKER_CONTRACT.md`, listing the verified IDs and
   outcomes.

This task does not require DOM access, access to all sites, purchases, downloads,
account sign-in or settings changes. If a mutation has an uncertain outcome,
check `browser_tabs` first; do not blindly create additional tabs.
