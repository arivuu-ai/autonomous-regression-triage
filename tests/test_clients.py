"""The code that talks to a model: the Ollama client against a small local HTTP server that
behaves like one (so the real streaming and timeout paths run), and the Claude client against
a stand-in for the SDK. No model and no network beyond 127.0.0.1."""
import json, socket, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace as NS

import anthropic, httpx, pytest
import conftest  # noqa: F401  (puts triage/ on the path)
import fix

ANSWER = dict(root_cause="r", why_these_tests_fail="w", confidence="low", edits=[], review_notes="")
ASK = [{"role": "user", "content": "the evidence"}]


class FakeOllama:
    """`script` is a list of steps for each request in turn: a dict is sent as one NDJSON line,
    a number is a pause in seconds, ("status", n, text) answers with an HTTP error, and running
    out of steps closes the connection."""
    def __init__(self, *scripts):
        self.scripts, self.requests = list(scripts), []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, body))
                script = outer.scripts.pop(0)
                if script and isinstance(script[0], tuple):
                    _, code, text = script[0]
                    self.send_response(code)
                    self.end_headers()
                    self.wfile.write(text.encode())
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                try:
                    for s in script:
                        if isinstance(s, dict):
                            self.wfile.write(json.dumps(s).encode() + b"\n")
                            self.wfile.flush()
                        else:
                            time.sleep(s)
                except OSError:
                    pass                      # the client gave up, as it should
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.host = f"127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def ollama(monkeypatch):
    made = []

    def make(*scripts):
        made.append(FakeOllama(*scripts))
        return made[-1]
    for k, v in dict(LOCAL_IDLE=1, LOCAL_TIMEOUT=30, LOCAL_FINISH=0, LOCAL_CTX=4096, LOCAL_MAX_OUT=512, BLIND=False).items():
        monkeypatch.setattr(fix, k, v)
    yield make
    for s in made:
        s.close()


def chunk(content="", thinking=None, **kw):
    return dict(message=dict(content=content, **({"thinking": thinking} if thinking else {})), **kw)


def done(reason="stop", tin=100, tout=40, content=""):
    return chunk(content, done=True, done_reason=reason, prompt_eval_count=tin, eval_count=tout)


def failure(tier):
    with pytest.raises(fix.ModelError) as e:
        fix.ask(tier, ASK)
    return e.value


def test_ollama_reply_is_assembled_from_the_stream(ollama):
    text = json.dumps(ANSWER)
    s = ollama([chunk(thinking="hmm"), chunk(text[:10]), 0.05, chunk(text[10:]), done()])
    prop, reply, tin, tout = fix.ask(f"some-model:7b@{s.host}", ASK)
    assert prop.root_cause == "r" and reply == text and (tin, tout) == (100, 40) and not fix.LAST.finished
    (path, body), = s.requests
    assert path == "/api/chat" and body["model"] == "some-model:7b" and body["stream"] is True
    assert body["format"] == fix.SCHEMA and body["options"] == dict(temperature=0, num_ctx=4096, num_predict=512)
    assert body["messages"] == [dict(role="system", content=fix.SYSTEM)] + ASK and "think" not in body


def test_ollama_blind_run_gets_the_blind_instructions(ollama, monkeypatch):
    s = ollama([done(content=json.dumps(ANSWER))])
    monkeypatch.setattr(fix, "BLIND", True)
    fix.ask(f"m@{s.host}", ASK)
    assert s.requests[0][1]["messages"][0]["content"] == fix.SYSTEM_BLIND != fix.SYSTEM


def test_tier_without_a_host_uses_the_default_server(ollama, monkeypatch):
    s = ollama([done(content=json.dumps(ANSWER))])
    monkeypatch.setattr(fix, "OLLAMA", "http://" + s.host)
    assert fix.ask("m", ASK)[0].confidence == "low" and s.requests[0][1]["model"] == "m"


@pytest.mark.parametrize("script,expect", [
    ([chunk("{"), dict(error="model 'm' not found")], "Ollama error: model 'm' not found"),
    ([("status", 500, "out of memory")], "Ollama error 500: out of memory"),
    ([chunk('{"root_cause": "half')], "closed the stream before finishing"),
    ([done(content="not json")], "did not match the proposal schema"),
    ([done(content=json.dumps(dict(ANSWER, confidence="certain")))], "did not match the proposal schema"),
])
def test_ollama_failures_are_named(ollama, script, expect):
    s = ollama(script)
    assert expect in str(failure(f"m@{s.host}"))


def test_ollama_server_that_goes_quiet_is_abandoned(ollama):
    s = ollama([chunk(thinking="thinking about the fifo"), 5, done()])
    t0 = time.time()
    e = failure(f"m@{s.host}")
    assert "sent nothing for 1 s" in str(e) and "thinking about the fifo" in e.partial and time.time() - t0 < 4


