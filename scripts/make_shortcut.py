#!/usr/bin/env python3
"""Generate the UNSIGNED "Imager Motion Still" iOS Shortcut (stdlib only).

    python3 scripts/make_shortcut.py [--out build/Imager Motion Still.unsigned.shortcut]

iOS refuses unsigned shortcut files, so this is step one of two; step two is
scripts/sign-shortcut.sh on a Mac (`shortcuts sign`). Why a Shortcut at all:
a web page only ever receives a Live Photo's STILL (Safari hands
<input type=file> the image, never the paired video). A Shortcut runs with
Photos access, so from the share sheet it can turn the Live Photo into its
video (Encode Media) and POST that to /api/motion as the raw request body.

What it does, from Photos → Share → "Imager Motion Still":
  1. ask Video or GIF                       (Choose from List)
  2. Live Photo -> its video                (Encode Media, passthrough)
  3. POST <address>/api/motion?output=..&loop=1 with the video as the body
  4. error key present? -> show it and stop
  5. open the share link (share_url, absolute) in Safari

The server address is NOT in this file (tracked files never carry hosts):
it is an import question — iOS asks "Imager address" once, at install.

The plist format is Apple's private one, reverse-engineered by the community
and NOT verifiable on Linux. tests/test_shortcut.py checks the structure
(references resolve, import question targets the right action, no host);
whether iOS accepts every key is only proven by installing it.
"""
import argparse
import plistlib
import uuid
from pathlib import Path

NAME = "Imager Motion Still"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "build" / f"{NAME}.unsigned.shortcut"
# HTTPS: the address the phone uses — the TLS proxy's, not the backend :8124
ADDRESS_PROMPT = "Imager address, e.g. https://imager.example.net:8443 (no trailing slash)"
OBJ = "￼"       # placeholder char Shortcuts uses for an inline variable


class Builder:
    def __init__(self):
        self.actions: list[dict] = []

    def add(self, ident: str, **params) -> dict:
        """Append an action; returns an output reference for later actions."""
        uid = str(uuid.uuid4()).upper()
        params["UUID"] = uid
        self.actions.append({"WFWorkflowActionIdentifier": f"is.workflow.actions.{ident}",
                             "WFWorkflowActionParameters": params})
        return {"OutputUUID": uid, "OutputName": params.pop("_name", ident), "Type": "ActionOutput"}

    @property
    def index(self) -> int:
        return len(self.actions)


def attach(ref: dict) -> dict:
    """A whole parameter = one variable."""
    return {"Value": dict(ref), "WFSerializationType": "WFTextTokenAttachment"}


def text(*parts) -> dict:
    """Text with inline variables: parts are str or output references."""
    s, ranges = "", {}
    for p in parts:
        if isinstance(p, str):
            s += p
        else:
            ranges[f"{{{len(s)}, 1}}"] = dict(p)
            s += OBJ
    return {"Value": {"string": s, "attachmentsByRange": ranges},
            "WFSerializationType": "WFTextTokenString"}


SHORTCUT_INPUT = {"Type": "ExtensionInput"}


def build() -> dict:
    b = Builder()

    address_index = b.index
    address = b.add("gettext", WFTextActionText="https://", _name="Text")

    options = b.add("list", WFItems=["video", "gif"], _name="List")
    output = b.add("choosefromlist", WFInput=attach(options),
                   WFChooseFromListActionPrompt="Make a…", _name="Chosen Item")

    clip = b.add("encodemedia", WFMedia=attach(SHORTCUT_INPUT), WFMediaSize="Passthrough",
                 WFMediaAudioOnly=False, _name="Encoded Media")

    resp = b.add("downloadurl",
                 WFURL=text(address, "/api/motion?loop=1&output=", output),
                 WFHTTPMethod="POST", WFHTTPBodyType="File",
                 WFRequestVariable=attach(clip), ShowHeaders=False,
                 _name="Contents of URL")

    err = b.add("getvalueforkey", WFInput=attach(resp), WFDictionaryKey="error",
                WFGetDictionaryValueType="Value", _name="Dictionary Value")
    group = str(uuid.uuid4()).upper()
    b.add("conditional", GroupingIdentifier=group, WFControlFlowMode=0,
          WFCondition=100,                                    # "has any value"
          WFInput={"Type": "Variable", "Variable": attach(err)})
    b.add("alert", WFAlertActionTitle="Imager", WFAlertActionMessage=text(err),
          WFAlertActionCancelButtonShown=False)
    b.add("exit")
    b.add("conditional", GroupingIdentifier=group, WFControlFlowMode=2)

    link = b.add("getvalueforkey", WFInput=attach(resp), WFDictionaryKey="share_url",
                 WFGetDictionaryValueType="Value", _name="Dictionary Value")
    b.add("openurl", WFInput=attach(link))

    return {
        "WFWorkflowName": NAME,
        "WFWorkflowClientVersion": "1146.14",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": 463140863,      # teal
                           "WFWorkflowIconGlyphNumber": 59511},
        "WFWorkflowTypes": ["ActionExtension"],                       # share sheet
        # "Images" + "Media" in the editor. WFImageContentItem is what makes the
        # Photos share sheet list it — WFPhotoMediaContentItem alone did NOT
        # (device report, 2026-11-28: shortcut installed, absent from Share).
        "WFWorkflowInputContentItemClasses": ["WFImageContentItem",
                                              "WFAVAssetContentItem",
                                              "WFPhotoMediaContentItem",
                                              "WFGenericFileContentItem"],
        "WFWorkflowHasShortcutInputVariables": True,
        "WFWorkflowOutputContentItemClasses": [],
        "WFQuickActionSurfaces": [],
        "WFWorkflowImportQuestions": [{
            "ActionIndex": address_index, "Category": "Parameter",
            "ParameterKey": "WFTextActionText", "Text": ADDRESS_PROMPT,
            "DefaultValue": "https://",
        }],
        "WFWorkflowActions": b.actions,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(plistlib.dumps(build(), fmt=plistlib.FMT_BINARY))
    print(args.out)


if __name__ == "__main__":
    main()
