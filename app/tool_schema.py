"""Offline definitions for typed Lab commands. No tool is registered or executed here.

TOOLS holds the command, caller option supplied by the Lab, description, required
fields and field definitions. Validation checks argument shape and project paths
only. A valid request still needs caller authentication, profile and owner checks
before execution, along with the command's own checks.
"""
import os
import re

import ask
import cast
import commit
import experiment
import ownernote
import project
import rules
import send

LONG = 30000   # characters of a brief or a question: as one word of a command Linux takes 128 KB


# ------------------------------------------------------------------ the kinds of fields. `at`: "" a word in its place, "<" the standard input, else its option (by default --<name>)
def text(n=2000, **k):
    return dict(k, type="string", maxLength=n)


def path(**k):
    return text(1000, path=True, description="a path in the project: from its top, or for a page from pages/", **k)


def one(*of, **k):
    return text(100, enum=list(of), **k)


def many(items, **k):
    return dict(k, type="array", items=items, maxItems=20)


def number(kind="number", *, minimum=0, maximum=1e12, positive=False):
    return dict(type=kind, maximum=maximum, **({"exclusiveMinimum": 0} if positive else {"minimum": minimum}))


YES = dict(type="boolean")
ID = dict(pattern=f"^{rules.ID.pattern}$")   # it becomes a file name or a part of an address
ADVISOR, YES_NO, EXP = one(*sorted(cast.ADVISORS), at=""), one("yes", "no"), path(at="")
FLAG = dict(what=text(), seen=text(), recognize=text(), saving=number(), share=number(maximum=1), fix=number(), plain=text(), file=path(), function=text(200))
FLAG_ADD = dict(family=text(100), **FLAG)
FLAG_ADD.update(share=number(positive=True, maximum=1), fix=number(positive=True))   # on edit, zero removes either value
DRAFT = dict(text=text(400000, at="<", description="the whole notation page as it should be"), rename=many(dict(many(text()), minItems=2, maxItems=2)), no_auto_rename=YES, no_pages=YES)

MACHINE = text(255, pattern=f"^{project.NAME.pattern}$", at="", description="Machine name in lab.json")
REMOTE_FILE = dict(machine=MACHINE, experiment=text(255, at=""), path=text(1023, at="", description="File relative to the approved launch folder"))

