#!/usr/bin/env python3
import ast
import functools
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "tools" / "ci" / "policy.json").read_text(encoding="utf-8"))
NOT_OURS = {".git", "third_party"}
MODULE = "rill"

TEXT = r'"[^"\\\n]*"'
VALUE = r"(?:" + TEXT + r"|\w+)"
GAP = r"(?:\s|//.*\n)*"
PLAIN_ATTRIBUTE = (r"#!\[" + GAP + r"\w+" + GAP + r"(?:\(" + GAP + VALUE + "(?:" + GAP + "," + GAP + VALUE + ")*" + GAP + "(?:," + GAP + r")?\)" + GAP
                   + "|=" + GAP + TEXT + GAP + r")?\][ \t]*")
PANIC_FREE_DEFAULT = re.compile(
    r"(?:[ \t]*(?:" + PLAIN_ATTRIBUTE + r")?(?://.*)?\n)*[ \t]*#!\[[ \t]*(?:never_panics|total)[ \t]*\][ \t]*(?://.*)?(?:\n|\Z)")
STUB = re.compile(r"\b(todo|unimplemented)\s*!(?!=)")
FOREIGN_CODE = re.compile(r'(?<!r#)\bextern\b(?!\s*"Rattle")')
WHOLE_LINE_COMMENT = re.compile(r"^[ \t]*//(?!.*(?:\*/|-\}|\")).*", re.M)
LOCAL_LABEL = re.compile(r"(?:@@?(?:rill)?)?//(?:packages/([^:/]+)|([^:]*))")
PINNED_ACTION = re.compile(r"actions/[\w-]+(?:/[\w-]+)*@[0-9a-f]{40}")
PLAIN_KEY = re.compile(r" *(- )?([A-Za-z_][\w-]*):(?: +(.*))?")
PLAIN_ITEM = re.compile(r" *- \w[\w./-]*")
PLAIN_VALUE = re.compile(r"[^\s\[\"'|>&*!{?%@`].*|\"[^\"\\]*\"|'[^']*'|\[(?:[\w.*/, -]|\"[\w.*/ -]*\")*\]|")
PINNED_RUNNER = re.compile(r"ubuntu-\d\d\.\d\d")
NOT_CODE = re.compile(r"""//[^\n]*|(?<=\s)--(?=\s)[^\n]*|\{-(?=\s)|/\*|\b[bc]?r(#*)".*?"\1|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\\n])'""", re.S)
MACRO = re.compile(r"\bmacro_rules\s*!\s*(?:r#)?\w+\s*(?=[{(\[])")
ARROW = re.compile(r"=>\s*[{(\[]")
VISIBILITY = re.compile(r"\$\s*(\w+)\s*:\s*vis\b")
PUBLIC_FUNCTION = re.compile(r"\bpub\s+(?:(?:const|unsafe|safe|async|asm|extern(?:\s+\$<\w+>)?)\s+)*fn\s+(?:r#)?(\$?\w+)")
TRAIT_FUNCTION = re.compile(r"\bfn\s+(?:r#)?(\$?\w+)")
OWNER = re.compile(r"(?:^|(?<=[][{};()*+?]))[ \t]*(pub\s+)?(?:unsafe\s+)?(trait|impl)\b((?:[^{;\[]|\[(?:[^\[\]]|\[[^\]]*\])*\])*)\{", re.M)
CLAUSE = re.compile(r"(?<![\w#':])(?:(ensures|always|spec(?!\s+defaults\b))|spec|requires|canceled|panics_only_if|total_if|ghost)\b\s*(?:\*\s*)?(?:(?:r#)?\w+\*?)?\s*:?\s*\Z|\bfor\s+(?:\$<\w+>)?\s*\Z")
GENERIC_IMPL = re.compile(r"\bimpl\s*(?=<)")
OF_QUERY = re.compile(r"\s*((?:::\s*)?(?:(?:r#)?\w+\s*::\s*)*)(?:r#)?Query\b\s*(?:(?:::\s*)?<\s*>\s*)?for\b")
BRACKETS = {"{": "}", "[": "]", "(": ")"}
COMMENTS = {"/*": re.compile(r"/\*|\*/"), "{-": re.compile(r"\{-|-\}")}
RATTLE_RULES = "@rattle//bazel:rules.bzl"
CHECKED_RULES = {"rattle_library", "rattle_binary", "rattle_test"}
CHECKED_ARGUMENTS = {"proved", "proves_on_build", "unproved", "unproved_tests", "axioms", "cc_deps", "rust_deps", "tags"}
PLAIN_ARGUMENTS = {"name", "deps", "test_deps", "crate", "size", "timeout", "visibility", "const_eval", "stack_size", "table_space"}
COLLECTING_JOB = """
  verify:
    name: Verify (bazel build and test)
    runs-on: ubuntu-26.04
    needs: [OTHERS]
    if: always()
    steps:
      - name: Every job succeeded
        env:
          RESULTS: ${{ join(needs.*.result, ' ') }}
        run: |
          echo "$RESULTS"
          for result in $RESULTS; do [ "$result" = success ] || exit 1; done
"""
BUILD_FILES = ("BUILD.bazel", "BUILD")
SOURCES = {".rt", ".rs"}
PROGRAMS = ("examples", "templates", "apps")
ATTRIBUTE = re.compile(r"\s*#\s*!?\s*\[")
ATTRIBUTE_NAME = re.compile(r"\s*(?:r#)?(\w*(?:\s*::\s*\w+)*)\s*")
FUNCTION = re.compile(r"\s*(?:(?:pub(?:\([^)]*\))?|async|unsafe)\s+)*fn\s+(?:r#)?(\w+)")
NEVER_PANICS = re.compile(r"#\s*\[\s*never_panics\s*\](?:\s*#\s*\[[^\]]*\])*\s*(?:pub\s+)?(?:async\s+)?\Z")
UNCONFINED = re.compile(r"\bunconfined\b")
MAIN = re.compile(r"\bfn\s+main\b")
PLAIN_MAIN = re.compile(r"\s*\(\s*\)\s*(?:->\s*\w+\s+)?(?=\w|\{)")


