"""验袋：乙机头开打笔不得被甲机头的争机误伤。

剧情：乙机头 second-b 先开打中；甲机头 first-a 开打中；甲机头 another-a 争机（等候/失败两路）。
断言：乙机头的作业、闩、机头态、纸道在甲机头争机与收口全程不被改动；乙收口照常。
"""
from __future__ import annotations
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from _harness import Env, check, assert_clean_seam  # noqa: E402


def snapshot(api, head_id):
    lk = api.lock(head_id)
    return {
        "state": api.head_state(head_id),
        "held": lk["held"],
        "job_id": lk["job_id"],
    }


def main() -> int:
    with Env() as env:
        api = env.api
        b = api.post("/作业", {"title": "second-bing", "head_id": "head-b", "pages": 2})
        a1 = api.post("/作业", {"title": "first-live", "head_id": "head-a", "pages": 2})
        a2 = api.post("/作业", {"title": "third-live", "head_id": "head-a", "pages": 1})

        api.post(f"/作业/{b['id']}/开打", {"seat_mode": "等候", "receipt": "r-b"})
        api.post(f"/作业/{a1['id']}/开打", {"seat_mode": "等候", "receipt": "r-a1"})
        check(api.head_state("head-b") == "开打中", "乙机头未开打")

        before_b = snapshot(api, "head-b")

        # 甲机头争机（等候）：乙机头一概不得被碰。
        api.post(f"/作业/{a2['id']}/开打", {"seat_mode": "等候", "receipt": "r-a2"})
        check(snapshot(api, "head-b") == before_b, f"甲机头等候争机误伤乙机头：{snapshot(api,'head-b')} vs {before_b}")

        # 甲机头收口，等候档接上甲机头；乙机头仍不得被碰。
        fin = api.post(f"/作业/{a1['id']}/收口")
        check((fin["接上作业"] or {}).get("id") == a2["id"], "甲机头等候档未接上")
        check(snapshot(api, "head-b") == before_b, f"甲机头接档误伤乙机头：{snapshot(api,'head-b')}")

        # 换失败档再验一次，乙机头同样不得被碰。
        api.post(f"/作业/{a2['id']}/取消")
        # a2 被取消：a2 自身的等候档作废，但占闩的 a3 不动；等待中的作业取消不得连带释放。
        a3 = api.post("/作业", {"title": "third-fail", "head_id": "head-a", "pages": 1})
        api.post(f"/作业/{a3['id']}/开打", {"seat_mode": "等候", "receipt": "r-a3"})
        a4 = api.post("/作业", {"title": "fourth-live", "head_id": "head-a", "pages": 1})
        before_b2 = snapshot(api, "head-b")
        res = api.post(f"/作业/{a4['id']}/开打", {"seat_mode": "失败", "receipt": "r-a4"})
        check(res["争机"]["判"] == "失败", "甲机头失败档未判失败")
        check(snapshot(api, "head-b") == before_b2, "甲机头失败档误伤乙机头")

        # 乙机头照常收口，页数落账只加乙的。
        api.post(f"/作业/{b['id']}/收口")
        check(api.head_state("head-b") == "空闲", "乙机头收口后未空闲")
        check(api.lock("head-b")["held"] == 0, "乙机头收口后闩未释放")
        check(api.job(b["id"])["status"] == "已完成", "乙机头作业未完成")
        assert_clean_seam(api, "乙机头全程")

        # 同机头：取消一笔“排队”作业，绝不得松动甲机头正被占的闩。
        idle = api.post("/作业", {"title": "queued", "head_id": "head-a", "pages": 1})
        holder_before = snapshot(api, "head-a")
        api.post(f"/作业/{idle['id']}/取消")
        check(snapshot(api, "head-a") == holder_before, f"取消排队作业误伤了甲机头闩：{snapshot(api,'head-a')}")
        check(api.job(a3["id"])["status"] == "开打中", "取消排队作业把占闩作业带下了")
        assert_clean_seam(api, "取消排队作业")

    print("PASS other_head_safe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
