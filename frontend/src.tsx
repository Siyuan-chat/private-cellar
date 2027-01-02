import { createRoot } from "react-dom/client";
import { useState, useRef, useEffect, ReactNode } from "react";
import "./app.css";
import { Collection } from "./inventory";

type Counts = { held: number; sealed: number; occupied: number };
export type Bottle = {
  id: string;
  release_id: string;
  wine: string;
  vintage: string;
  state: string;
  slot: number | null;
  version: number;
};
type Inventory = { counts: Counts; bottles: Bottle[] };
type Proposal = {
  client_id: string;
  requester_principal: string;
  idempotency_key: string;
  preview_id: string;
  operation_id: string;
  snapshot_version: number;
  remaining: number;
  canonical_command: { action: string };
  proposal_digest: string;
  before: Inventory;
  after: Inventory;
};
type Receipt = Inventory & {
  command_id: string;
  committed_snapshot_version: number;
  client_id?: string;
};
type Queue = { snapshot_version: number; items: Proposal[] };
type Client = {
  client_id: string;
  revision: number;
  active: boolean;
  scopes: string[];
};
type Code = { code: string; client_id: string };
export type Call = <T>(path: string, body?: object) => Promise<T>;
const actions: Record<string, string> = {
  receive: "收货入柜",
  move: "移动酒瓶",
  open: "开瓶",
  finish: "喝完",
};
const labels: Record<string, string> = {
  "inventory.read": "库存",
  "inventory.preview": "提案",
  "inventory.location.read": "位置",
  "inventory.history.read": "历史",
  "result.read": "结果",
};
const errors: Record<string, string> = {
  DATABASE_BUSY: "数据库忙，请稍后刷新并核对执行记录。",
  SLOT_CONFLICT: "格位冲突，请刷新后选择空位。",
  INVALID_INPUT: "请检查年份、酒名及格号。",
  INVALID_TRANSITION: "当前状态不允许此操作，请检查目标格位。",
  FORBIDDEN: "权限不足或会话已失效，请检查登录码和授权。",
  STALE_VERSION: "库存已变更，需重新提案。",
  APPROVAL_EXPIRED: "提案已过期，需重新提案。",
  PREVIEW_NOT_FOUND: "提案已失效或已处理，请查执行记录。",
  MEDIA_VALIDATION_UNAVAILABLE:
    "未完成媒体验证，请安装项目的 media 依赖后重试。",
  CORRUPT_STORAGE: "数据完整性异常，请停止写入并核对备份。",
  STORAGE_ERROR: "存储异常，请停止操作并在可信终端核验。",
  INVALID_RECEIPT: "回执核验失败，请停止操作。",
  REPLAY_MISMATCH: "库存核验失败，请停止操作。",
};
export function message(e: unknown) {
  return (
    (e instanceof Error && errors[e.message]) ||
    "请求未确认，请刷新并查阅执行记录，勿重复操作。"
  );
}
function Row({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="row">
      <span>{name}</span>
      <code>{children}</code>
    </div>
  );
}
function state(b?: Bottle) {
  if (!b) return "新建";
  return (
    { sealed: "未开", opened: "已开", finished: "已喝完" }[b.state] +
    " · " +
    (b.state === "finished"
      ? "不再持有"
      : b.slot === null
        ? "柜外 · 未细分"
        : "格位 " + b.slot) +
    " · v" +
    b.version
  );
}
function totals(c: Counts) {
  return "持有 " + c.held + "　未开 " + c.sealed + "　占位 " + c.occupied;
}
function Bottles({ after, before }: { after: Bottle[]; before?: Bottle[] }) {
  return (
    <>
      {after.map((b) => (
        <div className="bottle" key={b.id}>
          <b>
            {b.wine} · {b.vintage}
          </b>
          <div>
            {before && state(before.find((x) => x.id === b.id)) + " → "}
            {state(b)}
          </div>
          <Row name="酒瓶 ID">{b.id}</Row>
          <Row name="酒款批次">{b.release_id}</Row>
        </div>
      ))}
    </>
  );
}
function Result({ r }: { r: Receipt }) {
  return (
    <section>
      <h2>已提交 · 版本 {r.committed_snapshot_version}</h2>
      <Row name="操作 ID">{r.command_id}</Row>
      {r.client_id && <Row name="客户端">{r.client_id}</Row>}
      <Bottles after={r.bottles} />
      <p>{totals(r.counts)}（提交时）</p>
    </section>
  );
}
type Props = { api: Call; notice: (s: string) => void };
function Review({
  api,
  notice,
  p,
  version,
  start,
}: Props & { p: Proposal; version: number; start: number }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Receipt | "rejected">();
  const remaining = () =>
    Math.floor(p.remaining - (performance.now() - start) / 1000);
  const [left, setLeft] = useState(remaining);
  useEffect(() => {
    const id = setInterval(() => setLeft(remaining()), 500);
    return () => clearInterval(id);
  }, [start]);
  if (result) return result === "rejected" ? null : <Result r={result} />;
  async function decide(action: string) {
    setBusy(true);
    try {
      const data = await api<Receipt | "rejected">(
        "owner/approvals/" + p.preview_id + "/" + action,
        { proposal_digest: p.proposal_digest },
      );
      setResult(data);
      notice(data === "rejected" ? "已拒绝。" : "已批准并执行。");
    } catch (e) {
      notice(message(e));
    }
  }
  const disabled = busy || left <= 0 || version !== p.snapshot_version;
  return (
    <section>
      <small>
        库存版本 {version}　/　预览版本 {p.snapshot_version}
      </small>
      <h2>
        {actions[p.canonical_command.action]} · {p.after.bottles.length} 瓶
      </h2>
      <Row name="请求主体">{p.requester_principal}</Row>
      <Row name="客户端">{p.client_id}</Row>
      <Row name="操作 ID">{p.operation_id}</Row>
      <Row name="业务键">{p.idempotency_key}</Row>
      <Bottles after={p.after.bottles} before={p.before.bottles} />
      <Row name="变更前">{totals(p.before.counts)}</Row>
      <Row name="变更后">{totals(p.after.counts)}</Row>
      <details>
        <summary>完整提案与摘要</summary>
        <code>{JSON.stringify(p, null, 2)}</code>
      </details>
      <div className="actions">
        <button
          disabled={disabled}
          className="primary"
          onClick={() => decide("approve-execute")}
        >
          批准并执行
        </button>
        <button disabled={disabled} onClick={() => decide("reject")}>
          拒绝
        </button>
        <time>
          {left <= 0
            ? "已过期，请重新提案"
            : version !== p.snapshot_version
              ? "版本冲突，请重新提案"
              : "剩余 " + left + " 秒"}
        </time>
      </div>
    </section>
  );
}
function Clients({
  api,
  notice,
  entries,
  reload,
}: Props & { entries: Client[]; reload: () => void }) {
  const [scopes, setScopes] = useState<string[]>([]);
  const [code, setCode] = useState<Code>();
  useEffect(() => {
    const id = setTimeout(() => setCode(undefined), 120000);
    return () => clearTimeout(id);
  }, [code]);
  async function issue(entry?: Client) {
    setCode(undefined);
    try {
      const data = await api<Code>(
        entry
          ? "owner/clients/" + entry.client_id + "/connect"
          : "owner/clients",
        entry || { scopes },
      );
      setCode({ ...data, client_id: entry?.client_id || data.client_id });
    } catch (e) {
      notice(message(e));
    }
  }
  async function revoke(entry: Client) {
    if (!confirm("永久撤销此客户端的全部授权？")) return;
    try {
      await api("owner/clients/" + entry.client_id + "/revoke", {});
      reload();
    } catch (e) {
      notice(message(e));
    }
  }
  return (
    <>
      <section>
        <h2>配对受限客户端</h2>
        <p>按需选择权限。仅向对应客户端提供两分钟内有效的一次性码。</p>
        {Object.entries(labels).map(([scope, name]) => (
          <label key={scope}>
            <input
              type="checkbox"
              checked={scopes.includes(scope)}
              onChange={(e) =>
                setScopes(
                  e.target.checked
                    ? [...scopes, scope]
                    : scopes.filter((x) => x !== scope),
                )
              }
            />
            {name}
          </label>
        ))}
        <div className="actions">
          <button className="primary" onClick={() => issue()}>
            生成配对码
          </button>
        </div>
        {code && (
          <div className="bottle">
            <Row name="客户端">{code.client_id}</Row>
            <Row name="一次性码">{code.code}</Row>
          </div>
        )}
      </section>
      {entries.map((e) => (
        <section key={e.client_id}>
          <Row name={e.active ? "已登记" : "已撤销"}>{e.client_id}</Row>
          <Row name="授权代次">{e.revision}</Row>
          <Row name="权限">
            {e.scopes.map((s) => labels[s]).join("、") || "无"}
          </Row>
          {e.active && (
            <div className="actions">
              <button onClick={() => issue(e)}>确认授权并签发重连码</button>
              <button onClick={() => revoke(e)}>撤销授权</button>
            </div>
          )}
        </section>
      ))}
    </>
  );
}
const tabs: Record<string, string> = {
  home: "我的库存",
  queue: "待审批",
  history: "执行记录",
  clients: "客户端",
  verify: "核验库存",
};
function App() {
  const [, bump] = useState(0);
  const token = useRef("");
  const generation = useRef(0);
  const [signed, sign] = useState(false);
  const [tab, select] = useState("queue");
  const [content, render] = useState<ReactNode>();
  const [status, notice] = useState("");
  const api: Call = async (path, body) => {
    const headers: Record<string, string> = { "X-Cellar": "1" };
    if (token.current) headers.Authorization = "Bearer " + token.current;
    if (body) headers["Content-Type"] = "application/json";
    const r = await fetch("/api/v1/" + path, {
      headers,
      method: body ? "POST" : "GET",
      body: body ? JSON.stringify(body) : undefined,
      cache: "no-store",
      redirect: "error",
      credentials: "omit",
    });
    const doc = await r.json();
    if (!r.ok) throw Error(doc.error.code);
    return path === "inventory"
      ? { ...doc.data, snapshot_version: doc.snapshot_version }
      : doc.data;
  };
  async function load(page: string, focus?: string) {
    bump((x) => x + 1);
    select(page);
    render(null);
    notice("");
    const id = ++generation.current,
      start = performance.now();
    if (page === "home") return;
    const props = {
      api,
      notice: (s: string) => {
        if (id === generation.current) notice(s);
      },
    };
    let next: ReactNode;
    try {
      if (page === "clients") {
        const entries = await api<Client[]>("owner/clients");
        next = (
          <Clients
            key={id}
            {...props}
            entries={entries}
            reload={() => load("clients")}
          />
        );
      } else if (page === "verify") {
        const v = await api<{
          snapshot_version: number;
          events: number;
          counts: Counts;
        }>("owner/storage/verify", {});
        props.notice(
          "核验通过 · 版本 " +
            v.snapshot_version +
            " · " +
            v.events +
            " 条事件 · " +
            totals(v.counts),
        );
      } else if (page === "history") {
        const results = await api<Receipt[]>("owner/results");
        next = results.map((r) => <Result key={r.command_id} r={r} />);
        if (!results.length) props.notice("暂无已提交的服务操作。");
      } else {
        const queue = await api<Queue>("owner/approvals");
        if (focus) props.notice("当前只显示刚创建的提案。点击待审批查看全部。");
        next = queue.items
          .filter((p) => !focus || p.preview_id === focus)
          .map((p) => (
            <Review
              {...props}
              key={id + p.preview_id}
              p={p}
              version={queue.snapshot_version}
              start={start}
            />
          ));
        if (focus && !queue.items.some((p) => p.preview_id === focus))
          props.notice("未找到该提案，请查执行记录。");
        else if (!queue.items.length)
          props.notice("暂无待审批提案。收到新请求后请刷新。");
      }
      if (id === generation.current) render(next);
    } catch (e) {
      props.notice(message(e));
    }
  }
  const input = useRef<HTMLInputElement>(null);
  async function enter() {
    if (!input.current) return;
    const code = input.current.value.trim();
    input.current.value = "";
    try {
      token.current = (
        await api<{ token: string }>("session/owner", { code })
      ).token;
      sign(true);
      load("home");
    } catch (e) {
      notice(message(e));
    }
  }
  async function exit() {
    generation.current++;
    render(null);
    try {
      await api("logout", {});
      token.current = "";
      sign(false);
      notice("");
    } catch {
      notice("退出未确认，请在终端停止服务。");
    }
  }
  return (
    <>
      <header>
        <div className="wrap bar">
          <strong>
            <i>窖</i> 私人酒窖
          </strong>
          <span className="local">● 本机连接</span>
          {signed && (
            <button id="exit" onClick={exit}>
              退出
            </button>
          )}
        </div>
      </header>
      <main className="wrap">
        {signed ? (
          <>
            <div className="bar">
              <h1>{tab === "home" ? "我的藏酒" : "酒窖审批台"}</h1>
              <button id="refresh" onClick={() => load(tab)}>
                刷新
              </button>
            </div>
            <nav>
              {Object.entries(tabs).map(([id, label]) => (
                <button
                  key={id}
                  id={id}
                  className={tab === id ? "active" : ""}
                  onClick={() => load(id)}
                >
                  {label}
                </button>
              ))}
            </nav>
            <div hidden={tab !== "home"}>
              <Collection
                api={api}
                active={tab === "home" ? generation.current : 0}
                review={(id) => load("queue", id)}
              />
            </div>
          </>
        ) : (
          <section id="login">
            <small>PRIVATE CELLAR　 /　 OWNER</small>
            <h1>私人酒窖</h1>
            <p>
              请从启动服务的本机终端获取一次性登录码。登录码有效期为两分钟。
            </p>
            <label htmlFor="code">Owner 登录码</label>
            <input
              type="password"
              ref={input}
              id="code"
              autoComplete="off"
              spellCheck={false}
              maxLength={64}
              onKeyDown={(e) => {
                if (e.key === "Enter") enter();
              }}
            />
            <button className="primary" id="enter" onClick={enter}>
              进入酒窖
            </button>
          </section>
        )}
        <p id="notice" role="status">
          {status}
        </p>
        <div id="content">{content}</div>
      </main>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