TOOLS = {
    "machine_status": ("machine.py", None, "Read cached workstation processes and GPUs, or a cluster job by numeric ID.", "machine",
                       dict(machine=MACHINE, job=text(100, at="", pattern="^[0-9]+$"))),
    "machine_log": ("machine.py", None, "Preview the last 100 lines within the final 64 KiB of a launch log.", "machine experiment path", REMOTE_FILE),
    "machine_fetch": ("machine.py", None, "Fetch up to 4 MiB into the experiment’s fetched folder without overwriting files.", "machine experiment path", REMOTE_FILE),
    "work": ("work.py", "--who", "Report work into the Lab's list; a review ends with status done, a ruling and a note for the owner.", "status name", dict(
        status=one("start", "done", "fail", "wait", at=""), name=text(200, at=""), where=text(200), note=text(), link=text(), say=text(), task=one(*send.KINDS), asked=text(), result=text(), page=path(),
        ruling=one(*experiment.RULINGS), reason=text(), verdict=text(), effect=text(), todo=text(), level=one(*ownernote.LEVELS), flag=many(text(**ID)), blocking=many(text()), to_fix=many(text()),
        saves=number(), model=text(100), tokens=number("integer"), tokens_in=number("integer"), tokens_out=number("integer"), cost=number())),
    "send_hand": ("send.py hand", None, "Queue a job for a Hand, or for another worker or reviewer (as), which the Lab runs on its own.", "name brief", {
        "name": text(200, at="", minLength=1), "brief": text(LONG, at="", minLength=20), "model": one(*cast.CLAUDE_MODELS), "minutes": number(minimum=1, maximum=600), "task": one(*send.KINDS), "page": path(), "as": text(100), "anyway": YES}),
    "send_continue": ("send.py continue", None, "Run the Hand of an ended job again, with what it did before.", "job message", dict(
        job=text(at="", **ID), message=text(LONG, at="", minLength=1), model=one(*cast.CLAUDE_MODELS), minutes=number(), page=path(), anyway=YES)),
    "send_list": ("send.py list", None, "The jobs that run or wait, and those that ended today.", "", {}),
    "send_status": ("send.py status", None, "One job, with its final report once it ended.", "job", dict(job=text(at="", **ID))),
    "ask": ("ask.py", "--by", "Ask an advisor a question and wait for the answer, or fetch the answer of an earlier one (thread).", "advisor", dict(
        advisor=ADVISOR, question=text(ask.MAX_MESSAGE, at="", minLength=1), depth=one(*ask.DEPTHS), page=path(), wait=number("integer", maximum=540), thread=text(**ID))),
    "discuss_add": ("discuss.py add", "--by", "Put something on an advisor's list of things to discuss with the owner.", "advisor title about", dict(
        advisor=ADVISOR, title=text(200, at=""), about=text(LONG), page=path())),
    "discuss_list": ("discuss.py list", None, "The things to discuss that are open, or all.", "", dict(advisor=ADVISOR, all=YES)),
    "discuss_done": ("discuss.py done", None, "Close a thing to discuss.", "item", dict(item=text(at="", **ID))),
    "line_list": ("line.py list", None, "The investigations, with their pages.", "", {}),
    "line_propose": ("line.py propose", "--by", "Suggest an investigation to the owner.", "title question", dict(title=text(200, at=""), question=text(), findings=path(), why=text())),
    "line_assign": ("line.py assign", "--by", "Suggest an experiment page for an investigation.", "experiment line", dict(experiment=EXP, line=text(200, at=""), also=text(200), why=text())),
    "line_close_proposal": ("line.py close-proposal", "--by", "Suggest closing an investigation.", "line reason", dict(line=text(200, at=""), reason=text(at=""))),
    "line_merge": ("line.py merge", "--by", "Fold one suggested investigation into another.", "keep fold why", dict(
        keep=text(200, at=""), fold=text(200, at=""), title=text(200), question=text(), findings_note=text(), why=text())),
    "library_check": ("library.py check", None, "Which notes of the Library are not in the fixed form.", "", {}),
    "library_found": ("library.py found", None, "Report a published work that already does what the project thought was new.", "work does", dict(work=text(at=""), does=text(), note=path(), page=path())),
    "edit_finding": ("edit.py finding", None, "The Scribe records a finding in a check: mechanical (old, new) or judgment (where, aim).", "check rule", dict(
        check=text(at="", **ID), mechanical=YES, judgment=YES, rule=text(minLength=1), old=text(LONG), new=text(LONG), where=text(LONG), aim=text(), passage=number("integer"))),
    "edit_equation": ("edit.py equation", None, "The Arithmancer records an equation in a check.", "check written derived agrees", dict(
        check=text(at="", **ID), label=text(200), written=text(LONG, minLength=1), derived=text(LONG, minLength=1), agrees=YES_NO, note=text())),
    "edit_symbol": ("edit.py symbol", None, "The Arithmancer records a line whose symbol disagrees with the notation page.", "check old new why", dict(
        check=text(at="", **ID), old=text(LONG, minLength=1), new=text(LONG, minLength=1), why=text(minLength=1))),
    "look_finding": ("look.py finding", None, "The Painter records what she saw in a picture of a check.", "check kind picture region what", dict(
        check=text(at="", **ID), kind=one("right", "judgment"), picture=text(200), region=text(100, description="x,y,width,height in pixels"), what=text(), rule=text(), script=path(), of=number("integer"))),
    "propose_experiment": ("propose.py experiment", "--by", "Propose the smallest run that would settle a rival explanation.", "question bar minutes script page", dict(
        question=text(minLength=1), bar=text(minLength=1), minutes=number(positive=True), script=path(minLength=1), page=path(minLength=1), rival=text())),
    "propose_list": ("propose.py list", None, "The proposals for runs.", "", {}),
    "notation_check": ("notation.py check", None, "Check a new text of the notation page and compare it with the page; nothing is stored.", "text", DRAFT),
    "notation_propose": ("notation.py propose", "--by", "Store a new text of the notation page as a change set that waits for the owner.", "text why", dict(DRAFT, why=text(), title=text(200), keep=YES)),
    "notation_list": ("notation.py list", None, "The change sets of the notation page.", "", {}),
    "notation_show": ("notation.py show", None, "One change set of the notation page.", "change", dict(change=text(at="", **ID))),
    "experiment_status": ("experiment.py status", None, "How an experiment stands.", "experiment", dict(experiment=EXP)),
    "experiment_approved": ("experiment.py approved", None, "The bars, the cost and the setup as the owner approved them.", "experiment", dict(experiment=EXP)),
    "experiment_estimate": ("experiment.py estimate", "--by", "Record in how many minutes from now a run ends.", "experiment minutes", dict(experiment=EXP, minutes=number())),
    "experiment_needs": ("experiment.py needs", "--by", "Record what a run of a family of scripts needs, or read it.", "family", dict(
        family=text(100, at=""), machine=text(100), gpus=number(), cores=number(), mem_gb=number(), minutes=number(), note=text())),
    "experiment_family": ("experiment.py family", None, "Record the family an experiment belongs to, or read it.", "experiment", dict(experiment=EXP, family=text(100, at=""))),
    "experiment_flag_list": ("experiment.py flag list", None, "The flags on the cards.", "", dict(family=text(100))),
    "experiment_flag_add": ("experiment.py flag add", "--by", "Record a flag on the card of a family of scripts.", "family what seen recognize saving", FLAG_ADD),
    "experiment_flag_edit": ("experiment.py flag edit", "--by", "Change a recorded flag.", "flag", dict(FLAG, flag=text(at="", **ID))),
    "experiment_flag_close": ("experiment.py flag", None, "Mark a flag fixed, or put it off (notnow) for a page.", "flag state reason", dict(
        flag=text(at="", **ID), state=one("fixed", "notnow", at=""), reason=text(at=""), page=path())),
    "experiment_stuck": ("experiment.py stuck", None, "Tell the owner that a point of the Judge needs a change only he allows.", "experiment text", dict(experiment=EXP, text=text(at=""))),
    "experiment_settle": ("experiment.py settle", None, "Do now what the Lab does every few seconds for a page that waits for its launch.", "experiment", dict(experiment=EXP)),
    "commit_finding": ("commit.py finding", None, "The Builder records a finding for the commit page.", "title where size results what", dict(
        title=text(200, at="", minLength=1), where=text(300, minLength=1), size=one(*commit.SIZES), results=YES_NO, what=text(minLength=1), fix=text(), copies=YES)),
    "commit_findings": ("commit.py findings", None, "The findings of the Builder's latest run.", "", {}),
    "chatelaine_check": ("chatelaine.py check", None, "What is not in the fixed form on the page of open items.", "", {}),
    "chatelaine_list": ("chatelaine.py list", None, "The open items.", "", dict(old=YES)),
    "write": ("write.py", None, "Ask the Writer for a text from files of the project; it comes back as the answer.", "task", {
        "task": text(LONG, at=""), "from": dict(many(path()), together=True), "words": number("integer"), "effort": one("low", "medium", "high"), "quiet": YES, "no_mark": YES}),
    "algebra_check": ("algebra.py", None, "Check symbolic equivalence (equal), simplify, or differentiate a math expression.", "op expr", dict(
        op=one("equal", "simplify", "differentiate", at=""),
        expr=text(500, minLength=1, allow_dash=True, description="expression (or left-hand side for equal)"),
        other=text(500, minLength=1, allow_dash=True, description="right-hand side expression (for equal)"),
        var=text(32, minLength=1, description="variable to differentiate with respect to (for differentiate)"))),
}

