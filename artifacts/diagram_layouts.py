"""Bounded, dependency-free SVG layouts for the artifact adapter.

This module validates the entire graph before rendering and never reads or writes
files. Rendering is structural evidence, not a claim of visual verification.
"""

from collections import Counter
import heapq
from html import escape
import math
import unicodedata


LAYOUTS = ("grid", "sequence", "deployment", "changes")
STATUSES = ("unchanged", "added", "removed", "changed")
COLORS = {"unchanged": ("#e0f2fe", "#0369a1"),
          "added": ("#dcfce7", "#166534"),
          "removed": ("#fee2e2", "#991b1b"),
          "changed": ("#fef3c7", "#92400e")}
STATUS_LABELS = {"unchanged": "Unchanged", "added": "+ Added",
                 "removed": "− Removed", "changed": "~ Changed"}


class DiagramValidationError(ValueError):
    """The supplied data cannot be represented by the selected layout."""


def _text(value, limit, name):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise DiagramValidationError(f"{name} must be nonempty text of at most {limit} characters.")
    if any((ord(char) < 32 and char not in "\t\n\r") or
           0xD800 <= ord(char) <= 0xDFFF or ord(char) in (0xFFFE, 0xFFFF)
           for char in value):
        raise DiagramValidationError(f"{name} contains characters invalid in XML.")
    return " ".join(value.split())


def _fields(value, allowed, required, name):
    if not isinstance(value, dict) or set(value) - allowed or required - set(value):
        raise DiagramValidationError(f"Invalid {name} fields; required: {', '.join(sorted(required))}.")


def _phases(item):
    status = item.get("status", "unchanged")
    return {"after"} if status == "added" else {"before"} if status == "removed" else {"before", "after"}


def _change_fields(source, target, name):
    status = source.get("status", "unchanged")
    if not isinstance(status, str) or status not in STATUSES:
        raise DiagramValidationError(f"{name} status must be one of {', '.join(STATUSES)}.")
    target["status"] = status
    if "before_label" in source:
        if status != "changed":
            raise DiagramValidationError("before_label is only valid with status=changed.")
        target["before_label"] = _text(source["before_label"], 70 if name == "Node" else 35,
                                       name + " before_label")
        if not target.get("label"):
            raise DiagramValidationError("A changed label requires a current label as well as before_label.")


def _validate(title, nodes, edges, layout):
    if not isinstance(layout, str) or layout not in LAYOUTS:
        raise DiagramValidationError(f"layout must be one of {', '.join(LAYOUTS)}.")
    title = _text(title, 160, "Title")
    maximum = 6 if layout == "sequence" else 12
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= maximum:
        raise DiagramValidationError(f"Use 1–{maximum} nodes for {layout}.")
    if not isinstance(edges, list) or len(edges) > 24:
        raise DiagramValidationError("Use an array of at most 24 edges.")
    node_fields, edge_fields = {"id", "label"}, {"from", "to", "label"}
    if layout == "deployment":
        node_fields.add("group")
    if layout == "changes":
        node_fields.update(("status", "before_label"))
        edge_fields.update(("status", "before_label"))
    normalized_nodes, normalized_edges, seen = [], [], set()
    for source in nodes:
        _fields(source, node_fields, {"id", "label"}, "node")
        node = {"id": _text(source["id"], 40, "Node ID"),
                "label": _text(source["label"], 70, "Node label")}
        if node["id"] in seen:
            raise DiagramValidationError("Node IDs must be unique after whitespace normalization.")
        seen.add(node["id"])
        if layout == "deployment":
            node["group"] = _text(source.get("group", "Ungrouped"), 40, "Group")
        if layout == "changes":
            _change_fields(source, node, "Node")
        normalized_nodes.append(node)
    if layout == "deployment" and len({node["group"] for node in normalized_nodes}) > 4:
        raise DiagramValidationError("Deployment diagrams support at most four groups.")
    by_id = {node["id"]: node for node in normalized_nodes}
    for source in edges:
        _fields(source, edge_fields, {"from", "to"}, "edge")
        edge = {"from": _text(source["from"], 40, "Edge source"),
                "to": _text(source["to"], 40, "Edge target")}
        if edge["from"] not in seen or edge["to"] not in seen:
            raise DiagramValidationError("Edges must reference known node IDs.")
        if edge["from"] == edge["to"] and layout != "sequence":
            raise DiagramValidationError("Self-messages are supported only by the sequence layout.")
        if "label" in source:
            # An empty optional label was accepted by the original grid layout.
            edge["label"] = "" if source["label"] == "" else _text(source["label"], 35, "Edge label")
        if layout == "changes":
            _change_fields(source, edge, "Edge")
            for phase in _phases(edge):
                if phase not in _phases(by_id[edge["from"]]) or phase not in _phases(by_id[edge["to"]]):
                    raise DiagramValidationError(f"A {edge['status']} edge references an endpoint absent in {phase}.")
        normalized_edges.append(edge)
    return title, normalized_nodes, normalized_edges