def files_under(directory, accept):
    base = ROOT / directory
    if not base.is_dir():
        return
    for parent, subdirectories, names in os.walk(base):
        subdirectories[:] = [d for d in subdirectories if Path(parent, d).relative_to(ROOT).as_posix() not in NOT_OURS]
        for name in names:
            path = Path(parent) / name
            if accept(path):
                yield path


def text_of(source):
    """A source without the lines that are only a comment. Other comments and texts stay, so they can't name what is refused,
    and nothing that is code gets lost."""
    return WHOLE_LINE_COMMENT.sub("", source.read_text(encoding="utf-8"))


def files_of(package, accept):
    """The files of one Bazel package, without those of the packages in folders below it."""
    for path in files_under(package, accept):
        between = path.relative_to(ROOT / package).parents
        if not any(is_package(ROOT / package / folder) for folder in between if folder != Path(".")):
            yield path


def chosen(accept, folders=(".",), packages=None):
    """The files below these folders, or, if packages are given, those of these packages alone, which lie below the folders."""
    if packages is None:
        found = (path for folder in folders for path in files_under(folder, accept))
    else:
        found = (path for package in packages for path in files_of(package, accept))
    return sorted({path for path in found if any((ROOT / folder) in path.parents for folder in folders)})


def is_package(folder):
    return any((folder / name).is_file() for name in BUILD_FILES)


def is_ignored(build_file):
    return build_file.name == "BUILD" and build_file.with_name("BUILD.bazel").is_file()


def link_problems(packages=None):
    """The folders behind a link, into which no other check here looks, in our libraries and programs or in these packages."""
    links = set()
    for base in [ROOT / folder for folder in (("packages", *PROGRAMS) if packages is None else packages)]:
        links.update(path for path in (base, *base.parents) if ROOT in path.parents and path.is_symlink())
        for parent, subfolders, _ in os.walk(base):
            links.update(path for path in (Path(parent, name) for name in subfolders) if path.is_symlink())
            if packages is not None:
                subfolders[:] = [name for name in subfolders if not is_package(Path(parent, name))]
    for path in sorted(links):
        yield "{}: is a link to a folder, which is not checked (REQ-VER-006, REQ-APP-003)".format(path.relative_to(ROOT))


def rules_of(build_file):
    """The line and arguments of each rule in a build file, where the arguments are None if this can't check the statement.
    Starlark's calls and literals are also Python's."""
    try:
        statements = ast.parse(build_file.read_text(encoding="utf-8")).body
    except (OSError, SyntaxError, ValueError) as error:
        yield getattr(error, "lineno", None) or 1, None
        return
    for statement in statements:
        call = statement.value if isinstance(statement, ast.Expr) else None
        name = call.func.id if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) else None
        try:
            values = [ast.literal_eval(value) for value in call.args] if name else []
            arguments = {argument.arg: ast.literal_eval(argument.value) for argument in call.keywords} if name else {}
        except (TypeError, ValueError):
            yield statement.lineno, None
            continue
        if name == "load" and values[:1] == [RATTLE_RULES] and all(value in list(CHECKED_RULES) for value in values[1:]) and not arguments:
            continue
        is_checked = name in CHECKED_RULES and not values and set(arguments) <= CHECKED_ARGUMENTS | PLAIN_ARGUMENTS
        yield statement.lineno, arguments if is_checked else None