RULING = {"ruling", "reason", "verdict", "effect", "todo", "level", "flag", "blocking", "to_fix", "saves"}   # the fields of work that go with a ruling


def schema(s):
    """A field as the client is told it: without what only this file reads."""
    field = {k: v for k, v in s.items() if k not in ("at", "path", "together", "allow_dash")}
    if "items" in field:
        field["items"] = schema(field["items"])
    if "enum" in field:
        field["enum"] = list(field["enum"])
    return field


def input_schema(name):
    _, _, _, required, fields = TOOLS[name]
    return dict(type="object", properties={key: schema(field) for key, field in fields.items()},
                required=required.split(), additionalProperties=False)


def bad_path(v):
    if v != v.strip() or os.path.isabs(v) or ".." in v.split("/"):
        return True
    meant = [os.path.join(b, v) for b in (project.ROOT, project.PAGES, os.path.join(project.PAGES, "experiments"))] + [os.path.join(project.PAGES, experiment.page_of(v) or "")]   # the last: as the commands read a page
    return not all(project.inside(p, project.ROOT) for p in meant)


def wrong(v, s, name):
    """Why `v` is not of the kind `s`, or None."""
    if s["type"] == "array":
        if type(v) is not list or not s.get("minItems", 0) <= len(v) <= s["maxItems"]:
            return f"{name} is not a list of {s.get('minItems', 0)} to {s['maxItems']}"
        return next(filter(None, (wrong(x, s["items"], name) for x in v)), None)
    if s["type"] == "boolean":
        return None if type(v) is bool else f"{name} is not true or false"
    if s["type"] != "string":
        if (type(v) is int or type(v) is float and s["type"] == "number") and s.get("minimum", 0) <= v <= s["maximum"]:
            if "exclusiveMinimum" not in s or v > s["exclusiveMinimum"]:
                return None
        lower = f"above {s['exclusiveMinimum']:g}" if "exclusiveMinimum" in s else f"at least {s['minimum']:g}"
        return f"{name} needs a {'whole ' if s['type'] == 'integer' else ''}number {lower} and at most {s['maximum']:g}"
    if type(v) is not str or len(v) > s["maxLength"]:
        return f"{name} is not a text of at most {s['maxLength']} characters"
    if re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]", v):
        return f"{name} holds a control character"
    if "minLength" in s and len(v.strip()) < s["minLength"]:
        return f"{name} cannot be blank" if s["minLength"] == 1 else f"{name} needs at least {s['minLength']} characters after trimming"
    if v[:1] == "-" and not s.get("allow_dash"):
        return f"{name} begins with a dash, as an option does; begin it with another character"
    if v not in s.get("enum", [v]):
        return f"{name} is not one of {', '.join(s['enum'])}"
    if "pattern" in s and not re.fullmatch(s["pattern"], v):
        return f"{name} is not an id"
    return f"{name} is not a path in the project (from its top, no .., no link that leads out)" if s.get("path") and bad_path(v) else None


