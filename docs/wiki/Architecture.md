# Architecture

The [architecture manual](../ARCHITECTURE.md) explains component ownership,
state, context admission, platform support and upgrade boundaries.

```mermaid
flowchart TD
    Parent["Parent CLI: Claude, Codex, OpenCode or agy"] --> MCP["MCP coordinator"]
    Browser["Authenticated browser"] --> UI["Workbench"]
    MCP --> Task["Bounded task: tools, context, time and turns"]
    UI --> Task
    Task --> Native["Native Claude CLI"]
    Task --> FCC["FCC and selected route"]
    Native --> Evidence["Retained run evidence"]
    FCC --> Evidence
    Evidence --> Review["Independent host checks and review"]
```

This is a component map, not a shared database: the MCP coordinator and Workbench
keep separate job stores. The linked SVG diagrams provide more detail and work
without Mermaid support.

- [Component diagram](../assets/architecture.svg)
- [Delivery and review loop](../assets/delivery-cycle.svg)
- [Illustrative context budget](../assets/context-budget.svg)
- [Measured UI payload comparison](../UI_PERFORMANCE.md)
- [Browser observation and action guards](../BROWSER_EFFICIENCY.md)
- [Exact coordinator contracts](../COORDINATOR_API.md)
- [Runtime identity and operation registry](../OPERATIONS_AND_RUNTIME.md)
- [Model routing and observation limits](../MODEL_ROUTING.md)
- [Provider discovery and qualification](../PROVIDER_CANDIDATES.md)

The coordinator and Workbench use separate stores. Native Claude and FCC are
distinct execution routes. Optional local inference and gateway routes do not
replace the default backend. Independent acceptance belongs to the host, after
execution evidence and checks have been inspected.
