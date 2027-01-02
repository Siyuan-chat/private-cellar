import { Journal } from "./tasting";
import {
  Catalog,
  FiltersBar,
  empty,
  match,
  Photo,
  cover,
  Editor,
} from "./catalog";
import { useState, useRef, useLayoutEffect, useEffect, ReactNode } from "react";
import { Bottle, Call, message } from "./src";
import "./inventory.css";

const views = { wall: "酒标墙", table: "库存表格", rack: "柜位图" };
type View = keyof typeof views;
const columns = {
  wine: "酒款",
  vintage: "年份",
  state: "状态",
  slot: "位置",
  id: "酒瓶 ID",
  version: "版本",
  release_id: "酒款批次",
};
type Field = keyof typeof columns;
const fields = Object.keys(columns) as Field[];
type Snapshot = {
  snapshot_version: number;
  capacity: number;
  bottles: Bottle[];
  counts: { held: number; sealed: number; occupied: number };
};
const states: Record<string, string> = {
  sealed: "未开",
  opened: "已开",
  finished: "已喝完",
};
const year = (b: Bottle) => (b.vintage === "unknown" ? "年份未知" : b.vintage);
const basicPlace = (b: Bottle) =>
  b.slot
    ? "格位 " + b.slot
    : b.state === "finished"
      ? "不再持有"
      : "柜外 · 未细分";
const cell = (b: Bottle, k: Field) =>
  k === "slot"
    ? basicPlace(b)
    : k === "state"
      ? states[b.state]
      : k === "vintage"
        ? year(b)
        : b[k];
