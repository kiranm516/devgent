"""The sanity run: send each scenario's sample request from plan.md to the service running on
this machine and compare the answer with the sample response. The comparison is made here, by
rule, so the result is the same whoever runs it; nothing in it is an agent's judgement."""
import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from . import ticket as tk

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
# a value the plan cannot know in advance: `{{token}}` is given with --var or DEVGENT_SANITY_TOKEN
VARIABLE = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")
# `<the owner's token>` in a request is a note to a person, and cannot be sent
NOTE = re.compile(r"<[^<>\n]+>")
# in an expected body or header: any value, for a generated id or a time
ANY = "<any>"
LOCAL = ("localhost", "127.0.0.1", "::1")
# what can go wrong between here and a service on this machine
UNREACHED = (OSError, ValueError, http.client.HTTPException)


class SanityError(Exception):
    pass


class Sample:
    def __init__(self, method, path, headers, body, status, expect_headers, expect_body):
        self.method, self.path, self.headers, self.body = method, path, headers, body
        self.status, self.expect_headers, self.expect_body = status, expect_headers, expect_body
        # as the plan writes it: what a result names, so a value given with --var is never recorded
        self.shown = "%s %s" % (method, path)


def digest(text):
    """A short mark of a scenario's sample, to tell a recorded result from a sample changed since."""
    return hashlib.sha1(" ".join((text or "").split()).encode("utf-8")).hexdigest()[:8]


def _message(block):
    """(first line, {header: value}, body) of one fenced block."""
    lines = block.strip("\n").split("\n")
    headers, i = {}, 1
    while i < len(lines) and lines[i].strip():
        name, sep, value = lines[i].partition(":")
        if sep:
            headers[name.strip()] = value.strip()
        i += 1
    return lines[0].strip(), headers, "\n".join(lines[i + 1:]).strip()


def parse(text):
    """The request and expected response in a scenario's sample: the first fenced block that
    starts with a method and a path, and the first that starts with `HTTP/`. (Sample, None), or
    (None, why it cannot be sent)."""
    requests, responses = [], []
    for block in re.findall(r"```[^\n]*\n(.*?)```", text or "", flags=re.S):
        first = block.strip().split("\n")[0].split()
        if len(first) >= 2 and first[0].upper() in METHODS:
            requests.append(_message(block))
        elif first and first[0].upper().startswith("HTTP/"):
            responses.append(_message(block))
    if not requests:
        return None, "no request in the sample (a fenced block starting `POST /path`)"
    if not responses:
        return None, "no expected response in the sample (a fenced block starting `HTTP/1.1 200`)"
    if len(requests) > 1 or len(responses) > 1:
        # which one the service is held to must not be a guess
        return None, ("the sample has more than one request or response block: keep one of each, and write "
                      "what another service answers as a line of text")
    request, response = requests[0], responses[0]
    status = re.search(r"\b(\d{3})\b", response[0])
    if not status:
        return None, "the expected response names no status"
    method, path = request[0].split()[:2]
    if not path.startswith("/") or path.startswith("//"):
        return None, "the request's path must start with one `/` (it is sent to `sanity.base_url`), got %s" % path
    return Sample(method.upper(), path, request[1], request[2], int(status.group(1)), response[1], response[2]), None


def fill(sample, variables):
    """Put the variables into the request and into the response expected. Returns why the
    sample cannot be sent, or None."""
    missing = []

    def put(text):
        def one(m):
            name = m.group(1)
            value = variables.get(name, variables.get(name.lower()))
            if value is None:
                missing.append(name)
                return m.group(0)
            return value
        return VARIABLE.sub(one, text)

    sample.path, sample.body, sample.expect_body = put(sample.path), put(sample.body), put(sample.expect_body)
    sample.headers = {name: put(value) for name, value in sample.headers.items()}
    sample.expect_headers = {name: put(value) for name, value in sample.expect_headers.items()}
    if missing:
        first = sorted(set(missing))[0]
        return "needs %s (--var %s=<value>, or DEVGENT_SANITY_%s in the environment)" % (
            ", ".join("{{%s}}" % m for m in sorted(set(missing))), first, first.upper())
    for part in [sample.path] + list(sample.headers.values()):
        if NOTE.search(part):
            return "the request holds a note for a person, %s: write it as a {{variable}}" % NOTE.search(part).group(0)
    return None