def _lines(value, width):
    # Wide East Asian characters consume two approximate character cells.
    # This is a wrapping estimate, not a replacement for inspecting host fonts.
    lines, remaining = [], value
    while remaining:
        cells, end = 0, 0
        for char in remaining:
            size = 0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
            if cells + size > width:
                break
            cells, end = cells + size, end + 1
        if end < len(remaining):
            space = remaining.rfind(" ", 0, end + 1)
            if space > 0:
                end = space
        lines.append(remaining[:end])
        remaining = remaining[end:].lstrip()
    return lines or [""]


def _node_height(nodes, width, changed=False):
    labels = [label for node in nodes for label in (node["label"], node.get("before_label", ""))]
    count = max(len(_lines(label, max(15, int((width - 24) / 9)))) for label in labels)
    return max(110 if changed else 88, 45 + (19 if changed else 0) + (count - 1) * 19)


def _label(value, x, y, width=27, size=16, anchor="start", color="#0f172a"):
    return "".join(f'<text x="{x:g}" y="{y + index * (size + 4):g}" '
                   f'font-family="sans-serif" font-size="{size}" text-anchor="{anchor}" '
                   f'fill="{color}">{escape(line)}</text>'
                   for index, line in enumerate(_lines(value, width)))


def _description(nodes, edges, layout):
    node_names = "; ".join(f"{node['id']}: {node['label']}" +
                           (f" (group {node['group']})" if "group" in node else "") +
                           (f" ({node['status']})" if "status" in node else "")
                           for node in nodes)
    relationships = "; ".join(f"{index}. {edge['from']} to {edge['to']}" +
                               (f": {edge['label']}" if edge.get("label") else "") +
                               (f" ({edge['status']})" if "status" in edge else "")
                               for index, edge in enumerate(edges, 1))
    order = " Messages run top to bottom in the supplied edge order." if layout == "sequence" else " Arrow crossings are not junctions."
    return f"{layout.capitalize()} diagram. {node_names}. Relationships: {relationships or 'none'}.{order}"


def _document(title, nodes, edges, layout, width, height, body):
    title_width = max(24, int((width - 60) / 15))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {height:g}" '
            f'role="img" aria-labelledby="diagram-title diagram-description" data-layout="{layout}">'
            f'<title id="diagram-title">{escape(title)}</title>'
            f'<desc id="diagram-description">{escape(_description(nodes, edges, layout))}</desc>'
            '<defs><marker id="diagram-arrow" viewBox="0 0 10 10" refX="9" refY="5" '
            'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            '<path d="M 0 0 L 10 5 L 0 10 z" fill="#475569"/></marker></defs>'
            f'<rect width="{width:g}" height="{height:g}" fill="#f8fafc"/>' +
            _label(title, 30, 42, title_width, 24) + body + '</svg>')


def _top(title, width):
    return 70 + (len(_lines(title, max(24, int((width - 60) / 15)))) - 1) * 28


def _node(node, box, phase=None):
    x, y, width, height = box
    status = node.get("status", "unchanged")
    fill, stroke = COLORS[status]
    label = node.get("before_label", node["label"]) if phase == "before" else node["label"]
    attrs = f' data-phase="{phase}"' if phase else ""
    result = (f'<g data-node="{escape(node["id"], quote=True)}"{attrs}>'
              f'<title>{escape(node["id"] + ": " + label)}</title>'
              f'<rect x="{x:g}" y="{y:g}" width="{width:g}" height="{height:g}" '
              f'rx="8" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>')
    status_height = 0
    if phase:
        result += _label(STATUS_LABELS[status], x + 12, y + 20, 30, 11, color=stroke)
        status_height = 19
    result += _label(label, x + 12, y + 27 + status_height,
                     max(15, int((width - 24) / 9)), 15)
    return result + '</g>'