def problem(name, args):
    if not isinstance(name, str) or name not in TOOLS:
        return "Unknown tool"
    if not isinstance(args, dict) or not all(isinstance(k, str) for k in args):
        return "Arguments must be an object with string keys"
    need, fields = TOOLS[name][3:]
    odd, lack = [k for k in args if k not in fields], [k for k in need.split() if k not in args]
    if odd or lack:
        return f"{name} has no field {odd[0][:100]}" if odd else f"{name} needs {', '.join(lack)}"
    # The flag command interprets its first argument as a verb before trying an id.
    if name == "experiment_flag_close" and args["flag"] in ("add", "edit", "list"):
        return "flag names a subcommand instead of a flag id"
    for key, value in args.items():
        if why := wrong(value, fields[key], key):
            return why
    if name == "ask" and not ("question" in args or "thread" in args):
        return "ask needs a question or a thread"
    if name == "edit_finding":
        if args.get("mechanical", False) == args.get("judgment", False):
            return "Choose either mechanical or judgment"
        if args.get("judgment") and not (args.get("where") and args.get("aim")):
            return "A judgment finding needs where and aim"
        if args.get("mechanical") and not (args.get("old") and "new" in args):
            return "A mechanical finding needs old and new"
    if (name == "edit_symbol" or name == "edit_finding" and args.get("mechanical")) and args["old"] == args["new"]:
        return "old and new are the same"
    if name in ("machine_log", "machine_fetch"):
        import remote_read
        if not remote_read.valid_input(args["experiment"], args["path"]):
            return "Give an experiment and one safe relative file name."
    if name == "algebra_check":
        op = args["op"]
        if op == "equal" and "other" not in args:
            return "algebra_check equal needs other"
        if op == "differentiate" and "var" not in args:
            return "algebra_check differentiate needs var"
        if op != "equal" and "other" in args:
            return "other is only used with op equal"
        if op != "differentiate" and "var" in args:
            return "var is only used with op differentiate"
    if name == "work":
        ruling = args.get("ruling")
        blocking = any(point.strip() for point in args.get("blocking", ()))
        if ruling not in experiment.BEFORE and (blocking or any(point.strip() for point in args.get("to_fix", ()))):
            return "Blocking points and notes to fix require a launch ruling"
        if (ruling == "not yet") != blocking:
            return 'Only a "not yet" ruling takes blocking points and it needs at least one'
        if any(k in args for k in ownernote.FIELDS):
            note = ownernote.make(*(args.get(k) for k in ownernote.FIELDS), args.get("flag"))
            if errors := ownernote.problems(note):
                return "Invalid ruling note: " + " ".join(errors)
    return None


