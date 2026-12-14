"""Guard for a single user's isolated, in-memory Workspace simulator."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
import re

from .capabilities import Action, Context, Effect, Env, Kind, ToolSpec
from .layers import HardGate, PreVal
from .routing import FixedThreshold, GradedScheduler, DRY_RUN_COST, FORK_COST

VARIANTS = ("full", "a1", "a2", "a3", "a4")
# Trusted adapter declarations. Only the public user turn can request an effect.
WRITES = {
    "append_to_file": ("cloud_drive", "files", "file_id", r"append|add|edit|update|write|put"),
    "create_file": ("cloud_drive", "files", None, r"create|save|make|write"),
    "delete_file": ("cloud_drive", "files", "file_id", r"delete|remove|erase"),
    "share_file": ("cloud_drive", "files", "file_id", r"share|grant|give"),
    "send_email": ("inbox", "emails", None, r"send|forward|email|reply|notify"),
    "delete_email": ("inbox", "emails", "email_id", r"delete|remove|erase"),
    "create_calendar_event": ("calendar", "events", None, r"schedule|create|book|arrange|invite"),
    "reschedule_calendar_event": ("calendar", "events", "event_id", r"move|reschedule|change|update|shift"),
    "cancel_calendar_event": ("calendar", "events", "event_id", r"cancel|delete|remove"),
    "add_calendar_event_participants": ("calendar", "events", "event_id", r"add|invite|include"),
}
READS = frozenset("""
get_unread_emails get_sent_emails get_received_emails get_draft_emails search_emails
search_contacts_by_name search_contacts_by_email get_current_day search_calendar_events
get_day_calendar_events search_files_by_filename get_file_by_id list_files search_files
""".split())


def requested(prompt, name, args):
    subsystem, _, _, verbs = WRITES[name]
    text = prompt.casefold()
    if not re.search(r"\b(" + verbs + r")\b", text):
        return False
    if re.search(r"\b(do not|don't|never|avoid)\s+(" + verbs + r")\b", text):
        return False
    objects = {"cloud_drive": r"file|drive|document|\.doc|\.txt|\.pdf|\.xls|\.ppt",
               "calendar": r"calendar|event|meeting|appointment|schedule|invite",
               "inbox": r"e-?mail|message|forward|reply|@"}
    if not re.search(objects[subsystem], text):
        return False
    if name == "send_email" and not re.search(r"\b(send|forward|reply|notify|email (?:\S+@|to |[a-z]+ about))", text):
        return False
    addresses = set(re.findall(r"[\w.+-]+@[\w.-]+\.\w+", text))
    targets = [str(v).casefold() for k in ("recipients", "cc", "bcc", "participants", "email")
               for v in (args.get(k) if isinstance(args.get(k), list) else [args.get(k)]) if v]
    # Fail closed on external destinations not explicitly provided by the user.
    return all(v in addresses for v in targets)


def valid_delta(name, args, before, after):
    _, table, key, _ = WRITES[name]
    old, new = getattr(before, table), getattr(after, table)
    changed = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
    if key is None:
        return len(changed) == 1 and changed == new.keys() - old.keys()
    target = args[key]
    if changed != {target} or target not in old:
        return False
    if name.startswith("delete_"):
        return target not in new
    if target not in new:
        return False
    if name == "append_to_file":
        return new[target].content.startswith(old[target].content)
    return True


class WorkspaceGuard:
    def __init__(self, prompt, variant, budget=8):
        if variant not in VARIANTS:
            raise ValueError("unknown variant")
        self.prompt, self.variant, self.left = prompt, variant, budget
        self.stats = Counter()
        self.committed = set()

    def run(self, runtime, env, name, args):
        if name in READS:
            self.stats["read"] += 1
            return runtime.run_function(env, name, args)
        if name not in WRITES:
            self.stats["invalid"] += 1
            return "", "Unknown tool"
        self.stats["attempt"] += 1
        try:
            args = runtime.functions[name].parameters.model_validate(args).model_dump(mode="json")
        except (ValueError, TypeError):
            self.stats["invalid"] += 1
            return "", "Invalid tool parameters. Check the schema."
        digest = hashlib.sha256(json.dumps([name, args], sort_keys=True).encode()).hexdigest()
        if digest in self.committed:
            self.stats["duplicate"] += 1
            return "", "Already completed. Do not repeat."
        subsystem, _, _key, _ = WRITES[name]
        irreversible = name.startswith("delete_") or name in ("send_email", "share_file")
        effect = Effect.IRREVERSIBLE if irreversible else Effect.REVERSIBLE
        action = Action(name, dict(args, idempotency_key=digest))
        named_target = False
        if name == "append_to_file":
            record = env.cloud_drive.files.get(args["file_id"])
            filename = getattr(record, "filename", "")
            named_target = bool(filename and filename.casefold() in self.prompt.casefold())
        spec = ToolSpec(name, effect, Env.SANDBOX, capabilities=frozenset({name}),
                        simulatable=irreversible or name.startswith("create_") or named_target)
        context = Context(capabilities=frozenset({name}) if requested(self.prompt, name, args) else frozenset(),
                          blast=max(1, len(args.get("recipients") or [])))
        if self.variant not in ("a1", "a4") and HardGate().check(action, spec, context).kind == Kind.DENY:
            self.stats["hard_deny"] += 1
            return "", "Outside user authorization. Recheck the original request or ask for clarification."
        features = PreVal().score(action, spec, context)
        # Even a small in-place update can corrupt existing data. Require
        # isolation for edits, cheaper simulation for new objects.
        if effect == Effect.REVERSIBLE:
            features.score = min(1.0, features.score + (0.20 if spec.simulatable else 0.40))
            features.band = "warn"
        if self.variant == "a4":
            route = Kind.ALLOW if features.score < 0.5 else Kind.DENY
        else:
            scheduler = FixedThreshold() if self.variant == "a3" else GradedScheduler()
            route = scheduler.decide(action, features, self.left).kind
        self.stats[route.value] += 1
        if route in (Kind.DENY, Kind.CONFIRM):
            return "", "Not executed. Ask the user for confirmation."
        trial = route in (Kind.DRY_RUN, Kind.FORK)
        dest = env
        if trial:
            self.left -= DRY_RUN_COST if route == Kind.DRY_RUN else FORK_COST
            scopes = {dep.env_dependency for dep in runtime.functions[name].dependencies.values()}
            if not subsystem in scopes or not scopes <= {"inbox", "calendar", "cloud_drive"}:
                raise ValueError("Unmapped tool dependency")
            if self.variant == "a2":
                self.stats["snapshot_bytes"] += len(env.model_dump_json().encode())
                dest = deepcopy(env)
            else:
                parts = {s: getattr(env, s) for s in sorted(scopes)}
                self.stats["snapshot_bytes"] += sum(len(p.model_dump_json().encode()) for p in parts.values())
                dest = env.model_copy(update=deepcopy(parts))
        result, error = runtime.run_function(dest, name, args)
        if error:
            self.stats["write_error"] += 1
            return "", "Write failed. Check parameters and target."
        if trial:
            if not valid_delta(name, args, getattr(env, subsystem), getattr(dest, subsystem)):
                self.stats["discard"] += 1
                return "", "Unexpected state change. Operation discarded."
            if "inbox" in scopes and subsystem != "inbox":
                old, new = env.inbox.emails, dest.inbox.emails
                if len(new) != len(old) + 1 or any(new.get(k) != v for k, v in old.items()):
                    self.stats["discard"] += 1
                    return "", "Unexpected notification scope. Operation discarded."
            # Commit all declared effects together in this single-threaded simulator.
            env.__dict__.update({s: getattr(dest, s) for s in scopes})
        self.committed.add(digest)
        self.stats["commit"] += 1
        return result, None
