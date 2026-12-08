"""验袋：second-wait 开打飞行中，收口 first-live——不得与入口档对打。

剧情：甲机头 first-live 开打中；second-wait 以“等候”档发起开打，请求飞行中；
同时 first-live 收口。两者并发抢 SQLite 写锁，遵守“同一事务内先读后写”的串行化。
断言：无论谁先落定，最终都不得双占、不得档串：
      要么 second 落等候中（后收口再触发接档），要么 second 接上开打中；
      绝不允许 second 既不是等候中也不是开打中，且 first 必须完成、机头单占。
"""
from __future__ import annotations
import sys
import threading
import time

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from _harness import Env, check, assert_clean_seam, wait_for  # noqa: E402


def main() -> int:
    with Env(start_delay_ms=350) as env:
        api = env.api
        first = api.post("/作业", {"title": "first-live", "head_id": "head-a", "pages": 2})
        second = api.post("/作业", {"title": "second-wait", "head_id": "head-a", "pages": 1})
        api.post(f"/作业/{first['id']}/开打", {"seat_mode": "等候", "receipt": "r-first"})

        results = {}

        def start_second():
            try:
                results["start"] = api.post(
                    f"/作业/{second['id']}/开打", {"seat_mode": "等候", "receipt": "r-second"}
                )
            except Exception as e:
                results["start_err"] = repr(e)

        def finish_first():
            # 略迟一点，让它撞在 second 的飞行窗口里。
            time.sleep(0.05)
            try:
                results["finish"] = api.post(f"/作业/{first['id']}/收口")
            except Exception as e:
                results["finish_err"] = repr(e)

        t1 = threading.Thread(target=start_second)
        t2 = threading.Thread(target=finish_first)
        t1.start()
        t2.start()
        t1.join(timeout=20)
        t2.join(timeout=20)

        check("start" in results, f"second 开打请求未完成：{results.get('start_err')}")
        check("finish" in results, f"first 收口请求未完成：{results.get('finish_err')}")
        check(api.job(first["id"])["status"] == "已完成", "first-live 未完成")

        # 两种合法收敛：second 先落等候、后被收口接上；或收口先落、second 直接开打。
        seam = assert_clean_seam(api, "并发后")

        status_second = api.job(second["id"])["status"]
        check(status_second in ("开打中", "等候中", "排队"), f"second 落到了非法态：{status_second}")

        live = [j for j in api.get("/作业") if j["head_id"] == "head-a" and j["status"] == "开打中"]
        check(len(live) <= 1, f"并发后甲机头双占：{[j['id'] for j in live]}")

        # 若 second 落等候中（收口先于判定落定），补一次收口不会重接；但正常路径应已自动接上。
        wait_for(lambda: api.job(second["id"])["status"] in ("开打中",), timeout=2, what="等候应被接上")
        check(api.head_state("head-a") == "开打中", "接上后机头态不对")
        check(api.lock("head-a")["job_id"] == second["id"], "接上后闩未转给 second")
        assert_clean_seam(api, "接上后")

        # 档不串：等候档第二笔绝不得落成开打失败。
        res = results["start"]["争机"]
        check(res["判"] in ("等候", "开打"), f"second 判成 {res['判']}，与等候档对打")
        check(api.job(second["id"])["status"] != "开打失败", "等候档落成开打失败，档与状态相串")

    print("PASS race_finish_while_second_starts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