def rule_problems(packages=None):
    for build_file in chosen(lambda p: p.name in BUILD_FILES, packages=packages):
        package = str(build_file.parent.relative_to(ROOT))
        if is_ignored(build_file):
            yield "{}: Bazel ignores it, since there is a BUILD.bazel beside it".format(build_file.relative_to(ROOT))
        for line_number, arguments in rules_of(build_file):
            location = "{}:{}".format(build_file.relative_to(ROOT), line_number)
            if arguments is None:
                yield "{}: only {} with these arguments, written as literals, can be checked: {}".format(
                    location, ", ".join(sorted(CHECKED_RULES)), ", ".join(sorted(CHECKED_ARGUMENTS | PLAIN_ARGUMENTS))
                )
                continue
            is_proved = arguments.get("proved", True) is True and arguments.get("proves_on_build", True) is True
            if not is_proved or arguments.get("unproved") or arguments.get("unproved_tests"):
                if package not in POLICY["unproved_allowed"]:
                    yield "{}: skips proofs (REQ-VER-003)".format(location)
            if arguments.get("tags") and package not in POLICY["left_out_allowed"]:
                yield "{}: has tags, which can leave it out of `bazel build //...` (REQ-VER-003)".format(location)
            for axiom in arguments.get("axioms", []):
                if axiom not in POLICY["axioms_allowed"]:
                    yield "{}: axiom {} is not allowed (REQ-VER-004)".format(location, axiom)
            if any(arguments.get(name) is not None for name in ("cc_deps", "rust_deps")):
                yield "{}: links foreign code (REQ-VER-012)".format(location)


def source_problems(packages=None):
    for source in chosen(lambda p: p.suffix in SOURCES, packages=packages):
        is_library = source.relative_to(ROOT).parts[0] == "packages"
        code = text_of(source)
        for pattern, problem in ((STUB, "stub in a library (REQ-VER-007)"), (FOREIGN_CODE, "foreign code (REQ-VER-012)")):
            for found in pattern.finditer(code):
                if pattern is FOREIGN_CODE or is_library:
                    yield "{}:{}: {}".format(source.relative_to(ROOT), code.count("\n", 0, found.start()) + 1, problem)


def parameters_at(code, start):
    """The parameters between the angle brackets that open here, and where the code goes on. An arrow closes none, nor does an operator
    in other brackets."""
    opened, begin, parameters = [], start + 1, []
    for mark in re.compile(r"[-=]>|[<>(){}\[\],]").finditer(code, start):
        if mark[0] in ("<", "(", "{", "["):
            opened.append(mark[0])
        elif mark[0] == ">" and opened[-1] == "<":
            opened.pop()
        elif mark[0] in (")", "}", "]"):
            while opened and opened.pop() != {")": "(", "}": "{", "]": "["}[mark[0]]:
                pass
        if not opened or opened == ["<"] and mark[0] == ",":
            parameters.append(code[begin : mark.start()].strip())
            begin = mark.end()
        if not opened:
            return parameters, mark.end()
    return parameters, len(code)


def may_be_of_database(path):
    """Whether a `Query` that is named with this path before it can be that of rill-db. Nothing here follows imports, so it can unless
    the path names another module."""
    names = re.findall(r"\w+", path)
    return not names or names[-1] in ("rill_db", "self", "super", "crate")


def query_problems(packages=None):
    """A query with parameters has a text for each instance. This finds it where it is written out, not what a macro, a renamed import or
    the path of another module hides."""
    for source in chosen(lambda p: p.suffix in SOURCES, packages=packages):
        code = code_of(source)
        for found in GENERIC_IMPL.finditer(code):
            parameters, end = parameters_at(code, found.end())
            query = OF_QUERY.match(code, end)
            if query and may_be_of_database(query[1]) and any(parameter and not parameter.startswith("'") for parameter in parameters):
                yield "{}:{}: a `Query` with type or const parameters has more than one text; if it is another trait, name it with its module (REQ-DB-002)".format(
                    source.relative_to(ROOT), code.count("\n", 0, found.start()) + 1)


def packages_in(value):
    """The packages whose labels are in an argument, and the folders of other labels in this repository."""
    if isinstance(value, str):
        label = LOCAL_LABEL.match(value)
        return {label[1] or "//" + label[2]} if label else set()
    return set().union(*map(packages_in, value)) if isinstance(value, (list, tuple, dict)) else set()


