"""验袋：失败档必须当场失败、可核；收口后也不得自动开打；永远只失败不许过关。

剧情：甲机头 first-live 开打中；second-fail 对同一甲机头再点开打，档=失败。
断言：第二笔当场“开打失败”，留 reject 回执；first-live 收口后 second-fail 不被接上。
      再连点（同回执）仍回同一失败回执；不经重排队直接开打被拒。
"""
from __future__ import annotations
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from _harness import Env, check, assert_clean_seam  # noqa: E402


def main() -> int:
    with Env() as env:
        api = env.api
        first = api.post("/作业", {"title": "first-live", "head_id": "head-a", "pages": 3})
        second = api.post("/作业", {"title": "second-fail", "head_id": "head-a", "pages": 2})

        api.post(f"/作业/{first['id']}/开打", {"seat_mode": "等候", "receipt": "r-first"})

        res = api.post(f"/作业/{second['id']}/开打", {"seat_mode": "失败", "receipt": "r-fail"})
        seat = res["争机"]
        check(seat["判"] == "失败", f"失败档应判失败，实得 {seat['判']}")
        check(seat["回执"] == "r-fail", "失败回执未沿用调用方回执")
        check(api.job(second["id"])["status"] == "开打失败", "second-fail 未落开打失败")
        check(env.reject_files() == ["r-fail.json"], f"reject 回执落盘不对：{env.reject_files()}")
        check(env.queue_files() == [], "失败档不应留 queue 回执")
        check(api.lock("head-a")["job_id"] == first["id"], "失败档不该动机头闩")
        assert_clean_seam(api, "失败档当场")

        # 连点（同回执）：幂等回同一失败裁决，不重复落回执。
        again = api.post(f"/作业/{second['id']}/开打", {"seat_mode": "失败", "receipt": "r-fail"})
        check(again["争机"]["判"] == "失败", "连点未回同一失败裁决")
        check(again["争机"]["回执"] == "r-fail", "连点回执变了")
        check(env.reject_files() == ["r-fail.json"], "连点重复落 reject 回执")

        # 失败档不得无故再开打：不带新档位/新回执的裸重试，仍须回失败、不得开打。
        plain = api.post(f"/作业/{second['id']}/开打")
        check(plain["争机"]["判"] == "失败", "裸重试竟放行开打")
        check(api.job(second["id"])["status"] == "开打失败", "裸重试把失败档改成开打")

        # 收口后：second-fail 绝不能被自动接上。
        fin = api.post(f"/作业/{first['id']}/收口")
        check(fin["接上作业"] is None, "失败档被收口自动接上")
        check(api.job(second["id"])["status"] == "开打失败", "收口后失败档状态被改动")
        check(api.head_state("head-a") == "空闲", "收口后机头未空闲")
        check(api.lock("head-a")["held"] == 0, "收口后闩未释放")
        check(env.reject_files() == ["r-fail.json"], "收口后失败回执应留存可核")
        assert_clean_seam(api, "收口后失败档仍未被接")

        # 要开打得先重排队；重排队撤旧回执，再判按当时机头状态走。
        api.post(f"/作业/{second['id']}/重排队")
        check(env.reject_files() == [], "重排队后旧失败回执应撤下")
        check(api.job(second["id"])["status"] == "排队", "重排队后未回排队")
        res2 = api.post(f"/作业/{second['id']}/开打", {"seat_mode": "失败", "receipt": "r-fail2"})
        check(res2["争机"]["判"] == "开打", "机头已空，重排队后失败档应能正常开打")
        check(api.job(second["id"])["status"] == "开打中", "重排队后未开打")
        assert_clean_seam(api, "重排队后")

    print("PASS reject_second_immediately")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
