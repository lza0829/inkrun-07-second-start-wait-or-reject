"""验袋：等候档必须可核等候，收口前不得变开打中；收口后自动接上。

剧情：甲机头 first-live 开打中；second-wait 对同一甲机头再点开打，档=等候。
断言：第二笔落“等候中”，机头态仍开打中且闩仍归 first-live；收口后 second-wait 按回执接上开打。
"""
from __future__ import annotations
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from _harness import Env, check, assert_clean_seam, wait_for  # noqa: E402


def main() -> int:
    with Env() as env:
        api = env.api
        first = api.post("/作业", {"title": "first-live", "head_id": "head-a", "pages": 3})
        second = api.post("/作业", {"title": "second-wait", "head_id": "head-a", "pages": 2})

        api.post(f"/作业/{first['id']}/开打", {"seat_mode": "等候", "receipt": "r-first"})
        check(api.job(first["id"])["status"] == "开打中", "first-live 未开打")

        res = api.post(f"/作业/{second['id']}/开打", {"seat_mode": "等候", "receipt": "r-second"})
        seat = res["争机"]
        check(seat["判"] == "等候", f"second-wait 应判等候，实得 {seat['判']}")
        check(seat["回执"] == "r-second", "等候回执未沿用调用方回执")
        check(api.job(second["id"])["status"] == "等候中", "second-wait 未落等候中")
        check(env.queue_files() == ["r-second.json"], f"queue 回执落盘不对：{env.queue_files()}")
        check(env.reject_files() == [], "等候档不应留 reject 回执")

        # 收口前：机头态与闩必须仍归 first-live，第二笔不得变开打中。
        check(api.head_state("head-a") == "开打中", "收口前机头态被改动")
        check(api.lock("head-a")["job_id"] == first["id"], "收口前闩被改动")
        check(api.job(second["id"])["status"] == "等候中", "等候档在收口前偷偷开打")
        assert_clean_seam(api, "等候中")

        # 收口：等候档接上，按同一套落闩动作开打。
        fin = api.post(f"/作业/{first['id']}/收口")
        check(fin["接上作业"]["id"] == second["id"], "收口后未接上等候档")
        check(api.job(second["id"])["status"] == "开打中", "接上后不是开打中")
        check(api.lock("head-a")["job_id"] == second["id"], "接上后闩未转给第二笔")
        check(api.head_state("head-a") == "开打中", "接上后机头态不对")
        check(api.get("/纸道")["sheet_in_path"] == 1, "接上后纸道无在途张")
        check(env.queue_files() == ["r-second.json"], "接档后 queue 回执不应消失")
        # 六面同核：假脱机列带争机回执、独占有闩、机头态开打中、事记两类留痕、合缝一致。
        spool_row = api.job(second["id"])
        check(spool_row["seat_receipt"] == "r-second", "假脱机列未带争机回执")
        check(spool_row["seat_status"] == "已接档", "假脱机列争机状态不是已接档")
        kinds = {e["kind"] for e in api.get("/事记")}
        check("争机等候" in kinds, f"事记未记争机等候：{kinds}")
        check("等候接上" in kinds, f"事记未记等候接上：{kinds}")
        check("收口" in kinds, f"事记未记收口：{kinds}")
        assert_clean_seam(api, "接档后")

        # 接上后连点：同回执与新回执都不得二次落闩或把作业改回等候。
        again = api.post(f"/作业/{second['id']}/开打", {"seat_mode": "等候", "receipt": "r-second"})
        check(again["争机"]["判"] == "开打", f"接上后连点判成 {again['争机']['判']}")
        check(again["争机"]["回执"] == "r-second", "接上后连点回执变了")
        check(api.job(second["id"])["status"] == "开打中", "接上后连点把作业改态")
        check(api.lock("head-a")["job_id"] == second["id"], "接上后连点动了闩")
        assert_clean_seam(api, "接上后连点")

        blank = api.post(f"/作业/{second['id']}/开打")
        check(blank["争机"]["判"] == "开打", "接上后裸重试判错")
        check(api.job(second["id"])["status"] == "开打中", "接上后裸重试把作业改态")

        api.post(f"/作业/{second['id']}/收口")
        check(api.head_state("head-a") == "空闲", "第二笔收口后机头未空闲")
        assert_clean_seam(api, "第二笔收口后")

    print("PASS wait_until_first_done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
