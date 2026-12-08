import { useEffect, useState } from "react";
import { api } from "../api";

export default function SeatContest() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");

  async function refresh() {
    setErr("");
    try {
      setData(await api.seatContests());
    } catch (ex) {
      setErr(ex.message);
    }
  }

  useEffect(() => {
    refresh().catch((e) => setErr(e.message));
  }, []);

  const rows = data?.争机 || [];

  return (
    <>
      <h2>争机卷</h2>
      <p className="lead">
        同机头两笔开打时的裁决账：等候档留 queue 回执、失败档留 reject 回执。回执一旦落下，等候接上与当场失败不会相串。
      </p>
      <div className="panel">
        <button type="button" onClick={refresh}>
          重新读卷
        </button>
        {data && (
          <p>
            等候档 queue 回执 {data.queue回执} 份 · 失败档 reject 回执 {data.reject回执} 份
          </p>
        )}
        <table>
          <thead>
            <tr>
              <th>回执</th>
              <th>机头</th>
              <th>作业</th>
              <th>占闩作业</th>
              <th>档</th>
              <th>状态</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.receipt}>
                <td style={{ fontFamily: "monospace" }}>{c.receipt}</td>
                <td>{c.head_id}</td>
                <td>{c.job_id}</td>
                <td>{c.blocking_job_id ?? "—"}</td>
                <td>
                  <span className={`tag ${c.mode === "等候" ? "warn" : "bad"}`}>{c.mode}</span>
                </td>
                <td>{c.status}</td>
                <td>{c.updated_at}</td>
              </tr>
            ))}
            {!rows.length && (
              <tr>
                <td colSpan={7}>暂无争机裁决</td>
              </tr>
            )}
          </tbody>
        </table>
        {err && <p className="msg">{err}</p>}
      </div>
    </>
  );
}