def _arrow(edge, index, path, label_x, label_y, phase=None, label_width=30, sequence=False):
    status = edge.get("status", "unchanged")
    label = edge.get("before_label", edge.get("label", "")) if phase == "before" else edge.get("label", "")
    attrs = f' data-phase="{phase}"' if phase else ""
    if sequence:
        attrs += f' data-order="{index}"'
    else:
        attrs += f' data-edge-index="{index}"'
    dashed = ' stroke-dasharray="7 4"' if status == "removed" else ""
    # Graph edges carry compact references to the complete register below the
    # graph. This keeps long labels out of the narrow gaps between node boxes.
    caption = f"{index}. {label}" if sequence and label else str(index)
    lines = _lines(caption, label_width)
    background_width = min(label_width, max(map(len, lines))) * 7.3 + 12
    return (f'<g data-edge-from="{escape(edge["from"], quote=True)}" '
            f'data-edge-to="{escape(edge["to"], quote=True)}"{attrs}>'
            f'<title>{escape(str(index) + ". " + edge["from"] + " to " + edge["to"] + ": " + label)}</title>'
            f'<path d="{path}" stroke="{COLORS[status][1]}" stroke-width="2" '
            f'fill="none" marker-end="url(#diagram-arrow)"{dashed}/>'
            f'<rect x="{label_x - background_width / 2:g}" y="{label_y - 13:g}" '
            f'width="{background_width:g}" height="{len(lines) * 17:g}" rx="3" fill="#f8fafc"/>' +
            _label(caption, label_x, label_y, label_width, 13, anchor="middle", color="#334155") + '</g>')


def _register(nodes, edges, y, width):
    if not edges:
        return "", y
    result = _label("Relationships — arrow crossings are not junctions", 30, y + 20,
                    max(25, int((width - 60) / 9)), 15)
    y += 60
    by_id = {node["id"]: node for node in nodes}
    line_width = max(25, int((width - 60) / 8))
    for index, edge in enumerate(edges, 1):
        source, target = by_id[edge["from"]], by_id[edge["to"]]
        label_key = "before_label" if edge.get("status") == "removed" else "label"
        source_label, target_label = source.get(label_key, source["label"]), target.get(label_key, target["label"])
        caption = f"{index}. {source_label} → {target_label}"
        if edge.get("label"):
            caption += ": " + edge["label"]
        if "status" in edge:
            caption += " [" + STATUS_LABELS[edge["status"]] + "]"
        if "before_label" in edge:
            caption += " (before: " + edge["before_label"] + ")"
        result += _label(caption, 30, y, line_width, 13, color="#334155")
        y += len(_lines(caption, line_width)) * 17 + 9
    return result, y + 20