def _differs(expected, actual, where="body"):
    """The first way `actual` fails to hold what `expected` asks, or None. An object may hold
    more fields than the sample names; a list must match item by item; the string `<any>`
    matches any value, for ids and times; 10 and 10.0 are the same number."""
    if isinstance(expected, str) and expected.strip() == ANY:
        return None
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if number(expected) and number(actual):
        return None if expected == actual else "%s: expected %s, got %s" % (where, json.dumps(expected), json.dumps(actual))
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return "%s: expected an object, got %s" % (where, json.dumps(actual)[:80])
        for key, value in expected.items():
            if key not in actual:
                return "%s.%s is missing" % (where, key)
            found = _differs(value, actual[key], "%s.%s" % (where, key))
            if found:
                return found
        return None
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            return "%s: expected a list of %d, got %s" % (where, len(expected), json.dumps(actual)[:80])
        for i, value in enumerate(expected):
            found = _differs(value, actual[i], "%s[%d]" % (where, i))
            if found:
                return found
        return None
    if expected != actual or type(expected) is not type(actual):
        return "%s: expected %s, got %s" % (where, json.dumps(expected), json.dumps(actual)[:80])
    return None


def compare(sample, status, headers, body):
    """Why the answer is not the sample's, or None when it is."""
    if status != sample.status:
        return "status %d, expected %d" % (status, sample.status)
    for name, value in sample.expect_headers.items():
        got = next((v for k, v in headers.items() if k.lower() == name.lower()), None)
        if name.lower() == "content-type" and got is not None:
            # the media type: a charset the service adds is not a difference
            same = got.split(";")[0].strip().lower() == value.split(";")[0].strip().lower()
        else:  # the value as written, with `<any>` for a part the plan cannot know
            pattern = ".+".join(re.escape(part) for part in value.strip().split(ANY))
            same = got is not None and re.fullmatch(pattern, got.strip()) is not None
        if not same:
            return "header %s: expected %s, got %s" % (name, value, got or "none")
    if not sample.expect_body:
        return None
    try:
        expected = json.loads(sample.expect_body)
    except ValueError:
        return None if sample.expect_body.strip() == body.strip() else "body differs from the sample's text"
    try:
        actual = json.loads(body)
    except ValueError:
        return "body is not JSON: %s" % body.strip()[:80]
    return _differs(expected, actual)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx is the service's answer; nothing of the request follows it anywhere


def _open(request, timeout):
    """Open `request` on this machine only: no proxy, no redirect followed, and never a host
    that is not this one, whatever the path made of the URL."""
    host = urllib.parse.urlsplit(request.full_url).hostname
    if host not in LOCAL:
        raise ValueError("%s is not this machine" % host)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    return opener.open(request, timeout=timeout)


def send(base_url, sample, timeout=15):
    """(status, headers, body) of the service's answer; a refusal with a status is an answer."""
    headers = dict(sample.headers)
    data = sample.body.encode("utf-8") if sample.body else None
    if data and not any(name.lower() == "content-type" for name in headers):
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base_url + sample.path, data=data, headers=headers, method=sample.method)
    try:
        with _open(request, timeout) as answer:
            return answer.status, dict(answer.headers.items()), answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as answer:
        return answer.code, dict(answer.headers.items()), answer.read().decode("utf-8", "replace")


def _status(url):
    """The status the service answers `url` with, or None when nothing that speaks HTTP is there."""
    try:
        with _open(urllib.request.Request(url), 3) as answer:
            return answer.status
    except urllib.error.HTTPError as answer:
        return answer.code
    except UNREACHED:
        return None


def _answers(url):
    """Whether the service is up: its ready path answers and reports no error. A 404 there is
    something else on the port."""
    status = _status(url)
    return status is not None and status < 400


