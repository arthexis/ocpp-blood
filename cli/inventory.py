"""Build-time only. Run with pinned classic installed on a disposable host."""
from ocpp_csms.profile_templates import (format_profile_template_list,
    format_profile_template_help, list_profile_templates)
import argparse
import json
import os
from pathlib import Path
from ocpp_csms.cli import build_parser, build_txn_operations_parser

os.environ["COLUMNS"] = "80"
root, commands = build_parser()
root.set_defaults(data_dir="~/ocpp-csms-data")
matrix = {}


def inventory(parser, path):
    fields = []
    groups = [[a.dest for a in group._group_actions]
              for group in parser._mutually_exclusive_groups]
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            for name, sub in a.choices.items():
                inventory(sub, (path + " " + name).strip())
        fields.append(dict(dest=a.dest, flags=a.option_strings, nargs=a.nargs,
                           action=type(a).__name__, type=getattr(a.type, "__name__", None),
                           choices=list(a.choices) if a.choices is not None else None,
                           default=a.default, required=a.required and not (not a.option_strings and a.nargs == "*"), help=a.help))
    matrix[path] = dict(help=parser.format_help(), usage=parser.format_usage(),
                        fields=fields, exclusive=groups,
                        support={"": "help", "help": "help", "status": "snapshot",
                                 "explain": "bounded", "transaction-soc": "bounded",
                                 "alerts": "bounded", "faults": "bounded",
                                 "cp": "bounded", "cps": "bounded", "energy": "bounded",
                                 "report": "bounded", "txn explain": "bounded", "rating list": "bounded", "rating show": "bounded",
                                 "diagnose": "bounded", "firmware history": "bounded", "firmware status": "bounded",
                                 "txn": "bounded", "reconcile": "bounded",
                                 "inspect": "offline", "events": "bounded", "export": "page",
                                 "close-idle-session": "simulation only",
                                 "reset": "simulation only", "config": "saved diff only"}.get(path, "help only"))


inventory(root, "")
inventory(build_txn_operations_parser(), "txn")
# Restore txn [ID] while keeping detached operation children.
inventory(commands["txn"], "txn")
for key in ("profile", "rfid"):
    matrix[key]["support"] = "help"
matrix["profile templates"].update(support="catalog", catalog=format_profile_template_list())
matrix["profile help"].update(support="catalog", templates={
    t.name: format_profile_template_help(t) for t in list_profile_templates()})
matrix["rfid report"]["support"] = "tagged only"
Path("matrix.json").write_text(json.dumps(matrix, sort_keys=True, indent=1,
                                          default=str).replace(str(Path.home()) + "/ocpp-csms-data", "~/ocpp-csms-data") + "\n")
print(len(matrix), "paths")
