import { useEffect, useState } from "react";
import { api } from "../api";

function newReceipt() {
  // 浏览器内生成一次性回执；同作业连点复用它，改档/重排队才换新。
  if (window.crypto?.randomUUID) return window.crypto.randomUUID().replace(/-/g, "");
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

export default function StartPrint() {
  const [jobs, setJobs] = useState([]);
  const [policy, setPolicy] = useState(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  // 每笔作业的争机席选择与回执：入口就在开打手旁。
  const [seatMode, setSeatMode] = useState({});
  const [receipts, setReceipts] = useState({});

  async function refresh() {
    const [j, p] = await Promise.all([api.jobs(), api.policy()]);
    setJobs(j);
    setPolicy(p);
  }

  useEffect(() => {
    refresh().catch((e) => setErr(e.message));
  }, []);

  function modeOf(j) {
    return seatMode[j.id] || "等候";
  }

  function receiptOf(j) {
    // 同作业连点：沿用同一回执，服务端幂等回同一裁决。没有则发一枚。
    if (receipts[j.id]) return receipts[j.id];
    const r = newReceipt();
    setReceipts((prev) => ({ ...prev, [j.id]: r }));
    return r;
  }

  function changeMode(j, mode) {
    // 改档必须对调：旧回执作废，换一枚新回执重判。
    setSeatMode((prev) => ({ ...prev, [j.id]: mode }));
    setReceipts((prev) => ({ ...prev, [j.id]: newReceipt() }));
  }

  async function start(j) {
    setErr("");
    setMsg("");
    const body = { seat_mode: modeOf(j), receipt: receiptOf(j) };
    try {
      const res = await api.start(j.id, body);
      const seat = res.争机 || {};
      if (seat.判 === "等候") {
        setMsg(`作业#${j.id} 已进可核等候 · 回执 ${seat.回执}`);
      } else if (seat.判 === "失败") {
        setMsg(`作业#${j.id} 争机当场失败 · 回执 ${seat.回执}`);
      } else {
        setMsg(`作业#${j.id} 已开打并落独占闩`);
      }
      await refresh();
    } catch (ex) {
      setErr(ex.message);
    }
  }

  async function finish(id) {
    setErr("");
    setMsg("");
    try {
      await api.finish(id);
      setMsg(`作业#${id} 已收口，释放机头`);
      await refresh();
    } catch (ex) {
      setErr(ex.message);
    }
  }

  async function requeue(id) {
    setErr("");
    setMsg("");
    try {
      await api.requeue(id);
      setReceipts((prev) => ({ ...prev, [id]: newReceipt() }));
      setMsg(`作业#${id} 已重排队，可再判`);
      await refresh();
    } catch (ex) {
      setErr(ex.message);
    }
  }

  const ready = jobs.filter((j) => ["排队", "挂起", "等候中"].includes(j.status));
  const failed = jobs.filter((j) => j.status === "开打失败");
  const active = jobs.filter((j) => j.status === "开打中");

  return (
    <>
      <h2>开打手</h2>
      <p className="lead">
        当前独占模式：{policy ? policy.exclusive_mode : "…"}。开打会占住机头，收口才释放。机头已被别的作业占住时，按行内争机席裁决：
        等候档进可核等候、收口后按回执先后接上；失败档当场失败、收口后也不自动开打。
      </p>
      <div className="panel">
        <h3 style={{ marginTop: 0, fontFamily: "var(--display)" }}>可开打</h3>
        <table>
          <thead>
            <tr>
              <th>编号</th>
              <th>标题</th>
              <th>机头</th>
              <th>状态</th>
              <th>争机席</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {ready.map((j) => (
              <tr key={j.id}>
                <td>{j.id}</td>
                <td>{j.title}</td>
                <td>{j.head_id}</td>
                <td>{j.status}</td>
                <td>
                  <select value={modeOf(j)} onChange={(e) => changeMode(j, e.target.value)}>
                    <option value="等候">等候</option>
                    <option value="失败">失败</option>
                  </select>
                </td>
                <td>
                  <button type="button" onClick={() => start(j)}>
                    开打
                  </button>
                </td>
              </tr>
            ))}
            {!ready.length && (
              <tr>
                <td colSpan={6}>没有排队、挂起或等候中的作业</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="panel">
        <h3 style={{ marginTop: 0, fontFamily: "var(--display)" }}>开打中</h3>
        <table>
          <thead>
            <tr>
              <th>编号</th>
              <th>标题</th>
              <th>机头</th>
              <th>回执</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {active.map((j) => (
              <tr key={j.id}>
                <td>{j.id}</td>
                <td>{j.title}</td>
                <td>{j.head_id}</td>
                <td>{j.seat_receipt || "—"}</td>
                <td>
                  <button type="button" className="ghost" onClick={() => finish(j.id)}>
                    收口
                  </button>
                </td>
              </tr>
            ))}
            {!active.length && (
              <tr>
                <td colSpan={5}>当前没有开打中作业</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {!!failed.length && (
        <div className="panel">
          <h3 style={{ marginTop: 0, fontFamily: "var(--display)" }}>争机失败回执</h3>
          <table>
            <thead>
              <tr>
                <th>编号</th>
                <th>标题</th>
                <th>机头</th>
                <th>回执</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {failed.map((j) => (
                <tr key={j.id}>
                  <td>{j.id}</td>
                  <td>{j.title}</td>
                  <td>{j.head_id}</td>
                  <td>{j.seat_receipt || "—"}</td>
                  <td>
                    <button type="button" className="ghost" onClick={() => requeue(j.id)}>
                      重排队再判
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="panel">
        {msg && <p className="okmsg">{msg}</p>}
        {err && <p className="msg">{err}</p>}
      </div>
    </>
  );
}
