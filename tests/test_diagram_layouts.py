"""Semantic and boundary tests for the dependency-free diagram renderer."""

import copy
import importlib.util
import json
from pathlib import Path
import re
import unittest
import xml.etree.ElementTree as ET


SPEC = importlib.util.spec_from_file_location(
    "harness_diagram_layouts", Path(__file__).resolve().parents[1] / "artifacts" / "diagram_layouts.py")
DIAGRAMS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DIAGRAMS)
SVG = "{http://www.w3.org/2000/svg}"

# These deliberately small fixtures can also be rendered to SVG for independent
# visual inspection. They are test data, not claims of visual verification.
EXAMPLES = {
    "grid": {"title": "Review before delivery", "nodes": [
        {"id": "request", "label": "Requested change"},
        {"id": "worker", "label": "Scoped worker"},
        {"id": "review", "label": "Independent acceptance"}],
        "edges": [{"from": "request", "to": "worker", "label": "Implement"},
                  {"from": "worker", "to": "review", "label": "Evidence"},
                  {"from": "review", "to": "request", "label": "Needs correction"}]},
    "sequence": {"title": "Delegation and evidence", "nodes": [
        {"id": "parent", "label": "Coordinator"}, {"id": "worker", "label": "FCC worker"},
        {"id": "store", "label": "Evidence store"}],
        "edges": [{"from": "parent", "to": "worker", "label": "Dispatch scoped task"},
                  {"from": "worker", "to": "worker", "label": "Validate result"},
                  {"from": "worker", "to": "store", "label": "Write immutable evidence"},
                  {"from": "worker", "to": "parent", "label": "Return bounded summary"}]},
    "deployment": {"title": "Telemetry deployment", "nodes": [
        {"id": "meter", "label": "Energy meter", "group": "Local network"},
        {"id": "mqtt", "label": "MQTT broker", "group": "Local network"},
        {"id": "api", "label": "Read-only API", "group": "Service host"},
        {"id": "ui", "label": "Tariff editor", "group": "Browser"}],
        "edges": [{"from": "meter", "to": "mqtt", "label": "Measurements"},
                  {"from": "mqtt", "to": "api", "label": "Scoped subscription"},
                  {"from": "api", "to": "ui", "label": "Validated data"}]},
    "changes": {"title": "Add a verified evidence store", "nodes": [
        {"id": "parent", "label": "Coordinator"},
        {"id": "worker", "label": "Scoped worker", "before_label": "Worker", "status": "changed"},
        {"id": "log", "label": "Unbounded log", "status": "removed"},
        {"id": "store", "label": "Evidence store", "status": "added"}],
        "edges": [{"from": "parent", "to": "worker", "label": "Dispatch"},
                  {"from": "worker", "to": "log", "label": "Raw output", "status": "removed"},
                  {"from": "worker", "to": "store", "label": "Bounded retrieval", "status": "added"}]},
}


