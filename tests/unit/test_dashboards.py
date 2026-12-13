import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_dashboards", ROOT / "observability/kibana/build_dashboards.py")
bd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bd)


def test_committed_ndjson_matches_generator():
    expected = "".join(json.dumps(o, separators=(",", ":")) + "\n" for o in bd.objects())
    assert (ROOT / "observability/kibana/dashboards.ndjson").read_text() == expected, "regenerate dashboards.ndjson"


def test_every_panel_references_an_existing_visualization():
    objs = {o["id"]: o for o in bd.objects()}
    for dash in (o for o in objs.values() if o["type"] == "dashboard"):
        for ref in dash["references"]:
            assert ref["id"] in objs and objs[ref["id"]]["type"] == "lens"


def test_bucket_columns_come_first():
    for o in bd.objects():
        if o["type"] != "lens":
            continue
        layer = o["attributes"]["state"]["datasourceStates"]["formBased"]["layers"]["layer1"]
        flags = [layer["columns"][c]["isBucketed"] for c in layer["columnOrder"]]
        assert flags == sorted(flags, reverse=True), o["id"]
