"""The generated iOS Shortcut (scripts/make_shortcut.py) — structure only.

Linux can't run or sign a Shortcut; these pin what CAN be checked here:
every variable reference resolves to an EARLIER action, the import question
targets the address Text action, the POST matches the API, control flow is
balanced, and no host/address is baked into the file."""
import importlib.util
import plistlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("make_shortcut", ROOT / "scripts" / "make_shortcut.py")
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)


@pytest.fixture(scope="module")
def wf(tmp_path_factory):
    out = tmp_path_factory.mktemp("sc") / "x.shortcut"
    ms.DEFAULT_OUT = out
    blob = plistlib.dumps(ms.build(), fmt=plistlib.FMT_BINARY)
    return plistlib.loads(blob)                   # round-trips as a binary plist


def _refs(obj):
    if isinstance(obj, dict):
        if obj.get("Type") == "ActionOutput":
            yield obj["OutputUUID"]
        for v in obj.values():
            yield from _refs(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _refs(v)


def test_references_point_backwards(wf):
    seen = set()
    for a in wf["WFWorkflowActions"]:
        p = a["WFWorkflowActionParameters"]
        for ref in _refs(p):
            assert ref in seen, f"{a['WFWorkflowActionIdentifier']} uses a later/unknown output"
        seen.add(p["UUID"])


def test_inline_variable_ranges_match_placeholders(wf):
    for a in wf["WFWorkflowActions"]:
        for v in a["WFWorkflowActionParameters"].values():
            if isinstance(v, dict) and v.get("WFSerializationType") == "WFTextTokenString":
                s = v["Value"]["string"]
                for key in v["Value"]["attachmentsByRange"]:
                    pos = int(key.strip("{}").split(",")[0])
                    assert s[pos] == ms.OBJ


def test_import_question_targets_the_address(wf):
    (q,) = wf["WFWorkflowImportQuestions"]
    a = wf["WFWorkflowActions"][q["ActionIndex"]]
    assert a["WFWorkflowActionIdentifier"] == "is.workflow.actions.gettext"
    assert q["ParameterKey"] in a["WFWorkflowActionParameters"]


def test_posts_the_clip_to_the_motion_api(wf):
    (post,) = [a["WFWorkflowActionParameters"] for a in wf["WFWorkflowActions"]
               if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.downloadurl"]
    assert post["WFHTTPMethod"] == "POST" and post["WFHTTPBodyType"] == "File"
    assert "/api/motion?" in post["WFURL"]["Value"]["string"]
    keys = [a["WFWorkflowActionParameters"].get("WFDictionaryKey")
            for a in wf["WFWorkflowActions"]]
    assert "error" in keys and "share_url" in keys        # the API's response keys


def test_control_flow_is_balanced(wf):
    modes = {}
    for a in wf["WFWorkflowActions"]:
        p = a["WFWorkflowActionParameters"]
        if a["WFWorkflowActionIdentifier"] == "is.workflow.actions.conditional":
            modes.setdefault(p["GroupingIdentifier"], []).append(p["WFControlFlowMode"])
    assert modes and all(m[0] == 0 and m[-1] == 2 for m in modes.values())


def test_runs_from_the_share_sheet_on_photos(wf):
    assert "ActionExtension" in wf["WFWorkflowTypes"]
    # WFImageContentItem is what the Photos share sheet matches on (device-verified gap)
    assert {"WFImageContentItem", "WFAVAssetContentItem"} <= set(
        wf["WFWorkflowInputContentItemClasses"])


def test_no_address_is_baked_in(wf):
    import re
    blob = plistlib.dumps(wf, fmt=plistlib.FMT_XML).decode()
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", blob)
    assert "localhost" not in blob and ".local" not in blob