def layer_problems(packages=None):
    """@req REQ-NFR-010"""
    layers = {package: depth for depth, packages in enumerate(POLICY["layers"]) for package in packages}
    if len(layers) < sum(map(len, POLICY["layers"])):
        yield "tools/ci/policy.json: a package is in two layers (REQ-NFR-010)"
    for build_file in chosen(lambda p: p.name in BUILD_FILES, ["packages"], packages):
        package = build_file.relative_to(ROOT / "packages").parts[0]
        location = build_file.relative_to(ROOT)
        if package not in layers:
            yield "{}: no layer in tools/ci/policy.json (REQ-NFR-010)".format(location)
            continue
        for line_number, arguments in rules_of(build_file):
            others = [packages_in(value) for name, value in (arguments or {}).items() if name != "visibility"]
            for other in sorted(set().union(*others) - {package}):
                if layers.get(other, len(layers)) >= layers[package]:
                    yield "{}:{}: depends on {}, which is not in a layer below (REQ-NFR-010)".format(location, line_number, other)


class Unreadable(Exception):
    pass


def entries_of(workflow):
    """The path, in lower case as GitHub reads keys in any, and the value of each key in a workflow, in a small part of YAML where a line means what it shows. Any other line is
    refused, such as one that goes on with the value before it, a key or an open text in quotes, an anchor or a mapping in braces."""
    text = workflow.read_text(encoding="utf-8")
    if not all(" " <= character <= "~" or character == "\n" for character in text):
        raise Unreadable("a character that is not plain ASCII")
    entries, above, block, deepest = [], [], None, None
    for number, line in enumerate(text.split("\n"), 1):
        indent = len(line) - len(line.lstrip(" "))
        if not line.strip() or block is not None and indent > block or line.lstrip(" ").startswith("#"):
            continue
        block = None
        key, item = PLAIN_KEY.fullmatch(line), PLAIN_ITEM.fullmatch(line)
        if not key and not item or deepest is not None and indent > deepest:
            raise Unreadable("line {}".format(number))
        if not key:
            deepest = indent
            continue
        column, value = indent + len(key[1] or ""), re.sub(r"(^| +)#.*", "", key[3] or "").strip()
        while above and above[-1][0] >= column:
            above.pop()
        above.append((column, key[2].lower()))
        entries.append((tuple(name for _, name in above), value))
        if value in ("|", "|-", ">", ">-"):
            block = column
        elif not PLAIN_VALUE.fullmatch(value):
            raise Unreadable("line {}".format(number))
        deepest = column if value else None
    return entries


def token_problems(name, entries):
    permissions = [entry for entry in entries if entry[0][0] == "permissions" or entry[0][:1] + entry[0][2:3] == ("jobs", "permissions")]
    if [entry for entry in permissions if entry[0][0] != "jobs"] != [(("permissions",), ""), (("permissions", "contents"), "read")]:
        yield "{}: needs `permissions:` with `contents: read` alone (REQ-VER-010)".format(name)
    for job in sorted({path[1] for path, _ in permissions if path[0] == "jobs" and len(path) > 1}):
        granted, of_job = POLICY["may_write"].get("{}:{}".format(name, job)), ("jobs", job)
        if granted is None:
            yield "{}: the job {} has permissions that `may_write` in tools/ci/policy.json doesn't give it (REQ-VER-010)".format(name, job)
            continue
        wanted = [(of_job + ("permissions",), "")] + [(of_job + ("permissions", scope), "write") for scope in granted["scopes"]]
        if [entry for entry in permissions if entry[0][:2] == of_job] != wanted:
            yield "{}: the job {} has other permissions than `may_write` gives it (REQ-VER-010)".format(name, job)
        if [value for path, value in entries if path[:2] == of_job and len(path) == 3 and path[2] == "if"] != [granted["if"]]:
            yield "{}: the job {} writes under another condition than `may_write` says (REQ-VER-010)".format(name, job)


def action_problems(name, entries):
    """Only GitHub's own actions are allowed: nothing here reads what others use, or those of this repository."""
    for path, value in entries:
        if path[-1] == "uses" and not PINNED_ACTION.fullmatch(value):
            yield "{}: {} is not an action of github.com/actions, pinned to a commit (REQ-NFR-008)".format(name, value)


def runner_problems(name, entries):
    for job in sorted({path[1] for path, _ in entries if path[0] == "jobs" and len(path) > 1}):
        runners = [value for path, value in entries if path[:2] == ("jobs", job) and path[2:3] == ("runs-on",)]
        if len(runners) != 1 or not PINNED_RUNNER.fullmatch(runners[0]):
            yield "{}: the job {} doesn't name one version of its runner, as in ubuntu-26.04 (REQ-NFR-008)".format(name, job)


