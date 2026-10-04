# Verify Chrome tabs and groups

Use only the Chrome MCP tools in the current browser profile. Do not read
personal tabs.

1. Call `browser_status`. If the bridge is disconnected, return `blocked` with
   the exact reason and stop.
2. Create two new inactive tabs: `https://example.com/` and
   `https://developer.chrome.com/docs/extensions/reference/api/tabGroups`.
   Place both in a group named `Claude Harness · check` with color `purple`.
3. Call `browser_tabs` with `scope=owned` and verify both URLs and their shared
   group.
4. Rename that group to `Claude Harness · ready` and set its color to `green`.
   Read your tabs and groups again and verify the result.
5. Leave both tabs open for the user. Return JSON following the contract,
   including the session ID, tab IDs, group ID and observed group name/color.

This check does not require access to page contents. Do not open permission
settings, request access to all sites, or treat missing DOM access as a failure
of tab control. If an action may already have created a tab, inspect your tabs
first; do not blindly repeat the creation.
