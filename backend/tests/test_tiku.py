"""协议边界测试；真实连通和看图测试单独执行，不在回归测试里消耗额度。"""
import json
import subprocess
from pathlib import Path

import pytest

from app.config import DEFAULT_SETTINGS
from app.engines.base import EngineError
from app.engines.tiku import TikuAgentEngine


@pytest.fixture
def engine(tmp_path):
    conf = {**DEFAULT_SETTINGS["engines"]["tiku_agent"], "agent_dir": str(tmp_path),
            "command": "/usr/bin/true", "model": "provider/vision"}
    return TikuAgentEngine(conf)


def test_isolated_cli_environment(engine, monkeypatch, tmp_path):
    def run(args, **kwargs):
        assert {"--no-extensions", "--no-mcp", "--no-skills", "--no-context-files", "--no-approve"} <= set(args)
        assert kwargs["env"]["PI_CODING_AGENT_DIR"] == str(tmp_path)
        assert kwargs["cwd"] == tmp_path
        assert kwargs["stdin"] == subprocess.DEVNULL
        return subprocess.CompletedProcess(args, 0, "ok", "")
    monkeypatch.setattr(subprocess, "run", run)
    assert engine._run(["--list-models"], tmp_path) == "ok"


def test_model_catalog(engine, monkeypatch):
    monkeypatch.setattr(engine, "_run", lambda *args: "provider model context max-out thinking images\np vision 200K 32K yes yes\np text 128K 16K yes no\n")
    assert engine.models() == [{"id": "p/vision", "images": True}, {"id": "p/text", "images": False}]


def test_image_and_prompt_are_attached(engine, monkeypatch, tmp_path):
    image = tmp_path / "original.png"
    image.write_bytes(b"image-test")
    monkeypatch.setattr(engine, "models", lambda: [{"id": "provider/vision", "images": True}])
    def run(args, cwd):
        assert {"--no-tools", "--no-session"} <= set(args)
        refs = args[args.index("--") + 1:]
        assert Path(refs[0][1:]).read_text() == "test prompt"
        assert Path(refs[1][1:]).read_bytes() == b"image-test"
        return json.dumps({"type": "message_end", "message": {"role": "assistant", "stopReason": "stop",
            "content": [{"type": "thinking", "thinking": "private"}, {"type": "text", "text": '{"answer":"4"}'}]}})
    monkeypatch.setattr(engine, "_run", run)
    assert engine._call("test prompt", [image]) == '{"answer":"4"}'


@pytest.mark.parametrize("stop", ["error", "aborted", "length"])
def test_failed_answer_is_never_accepted(engine, monkeypatch, stop):
    monkeypatch.setattr(engine, "models", lambda: [{"id": "provider/vision", "images": True}])
    monkeypatch.setattr(engine, "_run", lambda *args: json.dumps({"type": "message_end", "message": {
        "role": "assistant", "stopReason": stop, "content": [{"type": "text", "text": "partial answer"}]}}))
    with pytest.raises(EngineError, match="未完成"):
        engine._call("test", [])


def test_text_only_model_rejects_images(engine, monkeypatch):
    monkeypatch.setattr(engine, "models", lambda: [{"id": "provider/vision", "images": False}])
    with pytest.raises(EngineError, match="不支持图片"):
        engine._call("test", [Path("never-read.png")])


@pytest.mark.parametrize("failure", ["exit", "timeout"])
def test_errors_do_not_expose_cli_logs(engine, monkeypatch, failure):
    def run(*args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired("pi", 1, stderr=b"secret-token")
        return subprocess.CompletedProcess([], 1, "secret-token", "secret-token")
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(EngineError) as exc:
        engine._run([], Path("/tmp"))
    assert "secret-token" not in str(exc.value)