def check_problems(name, text, entries):
    """Whether a workflow runs all that `must_run` lists, whatever else happens, and its last job, which GitHub requires, needs all others."""
    wanted = POLICY["must_run"].get(name)
    if wanted is None:
        return
    jobs = list(dict.fromkeys(path[1] for path, _ in entries if path[0] == "jobs" and len(path) > 1))
    if not text.endswith(COLLECTING_JOB.replace("OTHERS", ", ".join(jobs[:-1]))):
        yield "{}: doesn't end with the job that fails unless all others succeeded, as COLLECTING_JOB in tools/ci/policy.py has it".format(name)
    if {path[0] for path, _ in entries} != {"name", "on", "permissions", "concurrency", "jobs"} or [
        (path, value) for path, value in entries if path[:2] == ("on", "pull_request")
    ] != [(("on", "pull_request"), "")]:
        yield "{}: has to run on each pull request, without other settings for all jobs".format(name)
    for job, commands in wanted.items():
        of_job = [(path[2:], value) for path, value in entries if path[:2] == ("jobs", job)]
        if {path[0] for path, _ in of_job if path} - {"name", "runs-on", "needs", "timeout-minutes", "steps"}:
            yield "{}: the job {} has a key that could leave it out or hide that it fails".format(name, job)
        steps = re.search(r"^  {}:\n(?:(?!  [^\s#]).*\n)*".format(re.escape(job)), text, re.M)
        for command in commands:
            step = r"^      - name: .*\n        run: {}\n(?=(?: *#.*\n|\n)*(?:      - |  [^\s#]|\Z))".format(re.escape(command))
            if not steps or not re.search(step, steps[0], re.M):
                yield "{}: the job {} doesn't have a step of only a name and `run: {}`".format(name, job, command)


def job_problems():
    folders = [ROOT / ".github/workflows", ROOT / "templates/repository/.github/workflows"]
    for workflow in sorted(path for folder in folders for path in folder.glob("*") if path.suffix in (".yml", ".yaml")):
        name = str(workflow.relative_to(ROOT))
        try:
            entries = entries_of(workflow)
        except Unreadable as reason:
            yield "{}: {} is not in the plain YAML that can be checked (REQ-VER-010)".format(name, reason)
            continue
        yield from token_problems(name, entries)
        yield from runner_problems(name, entries)
        yield from action_problems(name, entries)
        yield from check_problems(name, workflow.read_text(encoding="utf-8"), entries)
    for name in POLICY["must_run"]:
        if not (ROOT / name).is_file():
            yield "{}: is missing".format(name)


def library_problems(packages=None):
    for library_root in chosen(lambda p: p.parent.name == "src" and p.name in ("lib.rt", "lib.rs"), ["packages"], packages):
        if not PANIC_FREE_DEFAULT.match(text_of(library_root)):
            yield "{}: needs #![never_panics] or #![total] on a line of its own, after only // comments and attributes such as #![name(\"text\")] (REQ-VER-006)".format(library_root.relative_to(ROOT))


def after_bracket(code, start):
    opening, depth = code[start], 0
    for place in range(start, len(code)):
        depth += (code[place] == opening) - (code[place] == BRACKETS[opening])
        if not depth:
            return place + 1
    return len(code)


def after_comment(text, start, marks):
    """The end of the comment that starts here, with those inside it. One that never ends is not left out."""
    depth = 0
    for mark in marks.finditer(text, start):
        depth += 1 if mark[0] in COMMENTS else -1
        if not depth:
            return mark.end()
    return start + 2


def code_of(source, of_text=lambda text: " "):
    """A source with a space for each comment and, unless it is told otherwise, each text, and the same lines."""
    text = source.read_text(encoding="utf-8")
    if source.suffix == ".antt":
        text = text.replace("{-", "{- ")
    kept, place = [], 0
    while found := NOT_CODE.search(text, place):
        end = after_comment(text, found.start(), COMMENTS[found[0]]) if found[0] in COMMENTS else found.end()
        is_comment = found[0].startswith(("//", "--", "/*", "{-"))
        kept += [text[place : found.start()], " " if is_comment else of_text(found[0]), "\n" * text.count("\n", found.start(), end)]
        place = end
    return "".join(kept) + text[place:]


def has_contract(code, place, wanted=("ensures", "always", "spec")):
    """Whether what comes before the body of the function named at this place has such a clause on what it does, and not only one on
    when it may be called."""
    while True:
        found = re.compile(r"[{;\[]|\Z").search(code, place)
        clause = CLAUSE.search(code, place, found.start())
        if found[0] == "{" and clause and clause[1] in wanted:
            return True
        if found[0] != "[" and not (found[0] == "{" and clause):
            return False
        place = after_bracket(code, found.start())


