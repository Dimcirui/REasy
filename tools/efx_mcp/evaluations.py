"""Match recorded Stage formula results and resolved motion fields without evaluating any expression twice."""
from __future__ import annotations

from file_handlers.efx.expression import formula, string_formula
from file_handlers.efx.schema import grammar
from file_handlers.efx.structure import Structure

from .session import AgentError, plain


def _names(raw, label):
    if raw is None:
        return set()
    if not isinstance(raw, list) or any(not isinstance(k, str) or not k for k in raw):
        raise AgentError(f"{label} requires a list of names or ['*']")
    return set(raw)


class Evaluations:
    def __init__(self, document, index, expressions, instances):
        self.expressions = _names(expressions, "expressions")
        self.instances = _names(instances, "instances")
        self.fields, self.formulas = {}, {}
        self.layout = {}
        if self.expressions:
            rules = document.rules
            names = Structure(document.effect, rules, {}).names
            matches = set()
            for i, item in enumerate(document.effect.emitters[index].items):
                for slot, solver in item.extras.get("solvers", {}).items():
                    if not solver["tokens"]:
                        continue
                    key = item.type + "." + slot
                    match = self.expressions & {"*", item.type, slot, key}
                    if not match:
                        continue
                    matches.update(match)
                    text = (string_formula(solver["tokens"], rules.string_tokens, names)
                            if solver.get("solverType") else formula(solver["tokens"], grammar(rules.version), names))
                    self.formulas[key] = dict(item=i, type=item.type, slot=slot, text=text,
                                              operator=item.fields.get(slot), string=bool(solver.get("solverType")))
            self.layout.update(expressions=self.formulas, unmatched_expressions=sorted(self.expressions - matches - {"*"}))

    def bind(self, emitter):
        if self.instances:
            matches, available = set(), {}
            motion = getattr(emitter, "motion", None)
            for name, instance in getattr(motion, "instances", {}).items():
                available[name] = list(instance.held)
                keys = []
                for member in instance.held:
                    if match := self.instances & {"*", name, name + "." + member}:
                        matches.update(match)
                        keys.append(member)
                if keys:
                    self.fields[name] = (instance, keys)
            self.layout.update(instances=available, unmatched_instances=sorted(self.instances - matches - {"*"}))

    def record(self, row):
        if self.instances:
            # Instance.held is updated in place on every emitter step.
            row["instances"] = {name: plain({k: instance.held[k] for k in keys}, None)
                                for name, (instance, keys) in self.fields.items()}

    def finish(self, track, samples, emitter):
        """Track.record cleared each solver's temporary list after transferring it to Track.values."""
        if not self.expressions:
            return
        for sample in samples.values():
            sample["expressions"] = {}
        for key, info in self.formulas.items():
            pair = info["type"], info["slot"]
            history = track.values.get(pair, {})
            info["source"] = ("terminal_joint" if info["string"] and info["slot"] == "expression.terminalJointName"
                              else "emitter" if pair[0] in getattr(emitter, "solved", {}) else "unobserved")
            info["first_frame"] = min(history, default=None)
            info["last_frame"] = max(history, default=None)
            info["evaluations"] = sum(map(len, history.values()))
            for frame, sample in samples.items():
                # A solver can run more than once in a tick. Retain evaluation order.
                if values := history.get(frame):
                    sample["expressions"][key] = values
