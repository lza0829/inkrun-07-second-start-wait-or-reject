"""验袋：开打飞行中杀 API，重启后不得双占。

剧情：甲机头 first-live 已开打中；second-wait 开打请求飞行中（事务未提交）时 SIGKILL 掉 API，
再重启。断言：重启后仍只有 first-live 一笔占甲机头，没有半截闩/半截回执，合缝干净。
"""
from __future__ import annotations
import sys
import threading
import time
import urllib.error

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from _harness import Env, check, assert_clean_seam  # noqa: E402


def main() -> int:
    # 把开打事务提交前窗口拉到 600ms，制造可命中的“飞行中”窗口。
    with Env(start_delay_ms=600) as env:
        api = env.api
        first = api.post("/作业", {"title": "first-live", "head_id": "head-a", "pages": 2})
        second = api.post("/作业", {"title": "second-wait", "head_id": "head-a", "pages": 1})
        api.post(f"/作业/{first['id']}/开打", {"seat_mode": "等候", "receipt": "r-first"})
        check(api.job(first["id"])["status"] == "开打中", "first-live 未开打")

        outcome = {}

        def fire():
            try:
                outcome["res"] = api.post(
                    f"/作业/{second['id']}/开打", {"seat_mode": "等候", "receipt": "r-second"}
                )
            except Exception as e:  # 被杀时连接断，属预期
                outcome["err"] = repr(e)

        t = threading.Thread(target=fire, daemon=True)
        t.start()
        # 等请求确实已进入事务（服务端开始写、未提交），再杀。
        time.sleep(0.35)
        env.kill_api()  # SIGKILL，进程无收尾
        t.join(timeout=5)

        # 重启：SQLite 回滚未提交事务，不允许出现半截回执。
        api = env.restart_api()

        check(api.job(second["id"])["status"] != "开打中", "重启后 second-wait 半截开打")
        check(api.head_state("head-a") == "开打中", "重启后甲机头态不对")
        check(api.lock("head-a")["job_id"] == first["id"], "重启后闩易主")

        live = [j for j in api.get("/作业") if j["head_id"] == "head-a" and j["status"] == "开打中"]
        check(len(live) == 1 and live[0]["id"] == first["id"], f"重启后甲机头非单占：{[j['id'] for j in live]}")

        # 半截回执不得留在盘上（DB 回滚后启动对齐已抹掉）。
        check(env.queue_files() == [], f"重启后仍有半截 queue 回执：{env.queue_files()}")
        check(env.reject_files() == [], f"重启后仍有半截 reject 回执：{env.reject_files()}")
        assert_clean_seam(api, "重启后")

        # 收口后再争，仍按单占规则走，不双占。
        fin = api.post(f"/作业/{first['id']}/收口")
        check(fin["接上作业"] is None, "重启后收口不应接上任何半截等候")
        check(api.head_state("head-a") == "空闲", "收口后甲机头未空闲")
        assert_clean_seam(api, "重启收口后")

        # 重启后等候档仍要能接：新占闩作业收口时，盘上回执与 DB 必须一致。
        third = api.post("/作业", {"title": "third-live", "head_id": "head-a", "pages": 1})
        api.post(f"/作业/{third['id']}/开打", {"seat_mode": "等候", "receipt": "r-third"})
        fourth = api.post("/作业", {"title": "fourth-wait", "head_id": "head-a", "pages": 1})
        api.post(f"/作业/{fourth['id']}/开打", {"seat_mode": "等候", "receipt": "r-fourth"})
        check(env.queue_files() == ["r-fourth.json"], f"重启后等候回执落盘不对：{env.queue_files()}")
        fin2 = api.post(f"/作业/{third['id']}/收口")
        check((fin2["接上作业"] or {}).get("id") == fourth["id"], "重启后等候档卡死，未接上")
        assert_clean_seam(api, "重启后再接档")

    print("PASS abort_api_mid_second_start")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