class DiagramLayoutsTests(unittest.TestCase):
    def render(self, layout="grid", **changes):
        example = copy.deepcopy(EXAMPLES[layout])
        example.update(changes)
        markup, metadata = DIAGRAMS.render_diagram(layout=layout, **example)
        return ET.fromstring(markup), markup, metadata

    def test_all_layouts_are_accessible_static_and_deterministic(self):
        allowed_tags = {"svg", "title", "desc", "defs", "marker", "path", "rect", "text", "g"}
        for layout in DIAGRAMS.LAYOUTS:
            with self.subTest(layout=layout):
                root, markup, metadata = self.render(layout)
                self.assertEqual(root.tag, SVG + "svg")
                self.assertEqual(root.attrib["role"], "img")
                labels = root.attrib["aria-labelledby"].split()
                self.assertTrue(all(root.find(f".//*[@id='{identifier}']") is not None for identifier in labels))
                self.assertEqual(metadata["layout"], layout)
                self.assertEqual(metadata["javascript_bytes"], 0)
                self.assertFalse(metadata["visually_verified"])
                self.assertLess(len(json.dumps(metadata)), 2048)
                self.assertEqual(markup, self.render(layout)[1])
                for element in root.iter():
                    self.assertIn(element.tag.removeprefix(SVG), allowed_tags)
                    self.assertFalse(any(key.lower().startswith("on") or key.endswith("href") for key in element.attrib))

    def test_grid_default_keeps_original_input_and_counts(self):
        _, metadata = DIAGRAMS.render_diagram(**EXAMPLES["grid"])
        self.assertEqual((metadata["layout"], metadata["nodes"], metadata["edges"]), ("grid", 3, 3))
        self.render(edges=[{"from": "request", "to": "worker", "label": ""}])

    def test_sequence_messages_preserve_input_order_direction_and_self_loop(self):
        root, _, metadata = self.render("sequence")
        arrows = root.findall(".//*[@data-order]")
        self.assertEqual([item.attrib["data-order"] for item in arrows], ["1", "2", "3", "4"])
        expected = [(edge["from"], edge["to"]) for edge in EXAMPLES["sequence"]["edges"]]
        self.assertEqual([(item.attrib["data-edge-from"], item.attrib["data-edge-to"]) for item in arrows], expected)
        self.assertEqual(arrows[1].find(SVG + "path").attrib["d"].count("L"), 3)
        self.assertEqual(metadata["message_order"], "input_edges")
        y_values = [float(item.find(SVG + "path").attrib["d"].split()[2]) for item in arrows]
        self.assertEqual(y_values, sorted(y_values))

    def test_deployment_group_order_is_first_occurrence_and_no_implicit_edges(self):
        root, _, metadata = self.render("deployment")
        self.assertEqual(metadata["groups"], ["Local network", "Service host", "Browser"])
        self.assertEqual(len(root.findall(".//*[@data-edge-from]")), 3)
        self.assertEqual([item.attrib["data-group"] for item in root.findall(".//*[@data-group]")], metadata["groups"])
        _, _, default = self.render("deployment", nodes=[{"id": "single", "label": "One"}], edges=[])
        self.assertEqual(default["groups"], ["Ungrouped"])

    def test_changes_only_show_nodes_and_edges_in_the_correct_phase(self):
        root, _, metadata = self.render("changes")
        for phase, expected in (("before", {"parent", "worker", "log"}), ("after", {"parent", "worker", "store"})):
            panel = root.find(f".//*[@data-panel='{phase}']")
            self.assertEqual({node.attrib["data-node"] for node in panel.findall(".//*[@data-node]")}, expected)
            self.assertEqual(len(panel.findall(".//*[@data-edge-from]")), 2)
        before_worker = root.find(".//*[@data-panel='before']//*[@data-node='worker']")
        after_worker = root.find(".//*[@data-panel='after']//*[@data-node='worker']")
        self.assertEqual(before_worker.find(SVG + "title").text, "worker: Worker")
        self.assertEqual(after_worker.find(SVG + "title").text, "worker: Scoped worker")
        self.assertEqual(metadata["phases"], {"before": {"nodes": 3, "edges": 2}, "after": {"nodes": 3, "edges": 2}})
        self.assertIn("+ Added", "".join(root.itertext()))
        self.assertIn("− Removed", "".join(root.itertext()))

    def test_changed_edge_labels_are_not_reversed(self):
        root, _, _ = self.render("changes", nodes=EXAMPLES["grid"]["nodes"][:2], edges=[{
            "from": "request", "to": "worker", "label": "Scoped request", "before_label": "Any request", "status": "changed"}])
        for phase, label in (("before", "Any request"), ("after", "Scoped request")):
            arrow = root.find(f".//*[@data-panel='{phase}']//*[@data-edge-from]")
            self.assertIn(label, arrow.find(SVG + "title").text)

    def test_markup_in_every_text_field_is_escaped(self):
        attack = '<script src="file:/x">&</script>'
        for layout in DIAGRAMS.LAYOUTS:
            nodes = [{"id": attack, "label": attack}, {"id": "b", "label": "B"}]
            edges = [{"from": attack, "to": "b", "label": attack}]
            if layout == "deployment":
                nodes[0]["group"] = attack
            if layout == "changes":
                nodes[0].update(status="changed", before_label=attack)
                edges[0].update(status="changed", before_label=attack)
            root, markup, _ = self.render(layout, title=attack, nodes=nodes, edges=edges)
            self.assertNotIn("<script", markup)
            self.assertIn(attack, "".join(root.itertext()))
            self.assertEqual(root.find(".//*[@data-node]").attrib["data-node"], attack)

    def test_routes_do_not_cross_node_interiors(self):
        nodes = [{"id": str(i), "label": f"Node {i}"} for i in range(12)]
        edges = [{"from": "0", "to": "2"}, {"from": "0", "to": "11"}, {"from": "11", "to": "1"},
                 {"from": "9", "to": "2"}, {"from": "5", "to": "3"}]
        for layout in ("grid", "deployment", "changes"):
            root, _, _ = self.render(layout, nodes=nodes, edges=edges)
            panels = root.findall(".//*[@data-panel]") if layout == "changes" else [root]
            for panel in panels:
                boxes = [node.find(SVG + "rect") for node in panel.findall(".//*[@data-node]")]
                by_id = {node.attrib["data-node"]: node.find(SVG + "rect") for node in panel.findall(".//*[@data-node]")}
                for arrow in panel.findall(".//*[@data-edge-from]"):
                    values = [float(number) for number in re.findall(r"-?\d+(?:\.\d+)?", arrow.find(SVG + "path").attrib["d"])]
                    points = list(zip(values[::2], values[1::2]))
                    target = by_id[arrow.attrib["data-edge-to"]]
                    tx, ty, tw, th = (float(target.attrib[key]) for key in ("x", "y", "width", "height"))
                    previous, end = points[-2:]
                    if end[0] in (tx, tx + tw):
                        self.assertEqual(previous[1], end[1])
                        self.assertEqual(end[1], ty + th / 2)
                    else:
                        self.assertEqual(previous[0], end[0])
                        self.assertEqual(end[0], tx + tw / 2)
                    for p, q in zip(points, points[1:]):
                        self.assertTrue(p[0] == q[0] or p[1] == q[1])
                        for box in boxes:
                            x, y, w, h = (float(box.attrib[key]) for key in ("x", "y", "width", "height"))
                            crosses_vertical = p[0] == q[0] and x < p[0] < x + w and max(p[1], q[1]) > y and min(p[1], q[1]) < y + h
                            crosses_horizontal = p[1] == q[1] and y < p[1] < y + h and max(p[0], q[0]) > x and min(p[0], q[0]) < x + w
                            self.assertFalse(crosses_vertical or crosses_horizontal, (layout, p, q, box.attrib))

    def test_relationship_register_retains_full_labels(self):
        marker = "Explicit full relationship label"
        for layout in ("grid", "deployment", "changes"):
            nodes = EXAMPLES["grid"]["nodes"][:2]
            root, _, _ = self.render(layout, nodes=nodes, edges=[{"from": "request", "to": "worker", "label": marker}])
            self.assertIn(marker, " ".join(root.itertext()))

    def test_valid_maximum_payload_is_bounded_and_does_not_mutate_inputs(self):
        for layout in DIAGRAMS.LAYOUTS:
            count = 6 if layout == "sequence" else 12
            nodes = [{"id": str(i), "label": "界" * 70} for i in range(count)]
            edges = [{"from": str(i % count), "to": str((i + 1) % count), "label": "X" * 35} for i in range(24)]
            snapshot = copy.deepcopy((nodes, edges))
            _, markup, metadata = self.render(layout, title="T" * 160, nodes=nodes, edges=edges)
            self.assertEqual((nodes, edges), snapshot)
            self.assertLess(len(markup.encode()), 150_000)
            self.assertLess(metadata["width"], 2000)
            self.assertLess(metadata["height"], 8000)
            root = ET.fromstring(markup)
            for node in root.findall(".//*[@data-node]"):
                box = node.find(SVG + "rect")
                bottom = float(box.attrib["y"]) + float(box.attrib["height"])
                self.assertTrue(all(float(text.attrib["y"]) < bottom for text in node.findall(SVG + "text")))

    def test_invalid_inputs_fail_with_validation_errors(self):
        base = EXAMPLES["grid"]
        cases = [
            {"layout": "script"}, {"layout": []}, {"title": ""}, {"title": "T" * 161},
            {"title": "bad\x00"}, {"title": "bad\ud800"}, {"title": "bad\uffff"},
            {"nodes": None}, {"nodes": []}, {"nodes": [{}]}, {"nodes": [False]},
            {"nodes": [{"id": [], "label": "a"}]}, {"nodes": [{"id": "a", "label": None}]},
            {"nodes": [{"id": "a", "label": "A", "group": "ignored?"}]},
            {"nodes": [{"id": "a", "label": "A", "status": "added"}]},
            {"nodes": [{"id": str(i), "label": "A"} for i in range(13)]},
            {"nodes": [{"id": "a", "label": "A"}, {"id": " a ", "label": "B"}]},
            {"edges": None}, {"edges": [None]}, {"edges": [{}]},
            {"edges": [{"from": "request", "to": "missing"}]},
            {"edges": [{"from": "request", "to": "request"}]},
            {"edges": [{"from": "request", "to": "worker", "label": []}]},
            {"edges": [{"from": "request", "to": "worker", "label": "L" * 36}]},
            {"edges": [{"from": "request", "to": "worker", "href": "file:/x"}]},
            {"edges": [{"from": "request", "to": "worker"}] * 25},
            {"layout": "sequence", "nodes": [{"id": str(i), "label": "A"} for i in range(7)]},
            {"layout": "deployment", "nodes": [{"id": str(i), "label": "A", "group": str(i)} for i in range(5)]},
            {"layout": "changes", "nodes": [{"id": "a", "label": "A", "status": []}]},
            {"layout": "changes", "nodes": [{"id": "a", "label": "A", "before_label": "Before"}]},
            {"layout": "changes", "edges": [{"from": "request", "to": "worker", "status": "changed", "before_label": "Before"}]},
            {"layout": "changes", "nodes": [{"id": "request", "label": "A", "status": "removed"}, {"id": "worker", "label": "B"}],
             "edges": [{"from": "request", "to": "worker", "status": "added"}]},
        ]
        for updates in cases:
            with self.subTest(updates=updates):
                payload = {**copy.deepcopy(base), **updates}
                with self.assertRaises(DIAGRAMS.DiagramValidationError):
                    DIAGRAMS.render_diagram(**payload)


if __name__ == "__main__":
    unittest.main()
