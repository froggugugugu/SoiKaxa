"""Bluetooth（BlueZ / bluetoothctl 非対話モード）。A2DP の音声経路は PipeWire が担う。"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal

from .runner import CANCELLED_RC, TIMEOUT_RC, CommandResult, CommandRunner

log = logging.getLogger(__name__)

MAC_RE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")
_DEVICE_LINE = re.compile(r"^Device ([0-9A-Fa-f:]{17}) ?(.*)$")


# not_found = BlueZ の一覧から消えた（スキャンから時間がたった）
# connect_failed = ペアリングはできたが接続に失敗
PairOutcome = Literal["ok", "not_found", "pair_failed", "connect_failed"]


class InvalidMac(ValueError):
    pass


def validate_mac(mac: str) -> str:
    m = (mac or "").strip().upper()
    if not MAC_RE.fullmatch(m):
        raise InvalidMac("MAC は XX:XX:XX:XX:XX:XX")
    return m


@dataclass(frozen=True)
class BtDevice:
    mac: str
    name: str
    paired: bool = False
    connected: bool = False


_KEY_LINE = re.compile(r"fail|error|success|not available|timeout|attempting|request|agent", re.I)


def _log_failure(op: str, mac: str, res: CommandResult) -> None:
    """失敗の理由（`org.bluez.Error.*`）を journal に残す。画面の案内だけでは原因を追えないため。

    pair 中は `[CHG] ... UUIDs:` が大量に出て肝心の行が埋もれるので、結果に関わる行だけを拾う。
    """
    lines = [ln.strip() for ln in (res.stdout + "\n" + res.stderr).splitlines() if ln.strip()]
    key = [ln for ln in lines if _KEY_LINE.search(ln)]
    out = " | ".join(key or lines[-3:])
    log.warning("bt %s %s 失敗 (rc=%d): %s", op, mac, res.returncode, out[-600:] or "出力なし")


def _parse_devices(stdout: str) -> list[tuple[str, str]]:
    out = []
    for line in stdout.splitlines():
        m = _DEVICE_LINE.match(line.strip())
        if m:
            out.append((m.group(1).upper(), m.group(2).strip()))
    return out


def _parse_info(stdout: str) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in stdout.splitlines():
        if ":" in line:
            k, v = line.strip().split(":", 1)
            info.setdefault(k.strip(), v.strip())
    return info


@dataclass(frozen=True)
class _Phase:
    op: str  # scan / connect（オーナーの操作）/ auto（監視ループの自動再接続）
    phase: str  # scanning / listing / connecting / pairing
    since: float
    total: float  # この段階の上限（秒）。0 = すぐ終わる


class BluetoothManager:
    """接続系の操作（connect / pair / remove）は 1 本のロックで直列にする。

    監視ループの自動再接続とオーナーの「接続」が同時に `connect` を送ると、BlueZ は片方を
    `InProgress` で失敗させる。手動側はその失敗を古い鍵と見なして組み直しに進み、
    つながりかけた接続まで壊していた。

    オーナーの操作は自動再接続より優先する。電源の切れたスピーカーへの自動再接続は応答が無いまま
    最大 30 秒続くので、待たせずに打ち切る（次の周回でまた試す）。
    """

    # ペアリング直後はスピーカーが自分から接続しに来ることがあり、すぐの connect がぶつかる
    PAIR_SETTLE_SEC = 2.0
    # pair / connect は `--timeout` を付けない。付けると結果が出ても指定秒まで終わらず、途中で切れた
    # ペアリングは取り消される（実機: 20 秒の時点でまだサービス情報を受け取っている途中だった）。
    # 付けなければ結果が返った時点で終わるので、上限はこちらで長めに持つ
    PAIR_TIMEOUT_SEC = 60.0
    CONNECT_TIMEOUT_SEC = 30.0
    RETRY_WAIT_SEC = 2.0

    def __init__(
        self,
        runner: CommandRunner,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.r = runner
        self._sleep = sleep
        self._clock = clock
        self._lock = threading.RLock()
        self._manual = 0
        self._manual_guard = threading.Lock()
        self._cancel_auto = threading.Event()  # 進行中の自動再接続を止める合図
        self._op = ""
        self._progress: _Phase | None = None

    @property
    def busy(self) -> bool:
        """オーナーの操作中（接続・スキャン）。監視ループはこの間、自動再接続を休む。"""
        return self._manual > 0

    def progress(self) -> dict[str, object] | None:
        """いま実行中の操作と段階（画面の待ち表示用）。何もしていなければ None。"""
        p = self._progress
        if p is None:
            return None
        elapsed = round(max(0.0, self._clock() - p.since), 1)
        return {"op": p.op, "phase": p.phase, "elapsed": elapsed, "total": p.total}

    def _phase(self, phase: str, total: float = 0.0) -> None:
        self._progress = _Phase(self._op, phase, self._clock(), total)

    @contextmanager
    def _owner_op(self, op: str = "") -> Iterator[None]:
        """オーナーの操作を 1 つずつ通す。ロック待ちの間も busy にして、次の自動再接続を始めさせない。

        進行中の自動再接続は打ち切らせる（待つと最大 30 秒、画面が止まって見える）。
        """
        with self._manual_guard:
            self._manual += 1
            self._cancel_auto.set()
        self._lock.acquire()
        self._cancel_auto.clear()
        outer_op, outer_progress = self._op, self._progress
        self._op = op
        try:
            yield
        finally:
            self._op, self._progress = outer_op, outer_progress
            # busy を下ろしてからロックを放す（待っていた自動再接続が busy を見て 1 周休まないように）
            with self._manual_guard:
                self._manual -= 1
            self._lock.release()

    def _ctl(self, *args: str, timeout: float = 15.0) -> str:
        return self.r.run(["bluetoothctl", *args], timeout=timeout).stdout

    def scan(self, seconds: int = 12) -> list[BtDevice]:
        """周りの機器を探す。探している間は接続を送らせない。

        カーネルは `connect` を送る前に探索（inquiry）を打ち切る。監視ループが電源の切れた記憶
        スピーカーへ 15 秒ごとに再接続を試みるので、重なるとスキャンが途中で止まり、新しい機器が
        一覧に出ない。

        既定の 12 秒は、Classic の探索 1 回分（10.24 秒）を最後まで待つための長さ。8 秒では
        終わりの 2 秒に応答した機器を取りこぼす。
        """
        with self._owner_op("scan"):
            self._phase("scanning", float(seconds))
            self._ctl("--timeout", str(int(seconds)), "scan", "on", timeout=seconds + 5)
            self._phase("listing")
            paired = {mac for mac, _ in _parse_devices(self._ctl("devices", "Paired"))}
            devices = []
            for mac, name in _parse_devices(self._ctl("devices")):
                if not name or name.replace("-", ":").upper() == mac:
                    continue  # 名前の無い機器（MAC がそのまま名前）は選べないので出さない
                devices.append(BtDevice(mac, name, paired=mac in paired))
            return devices

    def paired(self) -> list[BtDevice]:
        return [
            BtDevice(mac, name, paired=True, connected=self.is_connected(mac))
            for mac, name in _parse_devices(self._ctl("devices", "Paired"))
        ]

    def info(self, mac: str) -> dict[str, str]:
        return _parse_info(self._ctl("info", validate_mac(mac)))

    def is_connected(self, mac: str) -> bool:
        return self.info(mac).get("Connected") == "yes"

    def pair_and_connect(self, mac: str) -> PairOutcome:
        """オーナーが選んだ機器に接続する。ペアリング済みでもつながらなければ組み直す。

        スピーカー側がペアリングを忘れる（リセット・別機器とのペアリング）と、本体側の古い鍵では
        接続できない。ペアリングモードの機器を前にした明示操作なので、ここでだけ組み直す
        （自動再接続の `connect` では行わない。電源が切れているだけの場合があるため）。
        画面で原因を案内できるよう、どの段階で失敗したかを返す。
        """
        mac = validate_mac(mac)
        with self._owner_op("connect"):
            return self._pair_and_connect(mac)

    def _pair_and_connect(self, mac: str) -> PairOutcome:
        if self.info(mac).get("Paired") == "yes":
            # 一度の失敗で消さない（電源を入れた直後・スピーカー側からの接続と重なっただけのことがある）
            if self._connect_retry(mac, attempts=2):
                return "ok"
            log.warning("bt: %s は記憶済みの鍵でつながらないため、ペアリングし直します", mac)
            self.remove(mac)
        paired = self._pair(mac)
        if paired != "ok":
            return paired  # 失敗したまま trust しない（Paired: no なのに Trusted: yes が残る）
        self._ctl("trust", mac)
        self._sleep(self.PAIR_SETTLE_SEC)
        return "ok" if self._connect_retry(mac, attempts=3) else "connect_failed"

    def _pair(self, mac: str) -> PairOutcome:
        # `--timeout` 付きの bluetoothctl は失敗しても終了コード 0 で終わることがある。出力と状態で判断する
        self._phase("pairing", self.PAIR_TIMEOUT_SEC)
        res = self.r.run(["bluetoothctl", "pair", mac], timeout=self.PAIR_TIMEOUT_SEC)
        out = res.stdout + res.stderr
        if "Pairing successful" in out or "AlreadyExists" in out:
            return "ok"
        if "not available" in out:
            _log_failure("pair", mac, res)
            return "not_found"
        if self.info(mac).get("Paired") == "yes":
            return "ok"
        _log_failure("pair", mac, res)
        return "pair_failed"

    def _connect_retry(self, mac: str, attempts: int) -> bool:
        for i in range(attempts):
            if i:
                self._sleep(self.RETRY_WAIT_SEC)
                if self.is_connected(mac):  # 待つ間にスピーカー側からつながった
                    return True
            ok, timed_out = self._connect_once(mac)
            if ok:
                return True
            if timed_out:
                return False  # 応答のないまま上限まで待った。くり返しても待ち時間が延びるだけ
        return False

    def connect(self, mac: str) -> bool:
        """1 回だけ接続を試す（監視ループの自動再接続用）。

        オーナーの操作が優先。操作中・操作待ちなら試さず、試している途中で操作が来たら打ち切る。
        """
        mac = validate_mac(mac)
        with self._lock:
            if self.busy:
                return False
            self._op = "auto"
            try:
                return self._connect_once(mac, cancel=self._cancel_auto)[0]
            finally:
                self._op, self._progress = "", None

    def _connect_once(self, mac: str, cancel: threading.Event | None = None) -> tuple[bool, bool]:
        """(成功, 応答なしで打ち切り)。"""
        self._phase("connecting", self.CONNECT_TIMEOUT_SEC)
        args = ["bluetoothctl", "connect", mac]
        if cancel is None:
            res = self.r.run(args, timeout=self.CONNECT_TIMEOUT_SEC)
        else:
            res = self.r.run(args, timeout=self.CONNECT_TIMEOUT_SEC, cancel=cancel)
        if res.returncode == CANCELLED_RC and "Connection successful" not in res.stdout:
            if self.is_connected(mac):  # 結果が出力される前につながっていた。切らない
                return True, False
            # bluetoothctl を止めても BlueZ は接続を試み続ける。disconnect が応答待ちの Connect を取り消す
            self.r.run(["bluetoothctl", "disconnect", mac])
            log.info("bt: オーナーの操作を優先し、%s への自動再接続を打ち切りました", mac)
            return False, False
        # 終了コードは当てにしない。出力か BlueZ の状態で判断する
        if "Connection successful" in res.stdout or self.is_connected(mac):
            return True, False
        _log_failure("connect", mac, res)
        return False, res.returncode == TIMEOUT_RC

    def disconnect(self, mac: str) -> bool:
        return self.r.run(["bluetoothctl", "disconnect", validate_mac(mac)]).ok

    def remove(self, mac: str) -> bool:
        """ペアリング情報ごと削除する（初期化用）。"""
        mac = validate_mac(mac)
        with self._lock:
            return self.r.run(["bluetoothctl", "remove", mac]).ok

    def name_of(self, mac: str) -> str:
        return self.info(mac).get("Name", "")
