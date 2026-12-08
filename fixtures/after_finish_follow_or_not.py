"""验袋：两档不能同时当真——收口后“开不开”必须跟入口档一致。

同一机头先后放两笔争机作业：
  - 等候档：收口后第二笔必须开，且同一时刻不得两笔开打中。
  - 失败档：收口后第二笔必须不开，失败回执仍在。
再改写入口档位后重跑，必须对调；只失败那一路永远不许过关。
"""
from __future__ import annotations
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from _harness import Env, check, assert_clean_seam  # noqa: E402


def run_case(mode: str) -> tuple[bool, list[str]]:
    """返回：(收口后第二笔是否开打, 合缝问题列表)。"""
    with Env() as env:
        api = env.api
        first = api.post("/作业", {"title": "first-live", "head_id": "head-a", "pages": 2})
        second = api.post("/作业", {"title": f"second-{mode}", "head_id": "head-a", "pages": 1})
        api.post(f"/作业/{first['id']}/开打", {"seat_mode": "等候", "receipt": "r-first"})
        res = api.post(f"/作业/{second['id']}/开打", {"seat_mode": mode, "receipt": f"r-{mode}"})
        check(res["争机"]["判"] == ("等候" if mode == "等候" else "失败"), f"{mode} 档判错")

        fin = api.post(f"/作业/{first['id']}/收口")
        started = api.job(second["id"])["status"] == "开打中" or (fin["接上作业"] or {}).get("id") == second["id"]
        # 绝不出现同机头双占。
        live = [j for j in api.get("/作业") if j["head_id"] == "head-a" and j["status"] == "开打中"]
        check(len(live) <= 1, f"{mode} 档收口后甲机头双占：{[j['id'] for j in live]}")
        seam = api.seam()
        return started, seam["问题"]


def main() -> int:
    started_wait, issues_wait = run_case("等候")
    check(started_wait, "等候档收口后第二笔应开打，实未开")
    check(not issues_wait, f"等候档合缝撕裂：{issues_wait}")

    started_fail, issues_fail = run_case("失败")
    check(not started_fail, "失败档收口后第二笔不应开打，实开了")
    check(not issues_fail, f"失败档合缝撕裂：{issues_fail}")

    # 档位对调：同一剧情、只换入口档，两路必须对调。
    check(started_wait != started_fail, "两档收口后开不开竟然相同，档未生效")

    print("PASS after_finish_follow_or_not")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
