from __future__ import annotations
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.config import (
    SEAT_QUEUE_DIR,
    SEAT_REJECT_DIR,
    DEFAULT_SEAT_MODE,
    SEAT_MODE_WAIT,
    SEAT_MODE_FAIL,
    START_DELAY_MS,
)
from app.db import db, rows, one, log


# ---------------------------------------------------------------- 基础只读

def list_heads():
    with db() as con:
        return rows(con, "SELECT * FROM heads ORDER BY id")


def list_jobs():
    with db() as con:
        return rows(
            con,
            """SELECT j.*, c.receipt AS seat_receipt, c.mode AS seat_mode,
                      c.status AS seat_status, c.blocking_job_id AS seat_blocking
               FROM jobs j LEFT JOIN seat_contests c ON c.job_id = j.id
               ORDER BY j.queue_pos, j.id""",
        )


def list_locks():
    with db() as con:
        return _locks(con)


def _locks(con):
    return rows(
        con,
        """SELECT l.head_id, l.job_id, l.held, l.since, h.name AS head_name, h.state AS head_state
           FROM locks l JOIN heads h ON h.id = l.head_id ORDER BY l.head_id""",
    )


def get_paper():
    with db() as con:
        return one(con, "SELECT * FROM paper_path WHERE id = 1")


def get_policy():
    with db() as con:
        return one(con, "SELECT * FROM policy WHERE id = 1")


def save_policy(body: dict):
    with db(write=True) as con:
        con.execute(
            """UPDATE policy SET exclusive_mode=?, jam_fate=?, cancel_releases=?, requeue_front=?
               WHERE id=1""",
            (
                body.get("exclusive_mode", "独占开打"),
                body.get("jam_fate", "卡纸挂起"),
                1 if body.get("cancel_releases", True) else 0,
                1 if body.get("requeue_front", False) else 0,
            ),
        )
        log(con, "策略", "假脱机策略已保存")
        return one(con, "SELECT * FROM policy WHERE id = 1")


