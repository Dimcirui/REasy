"""Repeatable edits for a comparison or one undoable change to a real REasy document."""
from __future__ import annotations

import copy
from contextlib import contextmanager

from .session import AgentError, Open

OPERATIONS = ("set", "set_formula", "set_header", "set_parameter", "add_item", "remove_items", "set_clip",
              "set_material", "set_behavior", "copy_behavior")


@contextmanager
def scratch(session, source):
    """Start from the current in-memory effect, including unsaved edits. Keep the source's undo stack intact."""
    from file_handlers.efx.document import EfxDocument
    held = session._doc(source)
    key = "__comparison__"
    while key in session.documents:
        key += "_"
    session.documents[key] = Open(held.path, EfxDocument(copy.deepcopy(held.document.effect)))
    try:
        yield key
    finally:
        session.close(key)


def apply(session, name, which, edits, original=None):
    if not isinstance(edits, list):
        raise AgentError("edits must be a list")
    for i, edit in enumerate(edits):
        if not isinstance(edit, dict):
            raise AgentError(f"edit {i} needs an object")
        args = dict(edit)
        op = args.pop("op", "set")
        if op not in OPERATIONS or "name" in args or "which" in args:
            raise AgentError(f"edit {i} needs one of {OPERATIONS} and cannot change document")
        if op != "set_parameter":
            args.setdefault("kind", "emitters")
            args["which"] = args.pop("container", which)
        if op == "add_item" and "type" in args:
            args["type_name"] = args.pop("type")
        try:
            if op == "copy_behavior":
                from .behavior import copy_properties
                # A same-document donor should see earlier edits in this recipe
                # on the scratch copy, exactly as it will during the real macro.
                if original is not None:
                    if args.get("source") == name:
                        raise AgentError("the source must be an open effect")
                    if args.get("source") == original:
                        args["source"] = name
                copy_properties(session, name, **args)
            elif op in ("set_material", "set_clip", "set_behavior"):
                from . import behavior, clip, material
                {"set_behavior": behavior, "set_material": material, "set_clip": clip}[op].edit(session, name, **args)
            else:
                getattr(session, op)(name, **args)
        except Exception as error:
            raise AgentError(f"edit {i} ({op}): {error}") from error


def check(session, name):
    result = session.validate(name)
    if not result["valid"]:
        raise AgentError(f"edited document is invalid: {[p for p in result['issues'] if p['level'] == 'error'][:3]}")
    return result["issues"]


def batch(session, name, which, edits):
    if not edits:
        raise AgentError("provide at least one edit")
    # A failed QUndoStack macro can discard redo history even if it rolls back.
    # Validate the entire recipe on a copy before touching the real stack.
    with scratch(session, name) as key:
        apply(session, key, which, edits, original=name)
        warnings = check(session, key)
    document = session._doc(name).document
    before = document.undo_stack.index()
    with document.macro("agent: batch"):
        apply(session, name, which, edits)
    return dict(edits=len(edits), undo_steps=document.undo_stack.index() - before, warnings=warnings)
