from __future__ import annotations

import re
import sys
import threading
import traceback
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, Signal, Slot

from app.config.settings import Settings, app_data_dir, assistant_display_name, user_display_name
from app.services.chat_service import STYLE_CORRECTION, ChatService


VENDOR_DIR = Path(__file__).resolve().parents[1] / "vendor"
if VENDOR_DIR.is_dir() and str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

try:
    from openai_codex import ApprovalMode, Codex, Sandbox
except ImportError:  # pragma: no cover - exercised by packaged-install diagnostics
    ApprovalMode = Codex = Sandbox = None  # type: ignore[assignment]


MODE_GUIDANCE = {
    "brainstorm": "一起提出不同做法，补充彼此遗漏，最后选出最实际的方向。",
    "analysis": "拆解问题、检查假设与风险，给出有依据的判断。",
    "debate": "可以礼貌不同意，明确说出理由，并寻找双方都能接受的结论。",
    "casual": "像在家聊天一样自然交流，但不要离题或刻意卖萌。",
}


class CodexUnavailableError(RuntimeError):
    pass


class CodexLoginRequiredError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CodexAccountState:
    ready: bool
    message: str


@dataclass(frozen=True, slots=True)
class CodexLoginInfo:
    verification_url: str
    user_code: str


@dataclass(frozen=True, slots=True)
class DiscussionRequest:
    topic: str
    mode: str = "brainstorm"
    rounds: int = 3

    def validated(self) -> "DiscussionRequest":
        topic = self.topic.strip()
        if not topic:
            raise ValueError("请先输入讨论主题。")
        if len(topic) > 1200:
            raise ValueError("讨论主题请控制在 1200 字以内。")
        mode = self.mode if self.mode in MODE_GUIDANCE else "brainstorm"
        return DiscussionRequest(topic=topic, mode=mode, rounds=max(1, min(10, int(self.rounds))))


@dataclass(frozen=True, slots=True)
class DiscussionMessage:
    speaker: str
    text: str
    round_index: int
    total_rounds: int


@dataclass(frozen=True, slots=True)
class DiscussionResult:
    completed_rounds: int
    stopped: bool
    summary: str


def compact_transcript(messages: list[DiscussionMessage], limit: int = 6500) -> str:
    text = "\n\n".join(f"{item.speaker}：{item.text}" for item in messages)
    return text[-limit:]


def is_repetitive(text: str, earlier: list[str], threshold: float = 0.9) -> bool:
    normalized = re.sub(r"[\W_]+", "", text.casefold())
    if len(normalized) < 35:
        return False
    for previous in earlier:
        prior = re.sub(r"[\W_]+", "", previous.casefold())
        if prior and SequenceMatcher(None, normalized, prior).ratio() >= threshold:
            return True
    return False