class Service:
    """The service on this machine for the length of a run: the one already answering, or one
    started with `sanity.start` and stopped again, with its output in a file."""

    def __init__(self, root, settings):
        self.root, self.settings, self.proc, self.log = root, settings, None, None

    def __enter__(self):
        ready = self.settings.sanity_url + self.settings.sanity_ready
        found = _status(ready)
        if found is not None and found < 400:
            print("using the service already answering at %s (it is left running)" % self.settings.sanity_url)
            return self
        if found is not None:
            raise SanityError("%s answers %d: the service is not ready, or something else is listening on that "
                              "port. Stop it, or fix `sanity.base_url` and `sanity.ready_path`" % (ready, found))
        if not self.settings.sanity_start:
            raise SanityError(
                "nothing answers at %s. Start the service on this machine first, or set `sanity.start` in "
                ".github/devgent.yml to the command that starts it with the other services stubbed" % ready)
        folder = os.path.join(tk.state_dir(self.root), "sanity")
        os.makedirs(folder, exist_ok=True)
        self.log = os.path.join(folder, "service.log")
        print("starting the service: %s\n  its output: %s" % (self.settings.sanity_start, self.log))
        own_group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" \
            else {"start_new_session": True}
        try:
            # an argument list, never a shell line: the settings name a program and its arguments
            windows = os.name == "nt"  # where a backslash is part of a path, not an escape
            argv = [part.strip('"') if windows else part
                    for part in shlex.split(self.settings.sanity_start, posix=not windows)]
            argv[0] = shutil.which(argv[0]) or argv[0]  # `./gradlew` is `gradlew.bat` on Windows
            with open(self.log, "wb") as out:
                self.proc = subprocess.Popen(argv, cwd=self.root, stdout=out, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL, **own_group)
        except (OSError, ValueError, IndexError) as error:
            raise SanityError("`sanity.start` could not be run (%s): %s" % (self.settings.sanity_start, error))
        try:  # whatever ends the wait, an interrupt too, the service does not outlive it
            deadline = time.time() + self.settings.sanity_timeout
            while not _answers(ready):
                if self.proc.poll() is not None or time.time() > deadline:
                    why = "stopped with exit code %s" % self.proc.returncode if self.proc.poll() is not None \
                        else "did not answer at %s within %d seconds" % (ready, self.settings.sanity_timeout)
                    raise SanityError("the service %s; see %s" % (why, self.log))
                time.sleep(1)
        except BaseException:
            self.__exit__()
            raise
        return self

    def _signal(self, sig):
        """Signal the program and everything it started: a launcher may be gone while what it
        started still serves."""
        if os.name == "nt":
            subprocess.call(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(self.proc.pid, sig)

    def __exit__(self, *exc):
        if self.proc is None:
            return
        try:
            self._signal(signal.SIGTERM)
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            try:
                self._signal(getattr(signal, "SIGKILL", signal.SIGTERM))
            except OSError:
                pass
        except OSError:
            pass  # the group is gone already
        self.proc = None
        print("stopped the service")


def variables(pairs, environ=os.environ):
    """`--var name=value` pairs over DEVGENT_SANITY_<NAME> from the environment."""
    out = {name[len("DEVGENT_SANITY_"):].lower(): value for name, value in environ.items()
           if name.startswith("DEVGENT_SANITY_")}
    for pair in pairs or []:
        name, sep, value = pair.partition("=")
        if not sep or not name.strip():
            raise SanityError("--var takes name=value, got %s" % pair)
        out[name.strip()] = value
    return out


def run(root, settings, scenarios, examples, only=None, given=None):
    """Send each scenario's sample and compare. `scenarios` is [(id, text)], `examples` the
    sample text per id. Returns [(id, text, result, detail)] with result passed, failed or
    skipped; a skipped one says why it was not sent."""
    wanted = [(sid, text) for sid, text in scenarios if not only or sid in only]
    ready, results = [], []
    for sid, text in wanted:
        sample, why = parse(examples[sid]) if sid in examples else (None, "no sample in the plan")
        why = why or fill(sample, given or {})
        ready.append((sid, text, None if why else sample, why))
    if not any(sample for _, _, sample, _ in ready):
        return [(sid, text, "skipped", why) for sid, text, _, why in ready]
    with Service(root, settings):
        for sid, text, sample, why in ready:
            if sample is None:
                results.append((sid, text, "skipped", why))
                continue
            try:
                differs = compare(sample, *send(settings.sanity_url, sample))
            except UNREACHED as error:
                differs = "no answer: %s" % (error or type(error).__name__)
            results.append((sid, text, "failed" if differs else "passed",
                            "%s: %s" % (sample.shown, differs) if differs else ""))
    return results