def _route(positions, edge, index):
    """Route an orthogonal arrow around node interiors on a bounded grid.

    The grid has at most 50 coordinates on each axis. A deterministic A* search
    minimizes path length; edge-specific margins separate otherwise coincident
    routes. Crossings between arrows remain possible and are not junctions.
    """
    source, target = positions[edge["from"]], positions[edge["to"]]
    x1, y1, w1, h1 = source
    x2, y2, w2, h2 = target
    a, b = (x1 + w1 / 2, y1 + h1 / 2), (x2 + w2 / 2, y2 + h2 / 2)
    dx, dy = b[0] - a[0], b[1] - a[1]
    margin = 12 + index * 0.35
    if abs(dx) >= abs(dy):
        first_port = (x1 + w1 if dx > 0 else x1, a[1])
        last_port = (x2 if dx > 0 else x2 + w2, b[1])
        start = (first_port[0] + (margin if dx > 0 else -margin), first_port[1])
        end = (last_port[0] + (-margin if dx > 0 else margin), last_port[1])
    else:
        first_port = (a[0], y1 + h1 if dy > 0 else y1)
        last_port = (b[0], y2 if dy > 0 else y2 + h2)
        start = (first_port[0], first_port[1] + (margin if dy > 0 else -margin))
        end = (last_port[0], last_port[1] + (-margin if dy > 0 else margin))
    xs = sorted({start[0], end[0]} | {v for x, _, w, _ in positions.values() for v in (x - margin, x + w + margin)})
    ys = sorted({start[1], end[1]} | {v for _, y, _, h in positions.values() for v in (y - margin, y + h + margin)})
    origin, destination = (xs.index(start[0]), ys.index(start[1])), (xs.index(end[0]), ys.index(end[1]))

    def clear(p, q):
        for x, y, w, h in positions.values():
            if p[0] == q[0] and x < p[0] < x + w and max(p[1], q[1]) > y and min(p[1], q[1]) < y + h:
                return False
            if p[1] == q[1] and y < p[1] < y + h and max(p[0], q[0]) > x and min(p[0], q[0]) < x + w:
                return False
        return True

    queue, costs, previous = [(0, 0, origin)], {origin: 0}, {}
    while queue:
        _, cost, current = heapq.heappop(queue)
        if cost != costs[current]:
            continue
        if current == destination:
            break
        ix, iy = current
        p = (xs[ix], ys[iy])
        for nx, ny in ((ix - 1, iy), (ix + 1, iy), (ix, iy - 1), (ix, iy + 1)):
            if not (0 <= nx < len(xs) and 0 <= ny < len(ys)):
                continue
            q = (xs[nx], ys[ny])
            new_cost = cost + abs(p[0] - q[0]) + abs(p[1] - q[1])
            neighbor = (nx, ny)
            if new_cost >= costs.get(neighbor, math.inf) or not clear(p, q):
                continue
            costs[neighbor], previous[neighbor] = new_cost, current
            heapq.heappush(queue, (new_cost + abs(q[0] - end[0]) + abs(q[1] - end[1]), new_cost, neighbor))
    if destination not in costs:
        raise DiagramValidationError("No clear route was found; split this diagram into smaller views.")
    points, current = [], destination
    while True:
        points.append((xs[current[0]], ys[current[1]]))
        if current == origin:
            break
        current = previous[current]
    points.reverse()
    # Fixed perpendicular stubs keep arrowheads visibly pointed into the target
    # instead of arriving tangentially along a node's border.
    points = [first_port, *points, last_port]
    reduced = [points[0]]
    for point, following in zip(points[1:-1], points[2:]):
        prior = reduced[-1]
        if not (prior[0] == point[0] == following[0] or prior[1] == point[1] == following[1]):
            reduced.append(point)
    reduced.append(points[-1])
    longest = max(zip(reduced, reduced[1:]), key=lambda segment: abs(segment[0][0] - segment[1][0]) + abs(segment[0][1] - segment[1][1]))
    path = "M " + " L ".join(f"{x:g} {y:g}" for x, y in reduced)
    return path, (longest[0][0] + longest[1][0]) / 2, (longest[0][1] + longest[1][1]) / 2 - 10


