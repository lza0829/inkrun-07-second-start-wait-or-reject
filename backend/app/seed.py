from __future__ import annotations
from app.db import db, one, log
from app.services.spool import _reconcile_seat_evidence


def seed_if_empty() -> None:
    with db(write=True) as con:
        if one(con, "SELECT id FROM heads LIMIT 1"):
            # 已有库：对齐争机证据落盘，抹掉“飞行中杀进程”留下的半截回执。
            _reconcile_seat_evidence(con)
            return
        con.execute(
            "INSERT INTO heads(id, name, media, state, pages_done) VALUES (?,?,?,?,?)",
            ("head-a", "前台喷墨甲", "A4 普通纸", "空闲", 0),
        )
        con.execute(
            "INSERT INTO heads(id, name, media, state, pages_done) VALUES (?,?,?,?,?)",
            ("head-b", "仓储激光乙", "A4 普通纸", "空闲", 0),
        )
        con.execute(
            "INSERT INTO locks(head_id, job_id, held, since) VALUES (?,?,?,?)",
            ("head-a", None, 0, None),
        )
        con.execute(
            "INSERT INTO locks(head_id, job_id, held, since) VALUES (?,?,?,?)",
            ("head-b", None, 0, None),
        )
        con.execute(
            "INSERT INTO paper_path(id, jammed, sheet_in_path, note) VALUES (1, 0, 0, '纸道清空')",
        )
        con.execute(
            "INSERT INTO policy(id, exclusive_mode, jam_fate, cancel_releases, requeue_front) VALUES (1,?,?,?,?)",
            ("独占开打", "卡纸挂起", 1, 0),
        )
        log(con, "种子", "机头甲乙与假脱机策略已落库")
