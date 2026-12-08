# 印程（inkrun）

假脱机作业队列 · 机头独占开打 · 卡纸/取消/重排队命运控制台。

- 前端 http://127.0.0.1:9000
- API http://127.0.0.1:14000

```bash
docker compose up -d --build
```

## 争机裁决（两笔抢同一机头）

开打手每行带一个“争机席”：`等候` 或 `失败`。同一机头已被别的作业独占时：

- **等候**：进可核等候——作业落 `等候中`，回执写进 `seat_wait_queue/`；机头态、闩、纸道一概不动，
  收口前绝不置 `开打中`。占闩作业收口后按回执先后自动接上（同一套落闩动作）。
- **失败**：当场失败——作业落 `开打失败`，回执写进 `seat_wait_reject/`；收口后也不自动开打，
  要开打须先重排队再判。

两档互斥：改档即对调（旧回执撤下、作业态退回、重判），绝不会“等候接上”与“当场失败”相串。
同作业连点沿用同一回执，服务端幂等回同一裁决；换回执即改档。

`GET /api/争机` 列出全部裁决账与两目录回执份数；`GET /api/合缝` 把开打手、假脱机列、机头态、
独占、事记、落盘回执一次核完。

证据目录默认落在仓库根的 `seat_wait_queue/` 与 `seat_wait_reject/`；容器部署用
`INKRUN_HOME=/data` 把它们挪到挂载盘。API 重启时会以 DB 为唯一真源对齐落盘回执，
抹掉“飞行中杀进程”留下的半截文件。

## 验袋

`fixtures/` 下每支脚本独立起一个隔离 API（临时库 + 临时证据目录，跑完即弃），退出码 0 即过关。
需要后端依赖；虚拟环境请设 `INKRUN_PYTHON` 指向其 python。

```bash
python fixtures/wait_until_first_done.py
python fixtures/reject_second_immediately.py
python fixtures/after_finish_follow_or_not.py
python fixtures/other_head_safe.py
python fixtures/abort_api_mid_second_start.py
python fixtures/race_finish_while_second_starts.py
python fixtures/seat_mode_swap_and_never_fail.py
```

`INKRUN_START_DELAY_MS` 仅供验袋把开打/收口的事务提交窗口拉长，正式部署不要设。
