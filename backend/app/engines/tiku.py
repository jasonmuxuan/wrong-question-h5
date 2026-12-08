"""通过 pi CLI 复用题库 Agent 的模型和登录，不复制凭证。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .base import EngineError, VLMBaseEngine
from ..config import DEFAULT_SETTINGS


class TikuAgentEngine(VLMBaseEngine):
    name = "tiku_agent"
    label = "题库 Agent（pi）"
    kind = "cli"

    def __init__(self, conf: dict):
        self.conf = {**DEFAULT_SETTINGS["engines"]["tiku_agent"], **conf}

    def model_display(self):
        return self.conf.get("model") or "题库 Agent（未选择模型）"

    def discovery(self):
        installed = bool(shutil.which(self.conf.get("command") or "pi"))
        models, note = [], ""
        if installed:
            try:
                models = self.models()
            except EngineError as e:
                note = str(e)
        else:
            note = "找不到 pi 命令"
        selected = self.conf.get("model") or "openai-codex/gpt-6.2-sol"
        available = [m["id"] for m in models if m["images"]]
        return {"installed": installed, "binary": shutil.which(self.conf.get("command") or "pi") or "",
                "available_models": models, "note": note,
                "detected_model": selected if selected in available else (available[0] if available else "")}

    def configured(self):
        if not shutil.which(self.conf["command"]):
            return False, "找不到 pi 命令"
        if not Path(self.conf["agent_dir"]).expanduser().is_dir():
            return False, "找不到题库 Agent 配置目录"
        if not self.conf.get("model"):
            return False, "请先选择题库 Agent 模型并保存"
        return True, ""

    def _run(self, args, cwd):
        env = {**os.environ, "PI_CODING_AGENT_DIR": str(Path(self.conf["agent_dir"]).expanduser())}
        try:
            cp = subprocess.run(
                [self.conf["command"], "--offline", "--no-extensions", "--no-mcp", "--no-skills",
                 "--no-context-files", "--no-prompt-templates", "--no-themes", "--no-approve", *args],
                cwd=cwd, env=env, capture_output=True, text=True,
                timeout=self.conf.get("timeout", 300), stdin=subprocess.DEVNULL,
            )
        except OSError as e:
            raise EngineError("无法启动 pi，请检查命令路径") from e
        except subprocess.TimeoutExpired as e:
            raise EngineError("题库 Agent 调用超时，请稍后重试或调整超时秒数") from e
        # CLI 日志可能含供应商敏感信息，不把原始 stderr 返回到网页。
        if cp.returncode:
            raise EngineError("题库 Agent 调用失败，请在题库 Agent 中检查模型、登录与额度")
        return cp.stdout

    def models(self):
        with tempfile.TemporaryDirectory(prefix="wqh-pi-") as td:
            out = self._run(["--list-models"], td)
        models = []
        for line in out.splitlines():
            cols = line.split()
            if len(cols) == 6 and cols[4] in ("yes", "no") and cols[5] in ("yes", "no"):
                models.append({"id": f"{cols[0]}/{cols[1]}", "images": cols[5] == "yes"})
        if not models:
            raise EngineError("题库 Agent 没有可用模型，请先在题库 Agent 配置模型并登录")
        return models

    def _call(self, prompt, images):
        ok, note = self.configured()
        if not ok:
            raise EngineError(note)
        model = next((m for m in self.models() if m["id"] == self.conf["model"]), None)
        if model is None:
            raise EngineError("所选模型已不可用，请刷新题库 Agent 模型列表后重新选择")
        if images and not model["images"]:
            raise EngineError("所选模型不支持图片，请选择支持图片的模型")
        with tempfile.TemporaryDirectory(prefix="wqh-pi-") as td:
            td = Path(td)
            # 文件传参避免较长的题目提示词超过操作系统的命令行长度上限。
            request = td / "request.txt"
            request.write_text(prompt, encoding="utf-8")
            refs = [f"@{request}"]
            for i, image in enumerate(images):
                dst = td / f"page{i}{image.suffix}"
                shutil.copyfile(image, dst)
                refs.append(f"@{dst}")
            out = self._run(["--print", "--mode", "json", "--no-session", "--no-tools",
                             "--model", model["id"], "--thinking", self.conf.get("effort", "medium"), "--", *refs], td)
        answer = None
        for line in out.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "message_end" and event.get("message", {}).get("role") == "assistant":
                msg = event["message"]
                if msg.get("stopReason") in ("error", "aborted", "length"):
                    raise EngineError("题库 Agent 未完成回答，请检查模型连接、额度或输出长度后重试")
                usage = msg.get("usage") or {}
                self.last_usage = {"model": model["id"], "input_tokens": usage.get("input"),
                                   "output_tokens": usage.get("output"), "total_tokens": usage.get("totalTokens")}
                answer = "".join(c.get("text", "") for c in msg.get("content", []) if c.get("type") == "text")
        if not answer:
            raise EngineError("题库 Agent 没有返回有效回答")
        return answer