function Drawer({
  children,
  close,
  title,
}: {
  children: ReactNode;
  close: () => void;
  title: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const el = ref.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      aria-label={title}
    >
      <div className="bar">
        <h2>{title}</h2>
        <button onClick={close}>关闭</button>
      </div>
      {children}
    </dialog>
  );
}
function Label({ b }: { b: Bottle }) {
  return (
    <div className="paper">
      <div>
        <small>PRIVATE　CELLAR</small>
        <svg
          viewBox="0 0 180 52"
          fill="none"
          stroke="currentColor"
          aria-hidden="true"
        >
          <circle cx="97" cy="15" r="10" />
          <path d="M0 34 Q34 16 90 33 T180 27 M0 41 Q50 20 120 44 M45 26 L72 10 85 22 91 18 106 28 130 9 177 32 M80 30 Q128 16 180 37" />
          {Array.from({ length: 12 }, (_, i) => (
            <path
              key={i}
              d={
                "M" +
                (6 + i * 15) +
                " 51 Q" +
                (36 + i * 10) +
                " 40 " +
                (50 + i * 6) +
                " 32"
              }
            />
          ))}
        </svg>
        <em>{year(b)}</em>
        <small>文字占位 · 暂无酒标</small>
      </div>
    </div>
  );
}
export function Collection({
  api,
  active,
  review,
}: {
  api: Call;
  active: number;
  review: (id: string) => void;
}) {
  const [data, set] = useState<Snapshot>(),
    [view, show] = useState<View>("wall"),
    [query, search] = useState(""),
    [state, filter] = useState("held"),
    [zone, locate] = useState("");
  const [selected, select] = useState<Bottle[]>([]),
    [panel, open] = useState(""),
    [note, tell] = useState(""),
    [busy, wait] = useState(false),
    [error, fail] = useState("");
  const [hidden, hide] = useState<Field[]>(["version", "release_id"]),
    [sort, order] = useState<[Field, number][]>([]),
    [page, jump] = useState(0);
  const [catalog, store] = useState<Catalog | null>(null),
    [facets, refine] = useState(empty),
    [reload, refresh] = useState(0);
  function place(b: Bottle) {
    return (
      catalog?.locations.find((x) => x.id === catalog.places[b.id])?.name ||
      basicPlace(b)
    );
  }
  const attempt = useRef<{ body: string; key: string }>();
  const saves = useRef(Promise.resolve()),
    initialized = useRef(false);
  useEffect(() => {
    if (!active) {
      set(undefined);
      return;
    }
    let current = true;
    set(undefined);
    tell("");
    open("");
    fail("");
    async function load() {
      try {
        const next = await api<Snapshot>("inventory");
        const c = await api<Catalog | null>("owner/catalog");
        if (!current) return;
        if (c && c.snapshot_version !== next.snapshot_version)
          throw Error("STALE_VERSION");
        store(c);
        if (!initialized.current) {
          const pref = await api<View>("owner/view");
          if (!current) return;
          show(pref);
          initialized.current = true;
        }
        if (!current) return;
        const versions = new Map(next.bottles.map((b) => [b.id, b.version]));
        const valid = selected.filter((b) => versions.get(b.id) === b.version);
        if (valid.length !== selected.length)
          tell(
            "已移除 " +
              (selected.length - valid.length) +
              " 个失效选择，酒瓶已变更或不存在。",
          );
        select(valid);
        set(next);
      } catch (e) {
        if (current) tell(message(e));
      }
    }
    load();
    return () => {
      current = false;
    };
  }, [active, reload]);
  if (!data) return <p role="status">{note || "正在核对库存…"}</p>;
  const { capacity, bottles, counts, snapshot_version } = data;
  const slots = new Map(bottles.filter((b) => b.slot).map((b) => [b.slot, b]));
  const chosen = new Set(selected.map((b) => b.id));
  const rows = bottles.filter(
    (b) =>
      (!catalog || match(catalog, b, facets)) &&
      (!state ||
        (state === "held" ? b.state !== "finished" : state === b.state)) &&
      (!zone ||
        (zone === "in"
          ? b.slot !== null
          : !b.slot && b.state !== "finished")) &&
      [b.wine, b.id, b.release_id, year(b), place(b)].some((x) =>
        x.toLowerCase().includes(query.trim().toLowerCase()),
      ),
  );
  rows.sort((a, b) => {
    for (const [k, d] of sort) {
      const n = String(a[k] ?? "").localeCompare(String(b[k] ?? ""), "zh", {
        numeric: true,
      });
      if (n) return d * n;
    }
    const group = catalog?.lists.find((x) => x.id === facets.list);
    if (group) return group.ids.indexOf(a.id) - group.ids.indexOf(b.id);
    return a.id.localeCompare(b.id);
  });
  const groups = new Map<string, Bottle[]>();
  for (const b of rows) {
    if (!groups.has(b.release_id)) groups.set(b.release_id, []);
    groups.get(b.release_id)!.push(b);
  }
  const start = page * 48,
    end = Math.min(start + 48, capacity);
  const visible = new Set(
    rows
      .filter(
        (b) =>
          view !== "rack" ||
          (!b.slot ? b.state !== "finished" : b.slot > start && b.slot <= end),
      )
      .map((b) => b.id),
  );
  const bottle = bottles.find((b) => b.id === panel);
  function change(v: View) {
    show(v);
    saves.current = saves.current
      .then(async () => {
        await api("owner/view", { view: v });
      })
      .catch(() => tell("视图偏好未保存。"));
  }
  function clear() {
    refine(empty);
    search("");
    filter("");
    locate("");
  }
  function sortBy(k: Field) {
    const dir = sort.find(([key]) => key === k)?.[1];
    order(
      dir === -1
        ? sort.filter(([key]) => key !== k)
        : dir
          ? sort.map(([key, d]) => [key, key === k ? -1 : d])
          : [...sort, [k, 1]],
    );
  }
  function checkbox(b: Bottle) {
    return (
      <input
        type="checkbox"
        aria-label={"选择 " + b.id}
        checked={chosen.has(b.id)}
        onChange={(e) =>
          select(
            e.target.checked
              ? [...selected, b]
              : selected.filter((x) => x.id !== b.id),
          )
        }
      />
    );
  }
  function line(b: Bottle) {
    return (
      <div key={b.id} className="single">
        {checkbox(b)}
        <button onClick={() => open(b.id)}>
          {place(b)} · {states[b.state]}　<bdi>{b.id.slice(0, 8)}</bdi> ›
        </button>
      </div>
    );
  }
  async function preview(command: object) {
    wait(true);
    fail("");
    const body = JSON.stringify({ snapshot_version, command });
    if (attempt.current?.body !== body)
      attempt.current = { body, key: crypto.randomUUID() };
    const key = attempt.current.key;
    try {
      const p = await api<{ preview_id: string }>("owner/proposals", {
        snapshot_version,
        command: { ...command, idempotency_key: key },
      });
      open("");
      attempt.current = undefined;
      review(p.preview_id);
    } catch (e) {
      if (e instanceof TypeError) {
        try {
          const q = await api<{
            items: { idempotency_key: string; preview_id: string }[];
          }>("owner/approvals");
          const found = q.items.find((i) => i.idempotency_key === key);
          if (found) {
            attempt.current = undefined;
            open("");
            review(found.preview_id);
            return;
          }
        } catch {}
        fail("提案响应丢失，请先核对待审批和执行记录。业务键 " + key);
      } else fail(message(e));
    } finally {
      wait(false);
    }
  }
  const close = () => {
    if (!busy) {
      open("");
      fail("");
    }
  };
  const target = { bottle_id: bottle?.id, expected_version: bottle?.version };
  return (
    <div className="collection">
      <div className="bar summary">
        <span id="totals">
          持有 {counts.held}　未开 {counts.sealed}　占位 {counts.occupied} /{" "}
          {capacity}
        </span>
        <small>快照 {snapshot_version}</small>
        <button onClick={() => open("settings")}>显示设置</button>
        <button
          className="primary"
          id="receive"
          onClick={() => open("receive")}
        >
          ＋ 收货入柜
        </button>
      </div>
      <div className="bar tools">
        <div className="switch">
          {(Object.keys(views) as View[]).map((v) => (
            <button
              key={v}
              id={v}
              aria-pressed={view === v}
              onClick={() => change(v)}
            >
              {views[v]}
            </button>
          ))}
        </div>
        <input
          type="search"
          id="search"
          aria-label="搜索库存"
          placeholder="搜索酒款、年份、瓶号或格位"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
        <select
          aria-label="状态"
          value={state}
          onChange={(e) => filter(e.target.value)}
        >
          <option value="held">持有中</option>
          <option value="">全部状态</option>
          {Object.entries(states).map(([v, s]) => (
            <option key={v} value={v}>
              {s}
            </option>
          ))}
        </select>
        <select
          aria-label="位置"
          value={zone}
          onChange={(e) => locate(e.target.value)}
        >
          <option value="">全部位置</option>
          <option value="in">柜内</option>
          <option value="out">柜外</option>
        </select>
        {catalog?.tastings && (
          <button onClick={() => open("journal")}>品鉴手记</button>
        )}
        <button onClick={clear}>清除筛选</button>
      </div>
      {catalog ? (
        <FiltersBar
          c={catalog}
          f={facets}
          set={(f) => {
            if (f.list !== facets.list) {
              filter("");
              order([]);
            }
            refine(f);
          }}
          manage={() => open("manage")}
          all={bottles}
          choose={select}
        />
      ) : (
        <p>当前为 v1，请停服备份并升级后管理收藏。</p>
      )}
      <div className="bar selection">
        <small>
          匹配 {groups.size} 款 · {rows.length} 瓶
        </small>
        {!!selected.length && (
          <>
            <button id="selection" onClick={() => open("list")}>
              核对已选 {selected.length} · 隐藏{" "}
              {selected.filter((b) => !visible.has(b.id)).length}
            </button>
            <button onClick={() => select([])}>取消选择</button>
          </>
        )}
      </div>
      <p role="status">{note}</p>
      {!rows.length && (
        <section className="empty">
          <h2>{!bottles.length ? "还没有藏酒" : "没有匹配的酒瓶"}</h2>
          {!bottles.length ? (
            "从收货入柜开始，确认前不会写入库存。"
          ) : (
            <button onClick={clear}>查看全部库存</button>
          )}
        </section>
      )}
      {view === "wall" && (
        <div className="gallery">
          {[...groups].map(([id, list]) => {
            const b = list[0],
              sealed = list.filter((x) => x.state === "sealed").length,
              opened = list.filter((x) => x.state === "opened").length;
            return (
              <article key={id}>
                <Photo api={api} asset={cover(catalog, b)}>
                  <Label b={b} />
                </Photo>
                {catalog?.metadata[b.release_id] && (
                  <small>
                    {[
                      catalog.metadata[b.release_id].producer,
                      catalog.metadata[b.release_id].region,
                      catalog.metadata[b.release_id].color,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </small>
                )}
                <h2>
                  <bdi>{b.wine}</bdi>
                </h2>
                <p>
                  持有 {sealed + opened}　未开 {sealed}　已开 {opened}
                </p>
                {list.map(line)}
              </article>
            );
          })}
        </div>
      )}

      {view === "table" && (
        <>
          <small>依次点击列名可多列排序，重复点击切换降序或移除。</small>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>
                    <input
                      type="checkbox"
                      aria-label="全选匹配项"
                      checked={
                        !!rows.length && rows.every((b) => chosen.has(b.id))
                      }
                      onChange={(e) =>
                        select([
                          ...selected.filter((b) => !visible.has(b.id)),
                          ...(e.target.checked ? rows : []),
                        ])
                      }
                    />
                  </th>
                  {fields
                    .filter((k) => !hidden.includes(k))
                    .map((k) => {
                      const i = sort.findIndex(([key]) => key === k);
                      return (
                        <th scope="col" key={k}>
                          <button onClick={() => sortBy(k)}>
                            {columns[k]}{" "}
                            {i >= 0 && (sort[i][1] > 0 ? "↑" : "↓") + (i + 1)}
                          </button>
                        </th>
                      );
                    })}
                </tr>
              </thead>
              <tbody>
                {rows.map((b) => (
                  <tr key={b.id} className={chosen.has(b.id) ? "picked" : ""}>
                    <td>{checkbox(b)}</td>
                    {fields
                      .filter((k) => !hidden.includes(k))
                      .map((k) => (
                        <td key={k}>
                          {k === "wine" ? (
                            <button onClick={() => open(b.id)}>
                              <bdi>{b.wine}</bdi> ›
                            </button>
                          ) : k === "slot" ? (
                            place(b)
                          ) : (
                            cell(b, k)
                          )}
                        </td>
                      ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {view === "rack" && (
        <>
          <div className="bar">
            <h2>
              主柜 · {start + 1}–{end}
            </h2>
            <button disabled={!page} onClick={() => jump(page - 1)}>
              上一页
            </button>
            <button disabled={end === capacity} onClick={() => jump(page + 1)}>
              下一页
            </button>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const n = Number(new FormData(e.currentTarget).get("slot"));
                jump(Math.floor((n - 1) / 48));
                open(slots.get(n)?.id ?? "empty" + n);
              }}
            >
              <input
                name="slot"
                required
                type="number"
                min="1"
                max={capacity}
                aria-label="格号"
                placeholder="格号"
              />
              <button>定位</button>
            </form>
          </div>
          <p>
            按格号排列 · 已筛除的瓶仍占位 · 空位 {capacity - counts.occupied}
          </p>
          <div className="rack">
            {Array.from({ length: end - start }, (_, i) => {
              const n = start + i + 1,
                b = slots.get(n),
                match = b && visible.has(b.id);
              return (
                <div
                  key={n}
                  className={
                    !b
                      ? "vacant"
                      : !match
                        ? "dim"
                        : chosen.has(b.id)
                          ? "picked"
                          : "filled"
                  }
                >
                  <button
                    id={"slot" + n}
                    onClick={() => open(b?.id ?? "empty" + n)}
                  >
                    <small>
                      № {n}　{b ? states[b.state] : "空位"}
                    </small>
                    <br />
                    {b &&
                      (match ? (
                        <bdi>
                          {b.wine} · {year(b)}
                        </bdi>
                      ) : (
                        "已占 · 已筛除"
                      ))}
                  </button>
                  {b && match && checkbox(b)}
                </div>
              );
            })}
          </div>
          <h2>柜外</h2>
          {!rows.some((b) => !b.slot && b.state !== "finished") && (
            <p>无匹配的柜外藏酒</p>
          )}
          {rows
            .filter((b) => !b.slot && b.state !== "finished")
            .map((b) => (
              <div key={b.id}>
                <bdi>
                  {b.wine} · {year(b)}
                </bdi>
                {line(b)}
              </div>
            ))}
          <p>已喝完的瓶不再占位，可在表格查看。</p>
        </>
      )}
      {panel && (
        <Drawer
          close={close}
          title={
            panel === "journal"
              ? "品鉴手记"
              : panel === "manage"
                ? "管理收藏"
                : panel.startsWith("edit:")
                  ? "酒款与实瓶"
                  : bottle
                    ? "单瓶详情"
                    : panel === "settings"
                      ? "显示设置"
                      : panel === "list"
                        ? "完整选择清单"
                        : panel.startsWith("empty")
                          ? "空位 " + panel.slice(5)
                          : "收货入柜"
          }
        >
          {catalog?.tastings && panel === "journal" ? (
            <Journal
              api={api}
              c={catalog}
              all={bottles}
              selected={selected}
              done={() => {
                open("");
                refresh((x) => x + 1);
              }}
            />
          ) : catalog && (panel === "manage" || panel.startsWith("edit:")) ? (
            <Editor
              api={api}
              c={catalog}
              all={bottles}
              selected={selected}
              b={bottles.find((x) => x.id === panel.slice(5))}
              done={() => {
                open("");
                refine(empty);
                refresh((x) => x + 1);
              }}
            />
          ) : panel === "settings" ? (
            <>
              <p>表格可见列 · 当前会话</p>
              {fields.map((k) => (
                <label key={k}>
                  <input
                    type="checkbox"
                    checked={!hidden.includes(k)}
                    disabled={k === "wine"}
                    onChange={(e) => {
                      hide(
                        e.target.checked
                          ? hidden.filter((x) => x !== k)
                          : [...hidden, k],
                      );
                      order(sort.filter(([key]) => key !== k));
                    }}
                  />
                  {columns[k]}
                </label>
              ))}
              <p>本机自动记住上次视图，搜索和选择仅保留至退出或重载。</p>
            </>
          ) : panel === "list" ? (
            selected.map((b) => (
              <section key={b.id}>
                <bdi>
                  {b.wine} · {year(b)}
                </bdi>
                <p>
                  {b.id} · v{b.version}
                </p>
                {!visible.has(b.id) && "当前隐藏"}
                {line(b)}
              </section>
            ))
          ) : bottle ? (
            <>
              <Photo api={api} asset={cover(catalog, bottle)}>
                <Label b={bottle} />
              </Photo>
              <h2>
                <bdi>{bottle.wine}</bdi>
              </h2>
              <p>
                {states[bottle.state]} · {place(bottle)}
              </p>
              <p>
                生产者{" "}
                {catalog?.metadata[bottle.release_id]?.producer || "未知"}　产区{" "}
                {catalog?.metadata[bottle.release_id]?.region || "未知"}
              </p>
              {catalog && (
                <>
                  <p>
                    {catalog.tags
                      .filter((t) => t.ids.includes(bottle.id))
                      .map((t) => t.name)
                      .join(" · ")}
                  </p>
                  <button
                    id="editBottle"
                    onClick={() => open("edit:" + bottle.id)}
                  >
                    酒款档案 · 酒标 · 位置
                  </button>
                </>
              )}
              <p>
                酒瓶 ID　{bottle.id} · v{bottle.version}
              </p>
              <p>酒款批次　{bottle.release_id}</p>
              {bottle.slot && (
                <button
                  onClick={() => {
                    clear();
                    jump(Math.floor((bottle.slot! - 1) / 48));
                    if (!chosen.has(bottle.id)) select([...selected, bottle]);
                    change("rack");
                    close();
                    requestAnimationFrame(() =>
                      document.getElementById("slot" + bottle.slot)?.focus(),
                    );
                  }}
                >
                  在柜位图定位
                </button>
              )}
              {bottle.state !== "finished" && (
                <fieldset disabled={busy}>
                  {bottle.state === "sealed" ? (
                    <button
                      id="open"
                      onClick={() => preview({ ...target, action: "open" })}
                    >
                      预览开瓶
                    </button>
                  ) : (
                    <button
                      id="finish"
                      onClick={() => preview({ ...target, action: "finish" })}
                    >
                      预览喝完
                    </button>
                  )}
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      preview({
                        ...target,
                        action: "move",
                        destination: new FormData(e.currentTarget).get(
                          "destination",
                        ),
                      });
                    }}
                  >
                    <label>
                      目标格位
                      <input
                        required
                        type="number"
                        min="1"
                        max={capacity}
                        name="destination"
                      />
                    </label>
                    <button>预览移动</button>
                  </form>
                  {bottle.slot && (
                    <button
                      id="outside"
                      onClick={() =>
                        preview({
                          ...target,
                          action: "move",
                          destination: "outside",
                        })
                      }
                    >
                      预览移至柜外
                    </button>
                  )}
                </fieldset>
              )}
            </>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                preview({
                  action: "receive",
                  wine: String(f.get("wine")).trim(),
                  vintage: f.get("vintage"),
                  slots: String(f.get("slots"))
                    .trim()
                    .split(/[,，\s]+/)
                    .map(Number),
                });
              }}
            >
              <fieldset disabled={busy}>
                <label>
                  酒款名称
                  <input name="wine" required maxLength={200} />
                </label>
                <label>
                  年份 · 四位数、NV 或 unknown
                  <input
                    name="vintage"
                    required
                    defaultValue="unknown"
                    pattern="NV|unknown|[1-9][0-9]{3}"
                  />
                </label>
                <label>
                  格号 · 多瓶用逗号分隔
                  <input
                    required
                    name="slots"
                    defaultValue={
                      panel.startsWith("empty") ? panel.slice(5) : ""
                    }
                    pattern="[0-9,， ]+"
                  />
                </label>
                <button className="primary">预览收货</button>
              </fieldset>
            </form>
          )}
          <p role="alert">{error}</p>
          {error && attempt.current && (
            <div className="bar">
              <button
                onClick={() => {
                  open("");
                  review("");
                }}
              >
                查看待审批
              </button>
              <button
                onClick={() => {
                  attempt.current = undefined;
                  fail("");
                }}
              >
                放弃原键，重新生成
              </button>
            </div>
          )}
        </Drawer>
      )}
    </div>
  );
}
