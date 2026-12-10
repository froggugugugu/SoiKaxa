"""外部コマンド実行の抽象。テストでは FakeRunner を注入する。

シェルは経由しない（引数は常に配列で渡す）。
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0


TIMEOUT_RC = 124  # 上限で打ち切った
CANCELLED_RC = 130  # cancel で打ち切った
_POLL_SEC = 0.1


class CommandRunner(Protocol):
    def run(
        self,
        args: Sequence[str],
        *,
        timeout: float = 10.0,
        input: str | None = None,
        cancel: threading.Event | None = None,
    ) -> CommandResult: ...


class SubprocessRunner:
    """実機用。タイムアウト・未インストールは returncode で表す（例外にしない）。

    cancel を渡すと、セットされた時点でプロセスを止めて CANCELLED_RC を返す（それまでの出力は残す）。
    """

    def run(
        self,
        args: Sequence[str],
        *,
        timeout: float = 10.0,
        input: str | None = None,
        cancel: threading.Event | None = None,
    ) -> CommandResult:
        if cancel is not None:
            return self._run_cancellable(args, timeout, input, cancel)
        try:
            p = subprocess.run(  # noqa: S603 - 引数配列、shell=False
                list(args), input=input, capture_output=True, text=True, timeout=timeout, check=False
            )
        except FileNotFoundError:
            return CommandResult(127, "", f"command not found: {args[0]}")
        except subprocess.TimeoutExpired:
            return CommandResult(TIMEOUT_RC, "", f"timeout: {args[0]}")
        return CommandResult(p.returncode, p.stdout, p.stderr)

    @staticmethod
    def _run_cancellable(
        args: Sequence[str], timeout: float, input: str | None, cancel: threading.Event
    ) -> CommandResult:
        try:
            p = subprocess.Popen(  # noqa: S603 - 引数配列、shell=False
                list(args),
                stdin=subprocess.PIPE if input is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except FileNotFoundError:
            return CommandResult(127, "", f"command not found: {args[0]}")
        deadline = time.monotonic() + timeout
        while True:
            try:  # 先に結果を見る（終わっているプロセスを、打ち切りや上限の扱いにしない）
                out, err = p.communicate(input=input, timeout=_POLL_SEC)
                return CommandResult(p.returncode, out, err)
            except subprocess.TimeoutExpired:
                pass
            if cancel.is_set():
                rc, why = CANCELLED_RC, "cancelled"
                break
            if time.monotonic() >= deadline:
                rc, why = TIMEOUT_RC, "timeout"
                break
        p.kill()
        out, err = p.communicate()
        return CommandResult(rc, out or "", (err or "") + f"{why}: {args[0]}")