def list_events(limit: int = 80):
    with db() as con:
        return rows(con, "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))


def list_seat_contests():
    with db() as con:
        contests = rows(con, "SELECT * FROM seat_contests ORDER BY id")
        return {
            "争机": contests,
            "queue回执": _dir_count(SEAT_QUEUE_DIR),
            "reject回执": _dir_count(SEAT_REJECT_DIR),
            "等候档": "等候中与已接档留 queue 回执；取消/重排撤除",
            "失败档": "开打失败留 reject 回执；重排另发新回执",
        }


# ---------------------------------------------------------------- 争机证据落盘

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _safe(text: str) -> str:
    return "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(text))


def _queue_path(receipt: str) -> Path:
    return SEAT_QUEUE_DIR / f"{_safe(receipt)}.json"


def _reject_path(receipt: str) -> Path:
    return SEAT_REJECT_DIR / f"{_safe(receipt)}.json"


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _unlink_quiet(path: Path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _contest_payload(contest: dict, job_status: str) -> dict:
    return {
        "回执": contest["receipt"],
        "档": contest["mode"],
        "状态": contest["status"],
        "机头": contest["head_id"],
        "作业": contest["job_id"],
        "占闩作业": contest["blocking_job_id"],
        "作业态": job_status,
        "落盘时刻": _now(),
    }


def _seal_wait(con, contest: dict) -> None:
    """等候档落 queue 证据；状态为 等候中。收口前绝不置开打中。"""
    job = one(con, "SELECT * FROM jobs WHERE id=?", (contest["job_id"],))
    payload = _contest_payload(contest, job["status"] if job else "?")
    _write_atomic(_queue_path(contest["receipt"]), payload)
    _unlink_quiet(_reject_path(contest["receipt"]))


def _seal_reject(con, contest: dict, reason: str) -> None:
    """失败档落 reject 证据；状态为 失败。收口后也不得无故开打。"""
    job = one(con, "SELECT * FROM jobs WHERE id=?", (contest["job_id"],))
    payload = _contest_payload(contest, job["status"] if job else "?")
    payload["失败因由"] = reason
    _write_atomic(_reject_path(contest["receipt"]), payload)
    _unlink_quiet(_queue_path(contest["receipt"]))


def _reconcile_seat_evidence(con) -> None:
    """启动时对齐 DB 与落盘证据，抹掉“飞行中杀进程”留下的半截回执。

    以 seat_contests 为唯一真源：多余的文件删、缺失的文件补、状态字段刷新。
    这样 API 在事务提交前被杀（SQLite 回滚）后，重启不会凭空多出可核回执。
    """
    live = rows(con, "SELECT * FROM seat_contests")
    keep_queue, keep_reject = set(), set()
    for c in live:
        job = one(con, "SELECT * FROM jobs WHERE id=?", (c["job_id"],))
        status = job["status"] if job else "?"
        if c["mode"] == SEAT_MODE_WAIT and c["status"] in ("等候中", "已接档"):
            keep_queue.add(_queue_path(c["receipt"]).name)
            path = _queue_path(c["receipt"])
            if not path.exists():
                _write_atomic(path, _contest_payload(c, status))
        elif c["mode"] == SEAT_MODE_FAIL and c["status"] == "失败":
            keep_reject.add(_reject_path(c["receipt"]).name)
            path = _reject_path(c["receipt"])
            if not path.exists():
                _write_atomic(path, _contest_payload(c, status))
    for d, keep in ((SEAT_QUEUE_DIR, keep_queue), (SEAT_REJECT_DIR, keep_reject)):
        try:
            for p in d.iterdir():
                if p.is_file() and p.name not in keep:
                    _unlink_quiet(p)
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------- 争机裁决

def _contention(con, job: dict) -> int | None:
    """目标机头若被其它有效作业独占，返回占闩作业号；空闲/闩过期返回 None。

    有效独占 = 闩 held 且持有作业处于 开打中/挂起（挂起仍占闩）。终态持有者视为过期闩。
    """
    lock = one(con, "SELECT * FROM locks WHERE head_id=?", (job["head_id"],))
    if not lock or not lock["held"]:
        return None
    holder = lock["job_id"]
    if holder is None or holder == job["id"]:
        return None
    holder_job = one(con, "SELECT * FROM jobs WHERE id=?", (holder,))
    if not holder_job or holder_job["status"] in ("已完成", "已取消", "已作废"):
        return None
    return holder


def _resolve_mode(mode: str | None) -> str:
    if mode is None or mode == "":
        return DEFAULT_SEAT_MODE
    if mode not in (SEAT_MODE_WAIT, SEAT_MODE_FAIL):
        raise ValueError("争机档只能是等候或失败")
    return mode


def _normalize_receipt(receipt: str | None) -> str | None:
    if receipt in (None, ""):
        return None
    if len(receipt) > 64 or any(not (c.isalnum() or c in "-_") for c in receipt):
        raise ValueError("回执只允许 64 字以内的字母数字横线")
    return receipt


def _drop_contest(con, contest: dict) -> None:
    _unlink_quiet(_queue_path(contest["receipt"]))
    _unlink_quiet(_reject_path(contest["receipt"]))


def _existing_verdict(con, job: dict, mode: str | None, receipt: str | None):
    """连点 / 改档入口。返回既有裁决 dict，或 None 表示需要新裁决。

    - 同回执：原样回既有裁决（幂等，不二次落闩、不二次入等候）。
    - 已接档：作业已在开打中，回既有裁决（改档此时无意义）。
    - 无回执或未指定档：视为连点，回旧裁决；但若占闩作业已走，等候档可转正开打。
    - 指定档且与旧档不同：对调——撤旧档证据、作业态退回排队、重判。
    - 指定档与旧档相同、回执不同：视作连点重试，回旧裁决。
    """
    old = one(con, "SELECT * FROM seat_contests WHERE job_id=?", (job["id"],))
    if not old:
        return None
    if receipt and old["receipt"] == receipt:
        return old
    if old["status"] == "已接档":
        return old
    if mode is None:
        # 连点未改档：旧等候档若占闩方已走，允许按正常开打转正；否则回旧裁决。
        if old["mode"] == SEAT_MODE_WAIT and old["status"] == "等候中":
            if _contention(con, job) is None and job["status"] != "开打中":
                _drop_contest(con, old)
                con.execute("DELETE FROM seat_contests WHERE id=?", (old["id"],))
                return None
        return old
    if old["mode"] == mode and old["status"] in ("等候中", "失败"):
        return old
    # 改档或换新回执：撤旧档证据，把裁决改过的作业态退回排队，重判（对调）。
    _drop_contest(con, old)
    con.execute("DELETE FROM seat_contests WHERE id=?", (old["id"],))
    if job["status"] in ("等候中", "开打失败"):
        con.execute(
            "UPDATE jobs SET status=?, note=? WHERE id=?",
            ("排队", f"争机改档 · 原档{old['mode']}撤下，待重判", job["id"]),
        )
    log(con, "争机改档", f"作业#{job['id']} 原档 {old['mode']} 改判为 {mode}")
    return None


def _open_contest(con, job: dict, mode: str, blocking_job_id: int, receipt: str) -> dict:
    con.execute(
        """INSERT INTO seat_contests(receipt, head_id, job_id, blocking_job_id, mode, status)
           VALUES (?,?,?,?,?,?)""",
        (receipt, job["head_id"], job["id"], blocking_job_id, mode, "裁决中"),
    )
    contest = one(con, "SELECT * FROM seat_contests WHERE receipt=?", (receipt,))
    if mode == SEAT_MODE_WAIT:
        # 进可核等候：作业态改为等候中，机头态与闩一概不动（不占机头）。
        con.execute(
            "UPDATE jobs SET status=?, note=? WHERE id=?",
            ("等候中", f"争机等候 · 待作业#{blocking_job_id} 收口", job["id"]),
        )
        con.execute(
            "UPDATE seat_contests SET status=?, updated_at=? WHERE id=?",
            ("等候中", _now(), contest["id"]),
        )
        contest = one(con, "SELECT * FROM seat_contests WHERE receipt=?", (receipt,))
        _seal_wait(con, contest)
        log(
            con,
            "争机等候",
            f"作业#{job['id']} 争 {job['head_id']} 被作业#{blocking_job_id} 占住 · 进可核等候 · 回执 {receipt}",
        )
        return one(con, "SELECT * FROM seat_contests WHERE receipt=?", (receipt,))
    # 失败档：当场失败，作业落 开打失败，机头/闩/纸道一概不动。
    reason = f"机头 {job['head_id']} 已被作业#{blocking_job_id} 独占"
    con.execute(
        "UPDATE jobs SET status=?, note=? WHERE id=?",
        ("开打失败", f"争机当场失败 · {reason}", job["id"]),
    )
    con.execute(
        "UPDATE seat_contests SET status=?, updated_at=? WHERE id=?",
        ("失败", _now(), contest["id"]),
    )
    contest = one(con, "SELECT * FROM seat_contests WHERE receipt=?", (receipt,))
    _seal_reject(con, contest, reason)
    log(
        con,
        "争机失败",
        f"作业#{job['id']} 争 {job['head_id']} 当场失败（被作业#{blocking_job_id} 占住）· 回执 {receipt}",
    )
    return one(con, "SELECT * FROM seat_contests WHERE receipt=?", (receipt,))


def _contest_view(con, contest: dict | None, job: dict | None = None) -> dict:
    """统一回体：恒带 争机 段，前端与验袋脚本不用猜是哪种结果。"""
    if job is None and contest is not None:
        job = one(con, "SELECT * FROM jobs WHERE id=?", (contest["job_id"],))
    view = {"作业": job, "作业号": job["id"] if job else None, "状态": job["status"] if job else None}
    if contest is None:
        view["争机"] = {"判": "开打", "回执": None, "档": None, "状态": "开打中", "占闩作业": None}
        return view
    # 已接档即已在开打中（或已走完），回体不得再显示成“等候”，否则连点会误读。
    if contest["status"] == "已接档":
        verdict = "开打"
    elif contest["mode"] == SEAT_MODE_WAIT:
        verdict = "等候"
    else:
        verdict = "失败"
    view["争机"] = {
        "判": verdict,
        "回执": contest["receipt"],
        "档": contest["mode"],
        "状态": contest["status"],
        "机头": contest["head_id"],
        "占闩作业": contest["blocking_job_id"],
    }
    return view


# ---------------------------------------------------------------- 开打 / 收口

def enqueue(title: str, head_id: str, pages: int):
    with db(write=True) as con:
        head = one(con, "SELECT * FROM heads WHERE id=?", (head_id,))
        if not head:
            raise ValueError("机头不存在")
        mx = one(con, "SELECT COALESCE(MAX(queue_pos),0) AS m FROM jobs WHERE status IN ('排队','挂起')")
        pos = int(mx["m"]) + 1
        cur = con.execute(
            "INSERT INTO jobs(title, head_id, pages, status, queue_pos) VALUES (?,?,?,?,?)",
            (title, head_id, max(1, pages), "排队", pos),
        )
        jid = cur.lastrowid
        log(con, "入队", f"作业#{jid}《{title}》进假脱机，位次 {pos}")
        return one(con, "SELECT * FROM jobs WHERE id=?", (jid,))


def _promote_waiters(con, head_id: str) -> dict | None:
    """收口后按回执先后接上等候档：接上即开打，绝不在收口前动。"""
    waiting = rows(
        con,
        """SELECT c.* FROM seat_contests c JOIN jobs j ON j.id = c.job_id
           WHERE c.head_id=? AND c.mode=? AND c.status='等候中' AND j.status='等候中'
           ORDER BY c.id""",
        (head_id, SEAT_MODE_WAIT),
    )
    if not waiting:
        return None
    contest = waiting[0]
    job = one(con, "SELECT * FROM jobs WHERE id=?", (contest["job_id"],))
    # 仍走与正常开打同一套落闩动作，保证独占/机头态/纸道一处不落。
    con.execute(
        "UPDATE locks SET job_id=?, held=1, since=datetime('now') WHERE head_id=?",
        (job["id"], head_id),
    )
    con.execute("UPDATE heads SET state=? WHERE id=?", ("开打中", head_id))
    con.execute(
        "UPDATE jobs SET status=?, queue_pos=0, note=? WHERE id=?",
        ("开打中", f"等候接上 · 继作业#{contest['blocking_job_id']} 收口", job["id"]),
    )
    con.execute("UPDATE paper_path SET sheet_in_path=1, note=? WHERE id=1", ("等候接上，纸道有张在途",))
    con.execute(
        "UPDATE seat_contests SET status=?, updated_at=? WHERE id=?",
        ("已接档", _now(), contest["id"]),
    )
    contest = one(con, "SELECT * FROM seat_contests WHERE id=?", (contest["id"],))
    _seal_wait(con, contest)  # 回执留 queue，状态刷为已接档
    _sync_sheet(con)
    log(con, "等候接上", f"作业#{job['id']} 接上机头 {head_id} · 回执 {contest['receipt']}")
    return job


def start_print(job_id: int, seat_mode: str | None = None, receipt: str | None = None):
    with db(write=True, hold_before_commit_ms=START_DELAY_MS) as con:
        job = one(con, "SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise ValueError("作业不存在")

        mode = _resolve_mode(seat_mode)
        receipt = _normalize_receipt(receipt)

        old = one(con, "SELECT * FROM seat_contests WHERE job_id=?", (job_id,))

        # 1) 同回执连点 / 本作业已接档：原样回既有裁决，不二次落闩、不二次入等候。
        if old and (old["status"] == "已接档" or (receipt and old["receipt"] == receipt)):
            return _contest_view(con, old)

        # 2) 已在开打中的作业，任何其它开打请求都拒，避免双占。
        if job["status"] == "开打中":
            raise ValueError("作业已在开打中，不能重复开打")

        # 3) 终态不受理。
        if job["status"] in ("已完成", "已取消", "已作废"):
            raise ValueError(f"作业状态为{job['status']}，不能开打")

        # 4) 既有裁决：改档对调 / 同档连点回放 / 失败档无新回执不得无故开打。
        prev = _existing_verdict(con, job, mode if seat_mode is not None else None, receipt)
        if prev:
            return _contest_view(con, prev)

        # 5) 改档可能把作业退回排队；重读后再判。
        job = one(con, "SELECT * FROM jobs WHERE id=?", (job_id,))
        if job["status"] == "开打失败":
            raise ValueError("开打失败档须先重排队，收口后也不得无故开打")

        paper = one(con, "SELECT * FROM paper_path WHERE id=1")
        if paper and paper["jammed"]:
            raise ValueError("纸道卡纸，禁止开打")

        holder = _contention(con, job)
        if holder is not None:
            holder_job = one(con, "SELECT * FROM jobs WHERE id=?", (holder,))
            if holder_job and holder_job["status"] in ("开打中", "挂起"):
                rcpt = receipt or uuid.uuid4().hex
                contest = _open_contest(con, job, mode, holder, rcpt)
                return _contest_view(con, contest)
            # 占闩作业已不在有效态：闩过期，按合缝问题释放后继续正常开打。
            con.execute(
                "UPDATE locks SET job_id=NULL, held=0, since=NULL WHERE head_id=?",
                (job["head_id"],),
            )
            con.execute("UPDATE heads SET state=? WHERE id=?", ("空闲", job["head_id"]))
            log(con, "闩过期", f"机头 {job['head_id']} 旧闩作业#{holder} 已非有效态，释放后继续")

        # 正常开打。
        con.execute(
            "UPDATE locks SET job_id=?, held=1, since=datetime('now') WHERE head_id=?",
            (job_id, job["head_id"]),
        )
        con.execute("UPDATE heads SET state=? WHERE id=?", ("开打中", job["head_id"]))
        con.execute(
            "UPDATE jobs SET status=?, queue_pos=0, note=? WHERE id=?",
            ("开打中", "机头独占已落闩", job_id),
        )
        con.execute("UPDATE paper_path SET sheet_in_path=1, note=? WHERE id=1", ("纸道有张在途",))
        # 自己原等候档若存在，开打即接上。
        old = one(con, "SELECT * FROM seat_contests WHERE job_id=?", (job_id,))
        if old and old["mode"] == SEAT_MODE_WAIT:
            con.execute(
                "UPDATE seat_contests SET status=?, updated_at=? WHERE id=?",
                ("已接档", _now(), old["id"]),
            )
            old = one(con, "SELECT * FROM seat_contests WHERE id=?", (old["id"],))
            _seal_wait(con, old)
        _sync_sheet(con)
        log(con, "开打", f"作业#{job_id} 独占机头 {job['head_id']}")
        return _contest_view(con, None, job=one(con, "SELECT * FROM jobs WHERE id=?", (job_id,)))


def finish_print(job_id: int):
    with db(write=True, hold_before_commit_ms=START_DELAY_MS) as con:
        job = one(con, "SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise ValueError("作业不存在")
        if job["status"] != "开打中":
            raise ValueError("仅开打中作业可收口")
        paper = one(con, "SELECT * FROM paper_path WHERE id=1")
        if paper and paper["jammed"]:
            raise ValueError("卡纸未清，不能收口成功")
        con.execute("UPDATE jobs SET status=?, note=? WHERE id=?", ("已完成", "假脱机收口", job_id))
        con.execute(
            "UPDATE heads SET state=?, pages_done=pages_done+? WHERE id=?",
            ("空闲", job["pages"], job["head_id"]),
        )
        con.execute("UPDATE locks SET job_id=NULL, held=0, since=NULL WHERE head_id=?", (job["head_id"],))
        con.execute("UPDATE paper_path SET sheet_in_path=0, note=? WHERE id=1", ("纸道清空",))
        # 收口后才允许等候档接上；接上与失败档完全分流。
        promoted = _promote_waiters(con, job["head_id"])
        # 其它机头若仍在开打，收口这笔不得把全局在途张抹掉。
        _sync_sheet(con)
        log(con, "收口", f"作业#{job_id} 完成，释放独占")
        remaining = rows(
            con,
            """SELECT c.* FROM seat_contests c JOIN jobs j ON j.id=c.job_id
               WHERE c.head_id=? AND c.mode=? AND c.status='等候中' AND j.status='等候中'""",
            (job["head_id"], SEAT_MODE_WAIT),
        )
        return {
            "作业": one(con, "SELECT * FROM jobs WHERE id=?", (job_id,)),
            "接上作业": promoted,
            "等候未接": len(remaining),
            "说明": "等候档按回执先后收口后接上；失败档不接，须重排队再判。",
        }


# ---------------------------------------------------------------- 卡纸 / 取消 / 重排

def set_jam(jammed: bool, note: str = ""):
    with db(write=True) as con:
        policy = one(con, "SELECT * FROM policy WHERE id=1")
        con.execute(
            "UPDATE paper_path SET jammed=?, note=? WHERE id=1",
            (1 if jammed else 0, note or ("卡纸检出" if jammed else "卡纸已清")),
        )
        if jammed:
            active = rows(con, "SELECT * FROM jobs WHERE status='开打中'")
            fate = (policy or {}).get("jam_fate") or "卡纸挂起"
            released_heads = []
            for j in active:
                if fate == "卡纸作废":
                    con.execute("UPDATE jobs SET status=?, note=? WHERE id=?", ("已作废", "卡纸作废", j["id"]))
                    con.execute("UPDATE locks SET job_id=NULL, held=0, since=NULL WHERE head_id=?", (j["head_id"],))
                    con.execute("UPDATE heads SET state=? WHERE id=?", ("空闲", j["head_id"]))
                    released_heads.append(j["head_id"])
                    own = one(con, "SELECT * FROM seat_contests WHERE job_id=?", (j["id"],))
                    if own:
                        _drop_contest(con, own)
                else:
                    con.execute("UPDATE jobs SET status=?, note=? WHERE id=?", ("挂起", "卡纸挂起待清", j["id"]))
                    con.execute("UPDATE heads SET state=? WHERE id=?", ("卡纸", j["head_id"]))
            # 作废释放的机头：仅当纸道不再卡纸时按回执先后接上；卡纸中不得接上开打。
            if fate == "卡纸作废" and not jammed:
                for hid in released_heads:
                    _promote_waiters(con, hid)
            log(con, "卡纸", f"纸道卡纸 · 命运={fate}")
        else:
            for h in rows(con, "SELECT * FROM heads WHERE state='卡纸'"):
                lock = one(con, "SELECT * FROM locks WHERE head_id=?", (h["id"],))
                if lock and lock["held"]:
                    con.execute("UPDATE heads SET state=? WHERE id=?", ("开打中", h["id"]))
                else:
                    con.execute("UPDATE heads SET state=? WHERE id=?", ("空闲", h["id"]))
            _sync_sheet(con)
            log(con, "清卡", "纸道卡纸已清除")
        _sync_sheet(con)
        return one(con, "SELECT * FROM paper_path WHERE id=1")


def cancel_job(job_id: int):
    with db(write=True) as con:
        job = one(con, "SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise ValueError("作业不存在")
        if job["status"] in ("已完成", "已取消", "已作废"):
            raise ValueError("终态作业不能取消")
        policy = one(con, "SELECT * FROM policy WHERE id=1")
        release = bool((policy or {}).get("cancel_releases", 1))
        # 只有本作业确实占着这个机头时才可能释放；取消排队/等候作业绝不碰他人的闩。
        holds_lock = bool(
            one(con, "SELECT 1 FROM locks WHERE head_id=? AND job_id=? AND held=1", (job["head_id"], job_id))
        )
        con.execute("UPDATE jobs SET status=?, note=? WHERE id=?", ("已取消", "操作员取消", job_id))
        if holds_lock and (release or job["status"] == "开打中"):
            con.execute(
                "UPDATE locks SET job_id=NULL, held=0, since=NULL WHERE head_id=? AND job_id=?",
                (job["head_id"], job_id),
            )
            con.execute("UPDATE heads SET state=? WHERE id=?", ("空闲", job["head_id"]))
            _sync_sheet(con)
            # 占闩作业被取消即席位腾出：等候档按回执先后接上（与收口同一套规则）。
            _promote_waiters(con, job["head_id"])
            _sync_sheet(con)
        # 被取消作业自身的争机档：撤证据、标作废；失败档取消后也不再“可核”。
        own = one(con, "SELECT * FROM seat_contests WHERE job_id=?", (job_id,))
        if own:
            _drop_contest(con, own)
            con.execute(
                "UPDATE seat_contests SET status=?, updated_at=? WHERE id=?",
                ("已作废", _now(), own["id"]),
            )
        log(con, "取消", f"作业#{job_id} 已取消 · 释放独占={1 if (holds_lock and release) else 0}")
        return one(con, "SELECT * FROM jobs WHERE id=?", (job_id,))


def requeue_job(job_id: int):
    with db(write=True) as con:
        job = one(con, "SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise ValueError("作业不存在")
        if job["status"] not in ("挂起", "已取消", "已作废", "开打失败"):
            raise ValueError("仅挂起/取消/作废/开打失败可重排队")
        policy = one(con, "SELECT * FROM policy WHERE id=1")
        front = bool((policy or {}).get("requeue_front", 0))
        if front:
            con.execute("UPDATE jobs SET queue_pos = queue_pos + 1 WHERE status='排队'")
            pos = 1
        else:
            mx = one(con, "SELECT COALESCE(MAX(queue_pos),0) AS m FROM jobs WHERE status='排队'")
            pos = int(mx["m"]) + 1
        con.execute(
            "UPDATE jobs SET status=?, queue_pos=?, note=? WHERE id=?",
            ("排队", pos, "重排队入列", job_id),
        )
        lock = one(con, "SELECT * FROM locks WHERE head_id=? AND job_id=?", (job["head_id"], job_id))
        if lock and lock["held"]:
            con.execute("UPDATE locks SET job_id=NULL, held=0, since=NULL WHERE head_id=?", (job["head_id"],))
            con.execute("UPDATE heads SET state=? WHERE id=?", ("空闲", job["head_id"]))
        # 旧争机档退场：失败回执随重排撤下，重来一次另发新回执。
        old = one(con, "SELECT * FROM seat_contests WHERE job_id=?", (job_id,))
        if old:
            _drop_contest(con, old)
            con.execute("DELETE FROM seat_contests WHERE id=?", (old["id"],))
            log(con, "争机回执撤", f"作业#{job_id} 重排队，旧回执 {old['receipt']} 撤下")
        log(con, "重排", f"作业#{job_id} 重回假脱机 · 位次={pos} · 插队={1 if front else 0}")
        return one(con, "SELECT * FROM jobs WHERE id=?", (job_id,))


# ---------------------------------------------------------------- 合缝

def _held_by(con, head_id: str, job_id: int) -> bool:
    return bool(one(con, "SELECT 1 FROM locks WHERE head_id=? AND job_id=? AND held=1", (head_id, job_id)))


def _sync_sheet(con) -> None:
    """纸道在途张是全局单值：只要还有任一机头开打中，就必须有在途张。

    多机头并行时，收口/取消某笔不得把别的机头的在途张抹掉。
    """
    active = one(con, "SELECT 1 FROM jobs WHERE status='开打中' LIMIT 1")
    paper = one(con, "SELECT * FROM paper_path WHERE id=1")
    in_path = 1 if active else 0
    note = "纸道有张在途" if in_path else "纸道清空"
    if paper and paper["sheet_in_path"] != in_path and not paper["jammed"]:
        con.execute("UPDATE paper_path SET sheet_in_path=?, note=? WHERE id=1", (in_path, note))


def _dir_count(path: Path) -> int:
    try:
        return sum(1 for p in path.iterdir() if p.is_file() and p.suffix == ".json")
    except FileNotFoundError:
        return 0


def verify_seam():
    with db() as con:
        jobs = rows(con, "SELECT * FROM jobs ORDER BY id")
        locks = _locks(con)
        paper = one(con, "SELECT * FROM paper_path WHERE id=1")
        contests = rows(con, "SELECT * FROM seat_contests ORDER BY id")
        issues = []

        for lk in locks:
            if lk["held"] and lk["job_id"]:
                j = one(con, "SELECT * FROM jobs WHERE id=?", (lk["job_id"],))
                if not j:
                    issues.append(f"独占闩挂着不存在的作业#{lk['job_id']}")
                elif j["status"] not in ("开打中", "挂起"):
                    issues.append(f"机头 {lk['head_id']} 仍占作业#{lk['job_id']}，但作业已是{j['status']}")
                if lk["head_state"] == "空闲":
                    issues.append(f"机头 {lk['head_id']} 闩仍占，态却是空闲")
            if not lk["held"] and lk["head_state"] == "开打中":
                issues.append(f"机头 {lk['head_id']} 无闩却显示开打中")

        for h in rows(con, "SELECT * FROM heads"):
            started = [j for j in jobs if j["head_id"] == h["id"] and j["status"] == "开打中"]
            if len(started) > 1:
                issues.append(f"机头 {h['id']} 同时多笔开打中：{','.join(str(j['id']) for j in started)}")
            if started and not _held_by(con, h["id"], started[0]["id"]):
                issues.append(f"机头 {h['id']} 有开打中作业却未由它占闩")

        printing = [j for j in jobs if j["status"] == "开打中"]
        if printing and paper and not paper["sheet_in_path"] and not paper["jammed"]:
            issues.append("有开打中作业，纸道却无在途张")

        for c in contests:
            job = one(con, "SELECT * FROM jobs WHERE id=?", (c["job_id"],))
            if not job:
                issues.append(f"争机回执 {c['receipt']} 挂不存在的作业#{c['job_id']}")
                continue
            q_ok = _queue_path(c["receipt"]).exists()
            r_ok = _reject_path(c["receipt"]).exists()
            if c["mode"] == SEAT_MODE_WAIT:
                if job["status"] == "开打失败":
                    issues.append(f"等候档作业#{c['job_id']} 却落在开打失败，档与状态相串")
                if c["status"] == "等候中":
                    if job["status"] not in ("等候中", "开打中"):
                        issues.append(f"等候档作业#{c['job_id']} 状态为{job['status']}，不在等候中/开打中")
                    if job["status"] == "开打中" and not _held_by(con, c["head_id"], job["id"]):
                        issues.append(f"等候档作业#{c['job_id']} 声称接上却未占闩")
                    if not q_ok:
                        issues.append(f"等候档作业#{c['job_id']} 缺 queue 回执落盘 {c['receipt']}")
                elif c["status"] == "已接档":
                    if job["status"] not in ("开打中", "已完成", "挂起", "已取消", "已作废"):
                        issues.append(f"已接档作业#{c['job_id']} 状态 {job['status']} 不合")
                    if not q_ok:
                        issues.append(f"已接档作业#{c['job_id']} 缺 queue 回执落盘 {c['receipt']}")
                if r_ok:
                    issues.append(f"等候档作业#{c['job_id']} 却残留 reject 回执 {c['receipt']}")
            else:
                if c["status"] == "失败":
                    if job["status"] == "开打中":
                        issues.append(f"失败档作业#{c['job_id']} 无故变成开打中")
                    if job["status"] not in ("开打失败", "已取消", "已作废", "排队", "挂起"):
                        issues.append(f"失败档作业#{c['job_id']} 状态 {job['status']} 不合")
                    if not r_ok:
                        issues.append(f"失败档作业#{c['job_id']} 缺 reject 回执落盘 {c['receipt']}")
                if q_ok:
                    issues.append(f"失败档作业#{c['job_id']} 却残留 queue 回执 {c['receipt']}")

        return {
            "一致": len(issues) == 0,
            "问题": issues,
            "作业数": len(jobs),
            "开打中": len(printing),
            "纸道卡纸": bool(paper and paper["jammed"]),
            "争机档": len(contests),
            "等候中": sum(1 for c in contests if c["status"] == "等候中"),
            "已接档": sum(1 for c in contests if c["status"] == "已接档"),
            "开打失败": sum(1 for j in jobs if j["status"] == "开打失败"),
            "queue回执": _dir_count(SEAT_QUEUE_DIR),
            "reject回执": _dir_count(SEAT_REJECT_DIR),
        }