def _grid(title, nodes, edges):
    # Reserve a routing band below the title, including number-label height.
    width, top = 990, _top(title, 990) + 40
    node_height = _node_height(nodes, 250)
    row_height = node_height + 67
    positions = {node["id"]: (40 + index % 3 * 320, top + index // 3 * row_height, 250, node_height)
                 for index, node in enumerate(nodes)}
    body = "".join(_arrow(edge, index, *_route(positions, edge, index))
                   for index, edge in enumerate(edges, 1))
    body += "".join(_node(node, positions[node["id"]]) for node in nodes)
    register, height = _register(nodes, edges, top + math.ceil(len(nodes) / 3) * row_height, width)
    return width, height, body + register, {}


def _sequence(title, nodes, edges):
    width = max(380, len(nodes) * 260 + 80)
    top = _top(title, width)
    node_height = max(90, _node_height(nodes, 220))
    message_spacing = 110
    bottom = top + node_height + 50 + max(1, len(edges)) * message_spacing
    centers = {node["id"]: 170 + index * 260 for index, node in enumerate(nodes)}
    body = ""
    for node in nodes:
        x = centers[node["id"]]
        body += (f'<path d="M {x:g} {top + node_height:g} L {x:g} {bottom - 20:g}" '
                 'stroke="#94a3b8" stroke-dasharray="5 5"/>')
        body += _node(node, (x - 110, top, 220, node_height))
    for index, edge in enumerate(edges, 1):
        x1, x2 = centers[edge["from"]], centers[edge["to"]]
        y = top + node_height + 85 + (index - 1) * message_spacing
        if x1 == x2:
            path = f"M {x1:g} {y:g} L {x1 + 80:g} {y:g} L {x1 + 80:g} {y + 28:g} L {x1:g} {y + 28:g}"
            label_x, label_width = x1 + 53, 24
        else:
            path, label_x, label_width = f"M {x1:g} {y:g} L {x2:g} {y:g}", (x1 + x2) / 2, 30
        caption = f"{index}. {edge['label']}" if edge.get("label") else str(index)
        label_y = y - 11 - (len(_lines(caption, label_width)) - 1) * 17
        body += _arrow(edge, index, path, label_x, label_y, label_width=label_width, sequence=True)
    return width, bottom, body, {"message_order": "input_edges", "participants": len(nodes)}


def _deployment(title, nodes, edges):
    groups = list(dict.fromkeys(node["group"] for node in nodes))
    width = len(groups) * 370 + 50
    top = _top(title, width)
    node_height = _node_height(nodes, 250)
    row_height = node_height + 42
    group_header = max(95, 55 + max(len(_lines(group, 34)) for group in groups) * 20)
    height = top + group_header + 15 + max(Counter(node["group"] for node in nodes).values()) * row_height
    positions, counts, body = {}, Counter(), ""
    for index, group in enumerate(groups):
        x = 30 + index * 370
        body += (f'<g data-group="{escape(group, quote=True)}"><title>{escape(group)}</title>'
                 f'<rect x="{x}" y="{top}" width="340" height="{height - top}" '
                 'rx="10" fill="#f1f5f9" stroke="#94a3b8"/>')
        body += _label(group, x + 20, top + 27, 34, 16) + '</g>'
    for node in nodes:
        group = node["group"]
        positions[node["id"]] = (75 + groups.index(group) * 370, top + group_header + counts[group] * row_height, 250, node_height)
        counts[group] += 1
    body += "".join(_arrow(edge, index, *_route(positions, edge, index))
                    for index, edge in enumerate(edges, 1))
    body += "".join(_node(node, positions[node["id"]]) for node in nodes)
    register, height = _register(nodes, edges, height + 30, width)
    return width, height, body + register, {"groups": groups}


def _changes(title, nodes, edges):
    width, top = 1180, _top(title, 1180)
    node_height = _node_height(nodes, 235, changed=True)
    row_height = node_height + 60
    height = top + 110 + math.ceil(len(nodes) / 2) * row_height
    body, counts = "", {}
    for phase_index, phase in enumerate(("before", "after")):
        x = 30 + phase_index * 580
        body += (f'<g data-panel="{phase}"><rect x="{x}" y="{top}" width="550" '
                 f'height="{height - top - 30}" rx="10" fill="#f1f5f9" stroke="#94a3b8"/>')
        body += _label(phase.capitalize(), x + 20, top + 30, 30, 20)
        positions = {node["id"]: (x + 25 + index % 2 * 265, top + 85 + index // 2 * row_height, 235, node_height)
                     for index, node in enumerate(nodes) if phase in _phases(node)}
        visible_edges = [(index, edge) for index, edge in enumerate(edges, 1) if phase in _phases(edge)]
        body += "".join(_arrow(edge, index, *_route(positions, edge, index), phase=phase, label_width=26)
                        for index, edge in visible_edges)
        body += "".join(_node(node, positions[node["id"]], phase) for node in nodes if phase in _phases(node))
        body += '</g>'
        counts[phase] = {"nodes": len(positions), "edges": len(visible_edges)}
    register, height = _register(nodes, edges, height, width)
    return width, height, body + register, {"phases": counts}


def render_diagram(*, title, nodes, edges, layout="grid"):
    """Return ``(svg_markup, structural_metadata)`` without any filesystem I/O.

    Validation errors are always DiagramValidationError. Unknown layout-specific
    fields fail closed instead of being silently discarded. Graphical crossings
    are not inferred connections; each supplied edge retains its source/target.
    """
    title, nodes, edges = _validate(title, nodes, edges, layout)
    renderer = {"grid": _grid, "sequence": _sequence, "deployment": _deployment, "changes": _changes}[layout]
    width, height, body, extra = renderer(title, nodes, edges)
    markup = _document(title, nodes, edges, layout, width, height, body)
    return markup, {"layout": layout, "nodes": len(nodes), "edges": len(edges),
                    "width": width, "height": height, "javascript_bytes": 0,
                    "visually_verified": False, **extra}
