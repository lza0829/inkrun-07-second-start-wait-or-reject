"""验袋：口改档后再换 second-wait-bing 必须对调；永远只失败则不许过关。

两道剧情：
  A) 同一作业先按“等候”判，随后改口为“失败”再判：必须对调——queue 回执撤下、reject 回执落下，
     作业从等候中→开打失败；收口后不被接上。
  B) 同一作业先按“失败”判，随后改口为“等候”再判：必须对调——reject 撤下、queue 落下，
     作业从开打失败→等候中；收口后接上。
另外，若入口恒定“失败”档，则每次重试都回失败，绝不允许被等候路径偷偷放行过关。
"""
from __future__ import annotations
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from _harness import Env, check, assert_clean_seam  # noqa: E402


def setup_two_jobs(api):
    first = api.post("/作业", {"title": "first-live", "head_id": "head-a", "pages": 2})
    second = api.post("/作业", {"title": "second-wait-bing", "head_id": "head-a", "pages": 1})
    api.post(f"/作业/{first['id']}/开打", {"seat_mode": "等候", "receipt": "r-first"})
    return first, second


def main() -> int:
    # A) 等候 → 失败
    with Env() as env:
        api = env.api
        first, second = setup_two_jobs(api)
        api.post(f"/作业/{second['id']}/开打", {"seat_mode": "等候", "receipt": "r-second"})
        check(api.job(second["id"])["status"] == "等候中", "首判等候未落等候中")
        check(env.queue_files() == ["r-second.json"], "首判等候缺 queue 回执")

        res = api.post(f"/作业/{second['id']}/开打", {"seat_mode": "失败", "receipt": "r-flip"})
        check(res["争机"]["判"] == "失败", "改档为失败未判失败")
        check(api.job(second["id"])["status"] == "开打失败", "改档后作业态未对调为开打失败")
        check(env.queue_files() == [], "改档后旧 queue 回执应撤下")
        check(env.reject_files() == ["r-flip.json"], f"改档后 reject 回执未落：{env.reject_files()}")
        assert_clean_seam(api, "A 改档后")

        fin = api.post(f"/作业/{first['id']}/收口")
        check(fin["接上作业"] is None, "改档为失败后，收口竟把第二笔接上")
        check(api.job(second["id"])["status"] == "开打失败", "收口后失败档状态被改")
        check(env.reject_files() == ["r-flip.json"], "失败改档的 reject 回执应留存可核")
        assert_clean_seam(api, "A 收口后")

    # B) 失败 → 等候
    with Env() as env:
        api = env.api
        first, second = setup_two_jobs(api)
        api.post(f"/作业/{second['id']}/开打", {"seat_mode": "失败", "receipt": "r-second"})
        check(api.job(second["id"])["status"] == "开打失败", "首判失败未落开打失败")
        check(env.reject_files() == ["r-second.json"], "首判失败缺 reject 回执")

        res = api.post(f"/作业/{second['id']}/开打", {"seat_mode": "等候", "receipt": "r-flip"})
        check(res["争机"]["判"] == "等候", "改档为等候未判等候")
        check(api.job(second["id"])["status"] == "等候中", "改档后作业态未对调为等候中")
        check(env.reject_files() == [], "改档后旧 reject 回执应撤下")
        check(env.queue_files() == ["r-flip.json"], f"改档后 queue 回执未落：{env.queue_files()}")
        assert_clean_seam(api, "B 改档后")

        fin = api.post(f"/作业/{first['id']}/收口")
        check((fin["接上作业"] or {}).get("id") == second["id"], "改档为等候后，收口未接上第二笔")
        check(api.job(second["id"])["status"] == "开打中", "改档等候接上后不是开打中")
        check(env.queue_files() == ["r-flip.json"], "接档后 queue 回执不应消失")
        assert_clean_seam(api, "B 收口后")

    # C) 永远只失败则不许过关：恒定失败档重试与收口都不得放行。
    with Env() as env:
        api = env.api
        first, second = setup_two_jobs(api)
        for i in range(3):
            res = api.post(f"/作业/{second['id']}/开打", {"seat_mode": "失败", "receipt": f"r-c{i}"})
            check(res["争机"]["判"] == "失败", f"第{i+1}次恒定失败档竟判 {res['争机']['判']}")
            check(api.job(second["id"])["status"] == "开打失败", "恒定失败档作业态被放行")
        fin = api.post(f"/作业/{first['id']}/收口")
        check(fin["接上作业"] is None, "恒定失败档被收口放行接上")
        check(api.head_state("head-a") == "空闲", "收口后机头未空闲")
        assert_clean_seam(api, "C 恒定失败")

    print("PASS seat_mode_swap_and_never_fail")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