def type_named_in(header):
    header = header.replace("->", "")
    while re.search(r"<[^<>]*>", header):
        header = re.sub(r"<[^<>]*>", "", header)
    return re.search(r"\w+(?:::\w+)*", header.split(" for ")[-1])[0]


def with_visibility(code):
    """The same lines, with `pub` in what a rule of a macro expands to wherever it has a `$name` that the rule takes as `$name:vis`."""
    kept, place = [], 0
    for macro in MACRO.finditer(code):
        if macro.start() < place:
            continue
        rule, end = macro.end() + 1, after_bracket(code, macro.end()) - 1
        for arrow in ARROW.finditer(code, rule, end):
            taken = code[rule : arrow.start()]
            if arrow.start() < rule or any(taken.count(opening) != taken.count(closing) for opening, closing in BRACKETS.items()):
                continue
            kept.append(code[place : arrow.end()])
            rule = place = after_bracket(code, arrow.end() - 1)
            given = re.compile(r"\$\s*(?:{})\b(?!\s*:(?!:))".format("|".join(VISIBILITY.findall(taken)) or "(?!)"))
            kept.append(given.sub(lambda name: "pub" + "\n" * name[0].count("\n"), with_visibility(code[arrow.end() : place])))
    return "".join(kept) + code[place:]


def public_functions(code):
    """The name, with that of its type or trait, and the place of each public function."""
    owners = [(owner, after_bracket(code, owner.end() - 1)) for owner in OWNER.finditer(code)]
    named = {}
    for owner, end in owners:
        functions = TRAIT_FUNCTION if owner[1] and owner[2] == "trait" else PUBLIC_FUNCTION
        for found in functions.finditer(code, owner.end(), end):
            before = code[owner.end() : found.start()]
            if before.count("{") == before.count("}"):
                named[found.end()] = type_named_in(owner[3]) + "::" + found[1]
    for found in PUBLIC_FUNCTION.finditer(code):
        named.setdefault(found.end(), found[1])
    for place, name in sorted(named.items()):
        yield name, place


def contract_problems(packages=None):
    excepted = set(POLICY["without_contract"])
    sources = chosen(lambda p: p.suffix in SOURCES and p.relative_to(ROOT).parts[2:3] == ("src",), ["packages"], packages)
    if packages is not None:
        excepted = {entry for entry in excepted if ROOT / entry.split(", ")[0] in sources}
    for source in sources:
        code = with_visibility(code_of(source))
        path = source.relative_to(ROOT)
        if code.count("{") != code.count("}"):
            yield "{}: its braces can't be told apart from those in comments and texts (REQ-VER-001)".format(path)
        for name, place in public_functions(code):
            if has_contract(code, place):
                continue
            entry = "{}, {}".format(path, name)
            if entry in excepted:
                excepted.discard(entry)
                if not (POLICY["without_contract"][entry] or "").strip():
                    yield "tools/ci/policy.json: `without_contract` gives no reason for {} (REQ-VER-001)".format(entry)
            else:
                yield "{}:{}: no clause says what the public function {} does (REQ-VER-001)".format(path, code.count("\n", 0, place) + 1, name)
    for name in sorted(excepted):
        yield "tools/ci/policy.json: `without_contract` lists {}, which has a contract or doesn't exist (REQ-VER-001)".format(name)


def precondition_problems():
    """The compiler doesn't tie a lemma to the clauses that it is about, so `preconditions.json` has their text. Whoever changes them has to
    look at the lemma again. A `spec` has its precondition among others, so all of it is written there."""
    here = "tools/ci/preconditions.json"
    listed = {}
    for entry in json.loads((ROOT / here).read_text(encoding="utf-8")):
        if not entry["functions"] or not entry["met_by"] and not entry.get("not_shown", "").strip():
            yield "{}: an entry has no function, or neither a lemma nor a reason (REQ-VER-008)".format(here)
        for lemma in entry["met_by"]:
            if not is_stated(lemma):
                yield "{}: there is no lemma {} in a file that cites REQ-VER-008 (REQ-VER-008)".format(here, lemma)
        for function in entry["functions"]:
            if function in listed:
                yield "{}: lists {} twice (REQ-VER-008)".format(here, function)
            listed[function] = entry["requires"]
    left = set(listed)
    for source in chosen(lambda p: p.suffix in SOURCES and p.relative_to(ROOT).parts[2:3] == ("src",), ["packages"]):
        code, path = with_visibility(code_of(source, in_figures)), source.relative_to(ROOT)
        for name, place in public_functions(code):
            required = " ".join(text for word, text in clauses_of(code, place) if word in ("requires", "spec"))
            function = "{}, {}".format(path, name)
            if not required:
                continue
            left.discard(function)
            where = "{}:{}".format(path, code.count("\n", 0, place) + 1)
            if function not in listed:
                yield "{}: {} names no lemma that the precondition of {} can be met (REQ-VER-008)".format(where, here, name)
            elif listed[function] != required:
                yield "{}: {} doesn't have the precondition of {}, so see whether its lemma is still about it (REQ-VER-008)".format(where, here, name)
    for function in sorted(left):
        yield "{}: lists {}, which has no precondition or doesn't exist (REQ-VER-008)".format(here, function)