def test_ollama_reply_that_never_ends_hits_the_total_time_limit(ollama, monkeypatch):
    monkeypatch.setattr(fix, "LOCAL_TIMEOUT", 0.5)
    s = ollama([x for i in range(60) for x in (chunk(f"tok{i} "), 0.1)])
    t0 = time.time()
    e = failure(f"m@{s.host}")
    assert "no complete reply within 0.5 s" in str(e) and "tok0 tok1" in e.partial and time.time() - t0 < 4


def test_ollama_server_that_is_not_there(ollama):
    with socket.socket() as sock:           # a port nothing listens on
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    assert f"could not reach Ollama at http://127.0.0.1:{port}" in str(failure(f"m@127.0.0.1:{port}"))


def test_ollama_length_limit_without_reasoning_is_final(ollama, monkeypatch):
    """Nothing to answer from, so no finish turn even when one is allowed."""
    monkeypatch.setattr(fix, "LOCAL_FINISH", 256)
    s = ollama([chunk('{"root_cause": "it goes on and on'), done("length", 900, 512)])
    e = failure(f"m@{s.host}")
    assert "length limit (512-token output cap or 4096-token context)" in str(e) and (e.tin, e.tout) == (900, 512)
    assert "it goes on and on" in e.partial and len(s.requests) == 1


def test_ollama_finish_turn_that_also_runs_out(ollama, monkeypatch):
    monkeypatch.setattr(fix, "LOCAL_FINISH", 256)
    s = ollama([chunk(thinking="first the timer"), done("length", 900, 512)], [chunk('{"root_'), done("length", 1000, 256)])
    e = failure(f"m@{s.host}")
    assert "finish turn" in str(e) and "length limit" in str(e) and (e.tin, e.tout) == (1900, 768)
    assert "first the timer" in e.partial and "<finish_turn>" in e.partial and '{"root_' in e.partial
    assert s.requests[1][1]["think"] is False and s.requests[1][1]["options"]["num_predict"] == 256


# ---- Claude

def fake_claude(monkeypatch, reply=None, error=None):
    """Replace the SDK client; returns the list of keyword arguments it was called with."""
    calls = []

    def create(**kw):
        calls.append(kw)
        if error:
            raise error
        return reply
    monkeypatch.setattr(anthropic, "Anthropic", lambda: NS(beta=NS(messages=NS(create=create))))
    return calls


def claude_reply(stop="end_turn", text=json.dumps(ANSWER), blocks=None):
    blocks = blocks if blocks is not None else [NS(type="thinking", thinking="..."), NS(type="text", text=text)]
    return NS(stop_reason=stop, content=blocks, usage=NS(input_tokens=1200, output_tokens=300))


def test_claude_request_and_reply(monkeypatch):
    reply = claude_reply()
    calls = fake_claude(monkeypatch, reply)
    monkeypatch.setattr(fix, "BLIND", False)
    prop, content, tin, tout = fix.ask("claude", ASK)
    assert prop.root_cause == "r" and (tin, tout) == (1200, 300)
    assert content is reply.content            # the whole reply, thinking included, goes back into the conversation
    (kw,) = calls
    assert kw["model"] == fix.MODEL and kw["messages"] == ASK and kw["system"] == fix.SYSTEM
    assert kw["output_config"]["format"] == dict(type="json_schema", schema=fix.SCHEMA)
    monkeypatch.setattr(fix, "BLIND", True)
    fix.ask("claude", ASK)
    assert calls[1]["system"] == fix.SYSTEM_BLIND


REQ = httpx.Request("POST", "https://api.invalid/v1/messages")


@pytest.mark.parametrize("reply,error,expect", [
    (claude_reply("refusal"), None, "declined"),
    (claude_reply("max_tokens"), None, "stop_reason=max_tokens"),
    (claude_reply(blocks=[NS(type="thinking", thinking="...")]), None, "no text block"),
    (claude_reply(text='{"root_cause": 3}'), None, "did not match the proposal schema"),
    (None, anthropic.RateLimitError("slow down", response=httpx.Response(429, request=REQ), body=None), "rate limited"),
    (None, anthropic.APIStatusError("overloaded", response=httpx.Response(529, request=REQ), body=None), "API error 529: overloaded"),
    (None, anthropic.APIConnectionError(request=REQ), "could not reach the API"),
])
def test_claude_failures_are_named(monkeypatch, reply, error, expect):
    fake_claude(monkeypatch, reply, error)
    with pytest.raises(fix.ModelError) as e:
        fix.ask("claude", ASK)
    assert expect in str(e.value)


def test_outage_wording_matches_what_the_benchmark_treats_as_an_outage():
    """bench.py decides whether to save a failed run by looking for these phrases in the error."""
    src = (conftest.ROOT / "bench" / "bench.py").read_text()
    for phrase in ("sent nothing", "could not reach", "API error", "rate limited", "closed the stream", "Ollama error"):
        assert f'"{phrase}"' in src, phrase