def command_input(name, args, *, kind, who):
    """Build (argv, stdin) only. kind and who come from the Lab's run record, never the request."""
    why = problem(name, args)
    if why:
        raise ValueError(why)
    command, by, _, _, fields = TOOLS[name]
    if kind not in ("turn", "thread", "job", "rule"):
        raise ValueError("Unknown caller kind in the Lab's run record")
    if kind == "turn":
        # Helpers share the turn. Its identity cannot be used to attribute a ruling.
        if name == "work" and RULING.intersection(args):
            raise ValueError("A shared turn cannot attribute a ruling to a reviewer")
        who = "archmage" if by == "--by" else None
    elif by and (not isinstance(who, str) or not rules.ID.fullmatch(who)):
        raise ValueError("Missing or invalid caller from the Lab's run record")

    if name == "work" and args.get("ruling") in experiment.BEFORE and who != "referee":
        raise ValueError("Only the referee may issue a launch ruling")
    if name in ("machine_log", "machine_fetch"):
        return [command, args["machine"], "--" + name.removeprefix("machine_"), args["experiment"], args["path"]], ""
    words, options, stdin = command.split(), [], ""
    for key, field in fields.items():
        if key not in args:
            continue
        value = args[key]
        at = field.get("at", "--" + key.replace("_", "-"))
        if at == "":
            words.append(value)
        elif at == "<":
            options.extend(["--from", "-"])
            stdin = value
        elif field.get("together"):
            if value:
                options.extend([at, *value])
        elif field["type"] == "array":
            for item in value:
                if isinstance(item, list):
                    options.extend([at, *item])
                else:
                    options.append(f"{at}={item}")
        elif value is not False:
            options.append(at if value is True else f"{at}={value}")
    if by and who:
        options.append(f"{by}={who}")
    return words + options, stdin