def clauses_of(code, place):
    """The keyword and the text of each clause of the function named at this place, in code whose texts are `in_figures`."""
    while True:
        found = re.compile(r"[{;\[]|\Z").search(code, place)
        clause = CLAUSE.search(code, place, found.start())
        if found[0] != "[" and not (found[0] == "{" and clause):
            return
        end = after_bracket(code, found.start())
        if found[0] == "{":
            text = " ".join(code[found.start() : end].split())
            yield re.match(r"\w+", clause[0])[0], re.sub(r"\$<([0-9a-f]+)>", lambda figures: bytes.fromhex(figures[1]).decode(), text)
        place = end


def lemma_problems():
    """A wrong version may name a lemma that says why the specification refuses it. It says so only if a build proves it."""
    here = "tools/ci/wrong_versions.json"
    for version in json.loads((ROOT / here).read_text(encoding="utf-8")):
        if "lemma" in version and not is_stated(version["lemma"], version["requirement"]):
            yield "{}: there is no lemma {} in a file that cites {} (REQ-VER-009)".format(here, version["lemma"], version["requirement"])


@functools.lru_cache(maxsize=None)
def trace_script():
    """`trace.py` beside this file. Python runs this one with `-I`, which leaves its folder out of the search, and has a `trace` of its own."""
    spec = importlib.util.spec_from_file_location("rill_trace", Path(__file__).with_name("trace.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def in_figures(text):
    """A text in quotes as something in which no pattern for code finds anything."""
    return "$<{}>".format(text.encode().hex())


def is_left_to_bazel(folder):
    """Whether `bazel build //...` looks into this folder of the repository."""
    ignored = ROOT / ".bazelignore"
    lines = ignored.read_text(encoding="utf-8").split() if ignored.is_file() else []
    return not any((folder + "/").startswith(line.rstrip("/") + "/") for line in lines)


def is_stated(lemma, requirement="REQ-VER-008"):
    """Whether this lemma is in a module of a package, which a build proves, and the module cites the requirement."""
    path, name = lemma.split(", ")
    module = re.fullmatch(r"((?:packages|examples|tests)(?:/\w+)+)/(proofs|lemmas)/(\w+)\.antt", path)
    if not module or not (ROOT / path).is_file() or not is_left_to_bazel(module[1]):
        return False
    if any(module[1] in POLICY[left_out] for left_out in ("left_out_allowed", "unproved_allowed")):
        return False
    build_files = [ROOT / module[1] / name for name in BUILD_FILES if (ROOT / module[1] / name).is_file()]
    if not any(crates_of(build_file, tested=False) for build_file in build_files if not is_ignored(build_file)):
        return False
    root = ROOT / module[1] / "specs/Lib.antt"
    if module[2] == "lemmas" and not (root.is_file() and re.search(r"^pub mod Lemmas$", code_of(root), re.M)):
        return False
    parent = ROOT / module[1] / {"proofs": "proofs/Lib.antt", "lemmas": "specs/Lemmas.antt"}[module[2]]
    if ROOT / path != parent and not (parent.is_file() and re.search(r"^pub mod {}$".format(module[3]), code_of(parent), re.M)):
        return False
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    if not any(requirement in trace_script().cited_in(line)[0] for line in lines if line.lstrip().startswith("--")):
        return False
    declared = r"^(?:pub )?{0}(?: \{{\w+\}})?\s*:\s|^( +)pub {0}\s*:\s[^\n]*\n(?:\1 [^\n]*\n)*\1{0}\s".format(re.escape(name))
    return bool(re.search(declared, code_of(ROOT / path), re.M))


def says_always(code, place):
    """Whether a `main` has an `always` clause. It may return nothing or a type of one name, so that no type passes for a clause."""
    header = PLAIN_MAIN.match(code, place)
    return bool(header) and has_contract(code, header.end(), ("always",))


def program_problems(packages=None):
    """A program may be proved and still promise nothing: its `main` has to say what holds at any time."""
    for source in chosen(lambda p: p.suffix in SOURCES, PROGRAMS, packages):
        path, code = source.relative_to(ROOT), code_of(source)
        for found in UNCONFINED.finditer(code):
            yield "{}:{}: `unconfined` lets a function do any input and output, whatever is proved (REQ-APP-002)".format(path, code.count("\n", 0, found.start()) + 1)
        if source.parent.name != "src" or source.stem != "main":
            continue
        mains = [found for found in MAIN.finditer(code) if code.count("{", 0, found.start()) == code.count("}", 0, found.start())]
        if source.suffix != ".rt" or len(mains) != 1 or not says_always(code, mains[0].end()):
            yield "{}: needs one `fn main()`, which returns nothing or a type of one name, with an `always` clause on what the program may have done at any time (REQ-APP-003)".format(path)
        elif not NEVER_PANICS.search(code, 0, mains[0].start()):
            yield "{}: `main` needs #[never_panics] (REQ-APP-004)".format(path)


def whole_label(label, build_file):
    """The label with its package and name, as it is meant in this build file."""
    label = re.sub(r"^@@?(?:{})?(?=//)".format(re.escape(MODULE)), "", label)
    if label.startswith("@"):
        return label
    if not label.startswith("//"):
        return "//{}:{}".format(build_file.parent.relative_to(ROOT).as_posix(), label.lstrip(":"))
    return label if ":" in label else "{}:{}".format(label, label.rsplit("/", 1)[-1])


def crates_of(build_file, tested):
    """The crates that a build file has, or those that it has a test of."""
    rules = [arguments for _, arguments in rules_of(build_file) if arguments]
    names = [rule["crate"] for rule in rules if "crate" in rule] if tested else [rule.get("name") for rule in rules if "crate" not in rule]
    return {whole_label(name, build_file) for name in names if isinstance(name, str)}


def parts_of(code, start):
    """What is between the commas in the brackets that open here, and where the code goes on, or None if they don't close."""
    closing, begin, parts = [], start + 1, []
    for index in range(start, len(code)):
        character = code[index]
        if character in "([{":
            closing.append(")]}"["([{".index(character)])
        elif character in ")]}" and character != closing.pop():
            return None
        if not closing or len(closing) == 1 and character == ",":
            parts.append(code[begin:index])
            begin = index + 1
        if not closing:
            return parts, index + 1
    return None


def names_of(attribute):
    """The name of an attribute, or for a `cfg_attr` those of the attributes that it may give."""
    names, waiting = set(), [attribute]
    while waiting:
        each = waiting.pop()
        name = ATTRIBUTE_NAME.match(each)
        if name[1] == "cfg_attr" and each[name.end():]:
            waiting += parts_of(each, name.end())[0][1:]
        else:
            names.add(name[1])
    return names


def marked(code):
    """The names of the attributes that stand before one item, and where that starts. An attribute that doesn't close
    counts as that of a test, since it may have been meant so, and the compiler may never see this file."""
    end = 0
    while first := ATTRIBUTE.search(code, end):
        names, attribute, end = set(), first, first.end()
        while attribute:
            closed = parts_of(code, attribute.end() - 1)
            if not closed:
                names, end = names | {"test"}, attribute.end()
                break
            end = closed[1]
            names |= names_of(code[attribute.end():end - 1])
            attribute = ATTRIBUTE.match(code, end)
        yield names, end


def tests_of(code):
    """The name of each test, or None for one whose name isn't written out."""
    functions = [FUNCTION.match(code, start) for names, start in marked(code) if "test" in names]
    return [function and function[1] for function in functions]


def test_problems(packages=None):
    """A build checks the proofs of a test but doesn't run it, and nothing says that its rule is missing or that it is left out."""
    tested = set().union(*(crates_of(file, True) for file in chosen(lambda p: p.name in BUILD_FILES and not is_ignored(p))))
    for build_file in chosen(lambda p: p.name in BUILD_FILES, packages=packages):
        is_tested = tested & crates_of(build_file, False)
        for source in sorted(files_of(build_file.parent.relative_to(ROOT), lambda p: p.suffix in SOURCES)):
            code, path = code_of(source), source.relative_to(ROOT)
            if tests_of(code) and not is_tested:
                yield "{}: has a test, but there is no rattle_test of a crate in {}".format(path, build_file.relative_to(ROOT))
            if any("ignore" in names for names, _ in marked(code)):
                yield "{}: `#[ignore]` leaves out a test".format(path)


def main():
    problems = [
        problem
        for find in (link_problems, library_problems, test_problems, rule_problems, source_problems, query_problems, contract_problems, precondition_problems, lemma_problems, program_problems, layer_problems, job_problems)
        for problem in find()
    ]

    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") else "error: "
    for problem in problems:
        print(prefix + problem, file=sys.stderr)
    print("policy: {} problem(s)".format(len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
