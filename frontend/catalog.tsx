import { useEffect, useState, ReactNode } from "react";
import { Bottle, Call, message } from "./src";
type Named = { id: string; name: string };
type Rule = [string, string, string];
type Group = Named & {
  ids: string[];
  rules?: Rule[] | null;
  description?: string;
  color?: string;
};
export type Catalog = {
  tastings?: import("./tasting").Session[];
  revision: number;
  snapshot_version: number;
  tags: Group[];
  lists: Group[];
  locations: Named[];
  places: Record<string, string>;
  metadata: Record<string, Record<string, string>>;
  links: { target: string; side: string; asset: string }[];
  recent: { id: string; revision: number; action: string }[];
};
const labels: Record<string, string> = {
  tasting: "保存品鉴",
  tasting_delete: "删除品鉴",
  producer: "生产者",
  country: "国家",
  region: "产区",
  color: "颜色",
  appellation: "法定产区",
  classification: "分级",
  vintage: "年份",
  state: "状态",
  location: "柜外位置",
  tag: "标签",
  list: "列表",
  metadata: "酒款档案",
  place: "变更位置",
  media: "酒标",
  members: "成员调整",
  delete: "删除",
  front: "正标",
  back: "背标",
  add: "添加",
  remove: "移除",
  order: "排序",
  name: "名称",
  description: "描述",
  rules: "智能条件",
  side: "类型",
  mode: "操作",
  kind: "对象",
  id: "目标",
  eq: "等于",
  contains: "包含",
  range: "范围",
  unknown: "未知",
  any: "任一",
  all: "全部",
  none: "不包含",
  sealed: "未开",
  opened: "已开",
  finished: "喝完",
  in: "柜内",
  out: "柜外",
  outside: "柜外未细分",
  wine: "酒红",
  olive: "橄榄绿",
  blue: "蓝灰",
  gold: "金色",
  amber: "琥珀",
};
const fields = [
  "producer",
  "country",
  "region",
  "color",
  "appellation",
  "classification",
];
const colors = ["红", "白", "桃红", "其他"];
const paint = ["wine", "olive", "blue", "gold", "amber"];
const operators: Record<string, string[]> = {
  vintage: ["eq", "range", "unknown"],
  producer: ["eq", "contains", "unknown"],
  region: ["eq", "contains", "unknown"],
  state: ["eq"],
  color: ["eq"],
  location: ["eq"],
  tag: ["any", "all", "none"],
};
function options(items: string[]) {
  return items.map((k) => (
    <option key={k} value={k}>
      {labels[k] || k}
    </option>
  ));
}
function names(items: Named[]) {
  return items.map((x) => (
    <option key={x.id} value={x.id}>
      {x.name}
    </option>
  ));
}
export function Photo({
  api,
  asset,
  children,
  large = false,
}: {
  api: Call;
  asset?: string;
  children?: ReactNode;
  large?: boolean;
}) {
  const [src, set] = useState("");
  const [full, zoom] = useState(false);
  useEffect(() => {
    let live = true;
    set("");
    if (asset)
      api<string>(
        "owner/catalog/" + (full ? "original" : "thumb") + "/" + asset,
      )
        .then((data) => {
          if (live) set(data);
        })
        .catch(() => {
          if (live) set("failed");
        });
    return () => {
      live = false;
    };
  }, [asset, full]);
  if (!asset) return <>{children}</>;
  if (src === "failed") return <p>图片加载失败，请刷新</p>;
  const img = src ? (
    <img className={full ? "original" : "thumb"} alt="本机酒标" src={src} />
  ) : (
    <small>读取酒标…</small>
  );
  return large ? (
    <button className="zoom" onClick={() => zoom(!full)}>
      {img}
      {full ? "缩略图" : "查看原图"}
    </button>
  ) : (
    img
  );
}
export function cover(c: Catalog | null, b: Bottle) {
  return c?.links.find((x) => x.target === b.release_id && x.side === "front")
    ?.asset;
}
export type Filters = {
  list: string;
  tags: string[];
  and: boolean;
  region: string;
  year: string;
  location: string;
};
export const empty: Filters = {
  list: "",
  tags: [],
  and: true,
  region: "",
  year: "",
  location: "",
};
export function match(c: Catalog, b: Bottle, f: Filters) {
  const ids = c.tags.filter((t) => t.ids.includes(b.id)).map((t) => t.id);
  return (
    (!f.list || c.lists.find((l) => l.id === f.list)?.ids.includes(b.id)) &&
    (!f.tags.length ||
      (f.and
        ? f.tags.every((t) => ids.includes(t))
        : f.tags.some((t) => ids.includes(t)))) &&
    (!f.region || c.metadata[b.release_id]?.region === f.region) &&
    (!f.year || b.vintage === f.year) &&
    (!f.location || c.places[b.id] === f.location)
  );
}
export function FiltersBar({
  c,
  f,
  set,
  all,
  manage,
  choose,
}: {
  c: Catalog;
  f: Filters;
  set: (v: Filters) => void;
  all: Bottle[];
  manage: () => void;
  choose: (b: Bottle[]) => void;
}) {
  const list = c.lists.find((x) => x.id === f.list);
  return (
    <>
      <div className="bar facets">
        <button id="manage" onClick={manage}>
          管理收藏
        </button>
        <select
          aria-label="筛选列表"
          value={f.list}
          onChange={(e) => set({ ...f, list: e.target.value })}
        >
          <option value="">全部列表</option>
          {c.lists.map((l) => (
            <option key={l.id} value={l.id}>
              {l.rules ? "智能" : "手动"} · {l.name} ({l.ids.length})
            </option>
          ))}
        </select>
        <select
          aria-label="筛选年份"
          value={f.year}
          onChange={(e) => set({ ...f, year: e.target.value })}
        >
          <option value="">全部年份</option>
          {options([...new Set(all.map((b) => b.vintage))])}
        </select>
        <select
          aria-label="筛选产区"
          value={f.region}
          onChange={(e) => set({ ...f, region: e.target.value })}
        >
          <option value="">全部产区</option>
          {[
            ...new Set(
              Object.values(c.metadata)
                .map((m) => m.region)
                .filter(Boolean),
            ),
          ].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
        <select
          aria-label="柜外细分"
          value={f.location}
          onChange={(e) => set({ ...f, location: e.target.value })}
        >
          <option value="">全部柜外细分</option>
          {names(c.locations)}
        </select>
        {c.tags.length > 0 && (
          <>
            <button onClick={() => set({ ...f, and: !f.and })}>
              {f.and ? "全部满足 AND" : "任一满足 OR"}
            </button>
            {c.tags.map((t) => (
              <button
                key={t.id}
                className={"chip " + t.color}
                aria-pressed={f.tags.includes(t.id)}
                onClick={() =>
                  set({
                    ...f,
                    tags: f.tags.includes(t.id)
                      ? f.tags.filter((i) => i !== t.id)
                      : [...f.tags, t.id],
                  })
                }
              >
                {t.name} · {t.ids.length}
              </button>
            ))}
          </>
        )}
      </div>
      {list && (
        <div className="bar">
          <p>
            {list.description} · 共 {list.ids.length} 瓶（含已喝完）
          </p>
          <button
            disabled={!list.ids.length}
            onClick={() => choose(all.filter((b) => list.ids.includes(b.id)))}
          >
            替换选择为列表全部成员
          </button>
        </div>
      )}
    </>
  );
}
function Rules({
  rules,
  set,
  c,
}: {
  rules: Rule[];
  set: (r: Rule[]) => void;
  c: Catalog;
}) {
  return (
    <>
      <small>同时满足以下条件 · 最多 20 条</small>
      {rules.map(([k, op, v], i) => {
        function update(rule: Rule) {
          set(rules.map((r, j) => (j === i ? rule : r)));
        }
        return (
          <div className="bar rule" key={i}>
            <select
              aria-label="字段"
              value={k}
              onChange={(e) =>
                update([e.target.value, operators[e.target.value][0], ""])
              }
            >
              {options(Object.keys(operators))}
            </select>
            <select
              aria-label="比较"
              value={op}
              onChange={(e) =>
                update([
                  k,
                  e.target.value,
                  e.target.value === "unknown" ? "unknown" : "",
                ])
              }
            >
              {options(operators[k])}
            </select>
            {op === "unknown" ? null : k === "tag" ? (
              c.tags.length ? (
                c.tags.map((t) => (
                  <label key={t.id}>
                    <input
                      type="checkbox"
                      checked={v.split(",").includes(t.id)}
                      onChange={(e) =>
                        update([
                          k,
                          op,
                          [
                            ...v.split(",").filter((x) => x && x !== t.id),
                            ...(e.target.checked ? [t.id] : []),
                          ].join(","),
                        ])
                      }
                    />
                    {t.name}
                  </label>
                ))
              ) : (
                "请先创建标签"
              )
            ) : ["color", "state", "location"].includes(k) ? (
              <select
                required
                aria-label="条件值"
                value={v}
                onChange={(e) => update([k, op, e.target.value])}
              >
                <option value="">选择值</option>
                {k === "location" ? (
                  <>
                    {options(["in", "out", "outside"])}
                    {names(c.locations)}
                  </>
                ) : (
                  options(
                    k === "state"
                      ? ["sealed", "opened", "finished"]
                      : [...colors, "unknown"],
                  )
                )}
              </select>
            ) : (
              <input
                required
                aria-label="条件值"
                value={v}
                placeholder={op === "range" ? "2010-2020" : "输入条件值"}
                onChange={(e) => update([k, op, e.target.value])}
              />
            )}
            <button
              type="button"
              disabled={rules.length === 1}
              onClick={() => set(rules.filter((_, j) => j !== i))}
            >
              移除条件
            </button>
          </div>
        );
      })}
      <button
        disabled={rules.length >= 20}
        type="button"
        onClick={() => set([...rules, ["state", "eq", "sealed"]])}
      >
        ＋ 条件
      </button>
    </>
  );
}
type Cmd = Record<string, unknown> & { action: string };
type Preview = {
  id: string;
  digest: string;
  versions: Record<string, number>;
  cmd: Cmd;
};
type Context = {
  api: Call;
  c: Catalog;
  all: Bottle[];
  selected: Bottle[];
  b?: Bottle;
  done: () => void;
};
export function Editor({ api, c, all, selected, b, done }: Context) {
  const [kind, tab] = useState(b ? "metadata" : "tag"),
    [editing, edit] = useState(""),
    [rules, setRules] = useState<Rule[]>([]),
    [pending, stage] = useState<Preview>(),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const groups =
    kind === "tag"
      ? c.tags
      : kind === "list"
        ? c.lists
        : (c.locations as Group[]);
  const old = groups.find((x) => x.id === editing);
  const meta = b && c.metadata[b.release_id];
  const lookup = (id: string) =>
    [...c.tags, ...c.lists, ...c.locations].find((x) => x.id === id)?.name ||
    labels[id] ||
    id;
  const ids = selected.map((x) => x.id);
  function reset(k: string) {
    tab(k);
    edit("");
    setRules([]);
    fail("");
  }
  async function request(cmd: Cmd) {
    wait(true);
    fail("");
    try {
      const p = await api<Preview>("owner/catalog/preview", {
        snapshot_version: c.snapshot_version,
        revision: c.revision,
        command: cmd,
      });
      stage({ ...p, cmd });
    } catch (e) {
      fail(
        e instanceof Error && e.message === "INVALID_INPUT"
          ? "检查名称、规则或图片。删除前请先移除智能条件引用，并将关联酒瓶改至其他位置或未细分。"
          : message(e),
      );
    } finally {
      wait(false);
    }
  }
  async function decide(approve: boolean) {
    if (!pending) return;
    wait(true);
    fail("");
    try {
      await api("owner/catalog/" + (approve ? "approve" : "reject"), {
        id: pending.id,
        digest: pending.digest,
      });
      stage(undefined);
      if (approve) done();
    } catch (e) {
      fail(message(e) + " 可凭操作 ID 核对最近变更。");
    } finally {
      wait(false);
    }
  }
  function members(id: string, mode: string, items = ids) {
    request({ action: "members", kind, id, ids: items, mode });
  }
  const cmd = pending?.cmd;
  function show(x: unknown): string {
    return Array.isArray(x)
      ? x.map(show).join(" · ")
      : x === null
        ? "未设置"
        : String(x).split(",").map(lookup).join("、");
  }
  return (
    <div className="editor">
      <p role="alert">{error}</p>
      <fieldset disabled={busy}>
        {pending && cmd ? (
          <>
            <h2>核对变更 · {labels[cmd.action]}</h2>
            {Object.entries(cmd)
              .filter(([k]) => !["action", "data", "ids"].includes(k))
              .map(([k, v]) => (
                <p key={k}>
                  {labels[k]}　
                  <bdi>
                    {k === "id"
                      ? lookup(String(v))
                      : k === "rules"
                        ? show(v)
                        : ["mode", "side", "kind", "location"].includes(k)
                          ? show(v)
                          : String(v ?? "未知")}
                  </bdi>
                </p>
              ))}
            {cmd.action === "media" &&
              (cmd.data ? (
                <img
                  alt="待保存图片"
                  className="thumb"
                  src={
                    "data:image/" +
                    (String(cmd.data).startsWith("iV")
                      ? "png"
                      : String(cmd.data).startsWith("/9")
                        ? "jpeg"
                        : "webp") +
                    ";base64," +
                    cmd.data
                  }
                />
              ) : (
                <p>删除此酒标引用</p>
              ))}
            {cmd.action === "place" && b && (
              <p>
                {b.slot
                  ? "释放格位 " + b.slot
                  : lookup(c.places[b.id] || "outside")}{" "}
                → {lookup(String(cmd.location || "outside"))} · 持有及未开不变
              </p>
            )}
            <p>影响 {Object.keys(pending.versions).length} 瓶 · 含隐藏项</p>
            {Object.entries(pending.versions).map(([id, v]) => {
              const item = all.find((x) => x.id === id)!;
              return (
                <div key={id}>
                  <bdi>
                    {item.wine} · {item.vintage}
                  </bdi>{" "}
                  · {labels[item.state]}
                  <br />
                  <code>
                    {id} · v{v}
                  </code>
                </div>
              );
            })}
            <small>操作 ID　{pending.id} · 五分钟有效</small>
            <button
              id="confirmCatalog"
              className="primary"
              onClick={() => decide(true)}
            >
              确认变更
            </button>
            <button onClick={() => decide(false)}>拒绝变更</button>
          </>
        ) : (
          <>
            <div className="bar">
              {(b
                ? [
                    "metadata",
                    "media",
                    ...(b.state === "finished" ? [] : ["place"]),
                  ]
                : ["tag", "list", "location", "recent"]
              ).map((k) => (
                <button
                  key={k}
                  aria-pressed={kind === k}
                  onClick={() => reset(k)}
                >
                  {labels[k] || "最近变更"}
                </button>
              ))}
            </div>
            <div key={kind + editing}>
              {b ? (
                <>
                  <h2>
                    {b.wine} · {b.vintage}
                  </h2>
                  <small>{b.id}</small>
                  {kind === "metadata" ? (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        const f = new FormData(e.currentTarget);
                        request({
                          action: kind,
                          id: b.release_id,
                          ...Object.fromEntries(
                            fields.map((k) => [
                              k,
                              String(f.get(k)).trim() || null,
                            ]),
                          ),
                        });
                      }}
                    >
                      <p>同款同年份共享 · 留空保持未知</p>
                      {fields.map((k) => (
                        <label key={k}>
                          {labels[k]}
                          {k === "color" ? (
                            <select name={k} defaultValue={meta?.[k] || ""}>
                              <option value="">未知</option>
                              {options(colors)}
                            </select>
                          ) : (
                            <input
                              name={k}
                              maxLength={200}
                              defaultValue={meta?.[k] || ""}
                            />
                          )}
                        </label>
                      ))}
                      <button>预览档案</button>
                    </form>
                  ) : kind === "place" ? (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        request({
                          action: kind,
                          id: b.id,
                          location:
                            new FormData(e.currentTarget).get("location") ||
                            null,
                        });
                      }}
                    >
                      <label>
                        移至
                        <select
                          name="location"
                          defaultValue={c.places[b.id] || ""}
                        >
                          <option value="">柜外未细分</option>
                          {names(c.locations)}
                        </select>
                      </label>
                      <button>预览位置</button>
                    </form>
                  ) : (
                    <>
                      <p>
                        本机 JPEG、PNG 或 WebP · 最大 4 MiB、1600
                        万像素。原图可能含定位信息。
                      </p>
                      {[b.release_id, b.id].map((id) =>
                        ["front", "back"].map((side) => {
                          const asset = c.links.find(
                            (x) => x.target === id && x.side === side,
                          )?.asset;
                          const base = { action: "media", id, side };
                          return (
                            <section key={id + side}>
                              <h3>
                                {id === b.id ? "单瓶" : "同款共享"} ·{" "}
                                {labels[side]}
                              </h3>
                              <Photo api={api} asset={asset} large>
                                <small>暂无图片</small>
                              </Photo>
                              <label>
                                {asset ? "替换" : "添加"}
                                <input
                                  type="file"
                                  accept="image/png,image/jpeg,image/webp"
                                  onChange={(e) => {
                                    const file = e.target.files?.[0];
                                    e.target.value = "";
                                    if (!file) return;
                                    if (file.size > 4194304)
                                      return fail("文件过大");
                                    const reader = new FileReader();
                                    reader.onload = () =>
                                      request({
                                        ...base,
                                        data: String(reader.result).split(
                                          ",",
                                        )[1],
                                      });
                                    reader.onerror = () => fail("读取失败");
                                    reader.readAsDataURL(file);
                                  }}
                                />
                              </label>
                              {asset && (
                                <button
                                  onClick={() =>
                                    request({ ...base, data: null })
                                  }
                                >
                                  删除图片
                                </button>
                              )}
                            </section>
                          );
                        }),
                      )}
                    </>
                  )}
                </>
              ) : kind === "recent" ? (
                <>
                  {!c.recent.length && "暂无变更"}
                  {c.recent.map((x) => (
                    <p key={x.id}>
                      v{x.revision} · {labels[x.action]}
                      <br />
                      {x.id}
                    </p>
                  ))}
                </>
              ) : (
                <>
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      const f = new FormData(e.currentTarget);
                      request({
                        action: kind,
                        ...(editing ? { id: editing } : {}),
                        ...Object.fromEntries(f),
                        ...(kind === "list"
                          ? { rules: rules.length ? rules : null }
                          : {}),
                      });
                    }}
                  >
                    <label>
                      {editing ? "编辑" : "新建"}
                      {labels[kind]}
                      <input
                        required
                        name="name"
                        maxLength={200}
                        defaultValue={old?.name}
                      />
                    </label>
                    {kind === "tag" && (
                      <label>
                        颜色
                        <select name="color" defaultValue={old?.color}>
                          {options(paint)}
                        </select>
                      </label>
                    )}
                    {kind === "list" && (
                      <>
                        <label>
                          描述
                          <input
                            name="description"
                            maxLength={200}
                            defaultValue={old?.description}
                          />
                        </label>
                        {!editing && (
                          <label>
                            <input
                              type="checkbox"
                              checked={!!rules.length}
                              onChange={(e) =>
                                setRules(
                                  e.target.checked
                                    ? [["state", "eq", "sealed"]]
                                    : [],
                                )
                              }
                            />
                            智能列表
                          </label>
                        )}
                        {!!rules.length && (
                          <Rules rules={rules} set={setRules} c={c} />
                        )}
                      </>
                    )}
                    <button>预览保存</button>
                    {editing && (
                      <button type="button" onClick={() => reset(kind)}>
                        取消编辑
                      </button>
                    )}
                  </form>
                  <p>已选 {ids.length} 瓶 · 包含隐藏项</p>
                  {!groups.length && <p>暂无{labels[kind]}</p>}
                  {groups.map((g) => (
                    <section key={g.id}>
                      <h3 className={g.color}>
                        <bdi>{g.name}</bdi> ·{" "}
                        {g.ids?.length ??
                          Object.values(c.places).filter((x) => x === g.id)
                            .length}{" "}
                        瓶
                      </h3>
                      {g.description && <p>{g.description}</p>}
                      {g.rules && <p>智能 · {show(g.rules)}</p>}
                      <div className="bar">
                        {!["fridge", "table", "temporary", "unknown"].includes(
                          g.id,
                        ) && (
                          <>
                            <button
                              onClick={() => {
                                edit(g.id);
                                setRules(g.rules || []);
                                document
                                  .querySelector<HTMLInputElement>(
                                    "dialog input[name=name]",
                                  )
                                  ?.focus();
                              }}
                            >
                              编辑
                            </button>
                            <button
                              onClick={() =>
                                request({ action: "delete", kind, id: g.id })
                              }
                            >
                              删除
                            </button>
                          </>
                        )}
                        {g.ids && !g.rules && (
                          <>
                            <button
                              disabled={!ids.length}
                              onClick={() => members(g.id, "add")}
                            >
                              添加已选
                            </button>
                            <button
                              disabled={!ids.length}
                              onClick={() => members(g.id, "remove")}
                            >
                              移除已选
                            </button>
                          </>
                        )}
                      </div>
                      {kind === "list" &&
                        g.ids.map((id, i) => {
                          const x = all.find((a) => a.id === id);
                          return (
                            <p key={id}>
                              {i + 1}.{" "}
                              {x
                                ? x.wine +
                                  " · " +
                                  labels[x.state] +
                                  " · " +
                                  id.slice(0, 8)
                                : "成员失效"}{" "}
                              {!g.rules && i > 0 && (
                                <button
                                  onClick={() => {
                                    const a = [...g.ids];
                                    a.splice(i, 1);
                                    a.splice(i - 1, 0, id);
                                    members(g.id, "order", a);
                                  }}
                                >
                                  上移
                                </button>
                              )}
                            </p>
                          );
                        })}
                    </section>
                  ))}
                </>
              )}
            </div>
          </>
        )}
      </fieldset>
    </div>
  );
}