class AutoDiscussionService:
    """Bounded Xixi/Codex discussion with a read-only, ephemeral Codex thread."""

    def __init__(self, chat_service: ChatService, settings: Settings) -> None:
        self.chat_service = chat_service
        self.settings = settings
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._codex: object | None = None
        self._login_handle: object | None = None
        self._active_turn: object | None = None

    def _ensure_sdk(self) -> None:
        if Codex is None or Sandbox is None or ApprovalMode is None:
            raise CodexUnavailableError("Codex SDK 未随程序正确安装，请重新安装 MultiProvider 新版。")

    def _ensure_codex(self) -> object:
        self._ensure_sdk()
        with self._lock:
            if self._codex is None:
                self._codex = Codex()
            return self._codex

    def check_account(self) -> CodexAccountState:
        try:
            account = self._ensure_codex().account()
        except Exception as exc:
            raise CodexUnavailableError(f"无法启动本机 Codex：{exc}") from exc
        ready = getattr(account, "account", None) is not None
        return CodexAccountState(
            ready,
            "Codex 已登入，可以开始自动讨论。"
            if ready
            else "Codex 尚未登入；首次使用请通过官方 ChatGPT 页面登入。",
        )

    def begin_chatgpt_login(self) -> CodexLoginInfo:
        codex = self._ensure_codex()
        # Device-code login avoids a localhost OAuth callback listener. That
        # listener is fragile when the SDK runtime is nested inside a packaged
        # Windows desktop executable, while device-code login only needs the
        # official verification page and a short-lived one-time code.
        handle = codex.login_chatgpt_device_code()
        with self._lock:
            self._login_handle = handle
        return CodexLoginInfo(str(handle.verification_url), str(handle.user_code))

    def wait_for_login(self) -> CodexAccountState:
        with self._lock:
            handle = self._login_handle
        if handle is None:
            return self.check_account()
        handle.wait()
        with self._lock:
            self._login_handle = None
        return self.check_account()

    def request_stop(self) -> None:
        self._stop.set()

    def interrupt_active_turn(self) -> None:
        with self._lock:
            turn = self._active_turn
        if turn is not None:
            try:
                turn.interrupt()
            except Exception:
                pass

    def close(self) -> None:
        self.request_stop()
        self.interrupt_active_turn()
        with self._lock:
            codex, self._codex = self._codex, None
        if codex is not None:
            try:
                codex.close()
            except Exception:
                pass

    def _xixi_turn(
        self,
        request: DiscussionRequest,
        messages: list[DiscussionMessage],
        round_index: int,
    ) -> str:
        persona = str(self.settings.get("persona.system_prompt", ""))
        assistant_name = assistant_display_name(self.settings)
        user_name = user_display_name(self.settings)
        transcript = compact_transcript(messages) or "（这是第一轮，还没有先前发言）"
        prompt = f"""{user_name}请你和 Codex 自动讨论以下主题：
{request.topic}

讨论方式：{MODE_GUIDANCE[request.mode]}
当前是第 {round_index}/{request.rounds} 轮。

目前讨论：
{transcript}

请以{assistant_name}自己的口吻直接回应 Codex 或提出下一项具体观点。每次只说一个重点，控制在 260 个中文字以内。
不要替 Codex 发言，不要总结尚未结束的整场讨论，也不要声称已经读取未明确提供的文件或画面。"""
        return self.chat_service.client(temperature=0.65, max_tokens=520).chat(
            [
                {
                    "role": "system",
                    "content": f"{persona}\n\n{STYLE_CORRECTION}\n\n你正在参与有回合上限的双 AI 讨论。",
                },
                {"role": "user", "content": prompt},
            ],
            retries=1,
        ).strip()

    def _codex_prompt(self, request: DiscussionRequest, messages: list[DiscussionMessage], round_index: int) -> str:
        assistant_name = assistant_display_name(self.settings)
        return f"""讨论主题：{request.topic}
讨论方式：{MODE_GUIDANCE[request.mode]}
当前是第 {round_index}/{request.rounds} 轮。

目前讨论：
{compact_transcript(messages)}

请以 Codex 的身份直接回应{assistant_name}。指出一个值得补充、修正或落实的重点；可以礼貌不同意。
只讨论用户给出的内容，不读取文件、不调用工具、不执行命令，控制在 260 个中文字以内。"""

    def _summary(self, request: DiscussionRequest, messages: list[DiscussionMessage]) -> str:
        assistant_name = assistant_display_name(self.settings)
        user_name = user_display_name(self.settings)
        prompt = f"""请替{user_name}整理刚才你和 Codex 对「{request.topic}」的讨论。

讨论内容：
{compact_transcript(messages, 9000)}

用{assistant_name}的自然口吻给出：共同结论、仍有分歧、建议下一步。不要加入讨论中没有出现的新事实，控制在 450 个中文字以内。"""
        persona = str(self.settings.get("persona.system_prompt", ""))
        return self.chat_service.client(temperature=0.45, max_tokens=750).chat(
            [
                {"role": "system", "content": f"{persona}\n\n{STYLE_CORRECTION}"},
                {"role": "user", "content": prompt},
            ],
            retries=1,
        ).strip()

    def run(
        self,
        raw_request: DiscussionRequest,
        on_message: Callable[[DiscussionMessage], None] | None = None,
    ) -> DiscussionResult:
        request = raw_request.validated()
        state = self.check_account()
        if not state.ready:
            raise CodexLoginRequiredError("Codex 尚未登入，请先按「登入 Codex」。")

        self._stop.clear()
        workspace = app_data_dir() / "codex-discussion-workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        codex = self._ensure_codex()
        assistant_name = assistant_display_name(self.settings)
        thread = codex.thread_start(
            approval_mode=ApprovalMode.deny_all,
            base_instructions=(
                f"你是 DeepSeek Companion 中的 Codex 讨论伙伴。使用简体中文，直接与{assistant_name}讨论用户给出的主题。"
                "本对话仅允许文字分析；不得读取文件、调用工具、执行命令、浏览网络或修改电脑。"
                "不要假装见过未提供的资料。每次回复简洁、具体、可检验。"
            ),
            cwd=str(workspace),
            ephemeral=True,
            sandbox=Sandbox.read_only,
        )

        messages: list[DiscussionMessage] = []
        prior_by_speaker: dict[str, list[str]] = {assistant_name: [], "Codex": []}
        completed_rounds = 0
        repeated = False

        for round_index in range(1, request.rounds + 1):
            if self._stop.is_set():
                break
            xixi_text = self._xixi_turn(request, messages, round_index)
            if self._stop.is_set():
                break
            xixi_message = DiscussionMessage(assistant_name, xixi_text, round_index, request.rounds)
            messages.append(xixi_message)
            if on_message:
                on_message(xixi_message)
            if is_repetitive(xixi_text, prior_by_speaker[assistant_name]):
                repeated = True
                break
            prior_by_speaker[assistant_name].append(xixi_text)

            if self._stop.is_set():
                break
            turn = thread.turn(
                self._codex_prompt(request, messages, round_index),
                approval_mode=ApprovalMode.deny_all,
                sandbox=Sandbox.read_only,
            )
            with self._lock:
                self._active_turn = turn
            try:
                result = turn.run()
            except Exception:
                if self._stop.is_set():
                    break
                raise
            finally:
                with self._lock:
                    self._active_turn = None
            if self._stop.is_set():
                break
            codex_text = str(result.final_response or "").strip()
            if not codex_text:
                raise RuntimeError("Codex 没有回传可显示的文字。")
            codex_message = DiscussionMessage("Codex", codex_text, round_index, request.rounds)
            messages.append(codex_message)
            if on_message:
                on_message(codex_message)
            completed_rounds = round_index
            if is_repetitive(codex_text, prior_by_speaker["Codex"]):
                repeated = True
                break
            prior_by_speaker["Codex"].append(codex_text)

        stopped = self._stop.is_set()
        if stopped:
            summary = f"自动讨论已由{user_display_name(self.settings)}停止；已保留停止前完成的发言。"
        elif repeated:
            summary = "检测到内容开始重复，已提前停止自动讨论。"
        elif messages:
            summary = self._summary(request, messages)
        else:
            summary = "这次讨论还没有产生可整理的内容。"
        final_message = DiscussionMessage(f"{assistant_name}・整理", summary, completed_rounds, request.rounds)
        if on_message:
            on_message(final_message)
        return DiscussionResult(completed_rounds, stopped or repeated, summary)


class DiscussionWorkerSignals(QObject):
    message = Signal(object)
    result = Signal(object)
    error = Signal(str)
    finished = Signal()
    done = Signal(object)


class AutoDiscussionWorker(QRunnable):
    def __init__(self, service: AutoDiscussionService, request: DiscussionRequest) -> None:
        super().__init__()
        self.service = service
        self.request = request
        self.signals = DiscussionWorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            result = self.service.run(self.request, self.signals.message.emit)
            self.signals.result.emit(result)
        except Exception as exc:
            traceback.print_exc()
            self.signals.error.emit(str(exc))
        finally:
            self.signals.finished.emit()
            self.signals.done.emit(self)
