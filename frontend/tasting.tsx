import { useState, useRef } from "react";
import { Bottle, Call, message } from "./src";
import type { Catalog } from "./catalog";

type Entry = {
  id: string | null;
  bottle: string;
  fields: Record<string, string>;
  photo: string | null;
  stock: string;
};
export type Session = {
  id: string | null;
  title: string;
  day: string;
  entries: Entry[];
};
const quick = {
  notes: "品鉴笔记",
  preference: "喜好",
  repurchase: "复购意愿",
  pairing: "配餐",
};
const pro = {
  context: "场合",
  temperature: "温度",
  appearance: "外观",
  color: "颜色",
  clarity: "澄清度",
  intensity: "浓度",
  aromas: "香气",
  development: "发展程度",
  sweetness: "甜度",
  acidity: "酸度",
  tannin: "单宁",
  alcohol: "酒精感",
  body: "酒体",
  flavor: "风味",
  finish: "余味",
  score: "评分（0–100）",
};
const names: Record<string, string> = { ...quick, ...pro, condition: "瓶况" };
const stock: Record<string, string> = {
  none: "仅记录",
  open: "同时开瓶",
  finish: "同时喝完",
};
const entry = (bottle: string): Entry => ({
  id: null,
  bottle,
  fields: {},
  photo: null,
  stock: "none",
});
function today() {
  const d = new Date();
  return new Date(d.getTime() - 60000 * d.getTimezoneOffset())
    .toISOString()
    .slice(0, 10);
}
type Preview = { id: string; digest: string; versions: Record<string, number> };
export function Journal({
  api,
  c,
  all,
  selected,
  done,
}: {
  api: Call;
  c: Catalog;
  all: Bottle[];
  selected: Bottle[];
  done: () => void;
}) {
  const [draft, set] = useState<Session>(),
    [filter, choose] = useState(""),
    [preview, stage] = useState<Preview>(),
    [remove, deleting] = useState(false),
    [busy, wait] = useState(false),
    [error, fail] = useState(""),
    [photos, show] = useState<Record<string, string>>({});
  const attempt = useRef<{ body: string; key: string }>();
  const byId = new Map(all.map((b) => [b.id, b]));
  const describe = (id: string) => {
    const b = byId.get(id)!;
    return b.wine + " · " + b.vintage + " · " + id.slice(0, 8);
  };
  const options = all.map((b) => (
    <option key={b.id} value={b.id}>
      {describe(b.id)}
    </option>
  ));
  const sessions = c.tastings!.filter(
    (t) => !filter || t.entries.some((e) => e.bottle === filter),
  );
  const preferences = sessions
    .flatMap((t) => t.entries)
    .filter(
      (e) =>
        (!filter || e.bottle === filter) &&
        e.fields.condition !== "abnormal" &&
        e.fields.preference,
    )
    .map((e) => e.fields.preference);
  function update(i: number, changes: Partial<Entry>) {
    if (draft)
      set({
        ...draft,
        entries: draft.entries.map((e, k) =>
          i === k ? { ...e, ...changes } : e,
        ),
      });
  }
  function field(e: Entry, i: number, k: string, v: string) {
    const fields = { ...e.fields };
    if (v.trim()) fields[k] = v;
    else delete fields[k];
    update(i, { fields });
  }
  async function submit(action: "preview" | "approve" | "reject", del = false) {
    wait(true);
    fail("");
    try {
      if (action === "preview" && draft) {
        const payload = {
          action: del ? "tasting_delete" : "tasting",

          ...(del
            ? { id: draft.id }
            : {
                id: draft.id,
                title: draft.title,
                day: draft.day,
                entries: draft.entries,
              }),
        };
        const body = JSON.stringify(payload);
        if (attempt.current?.body !== body)
          attempt.current = { body, key: crypto.randomUUID() };
        const command = { ...payload, request_key: attempt.current.key };
        const p = await api<Preview | { id: string; revision: number }>(
          "owner/catalog/preview",
          {
            revision: c.revision,
            snapshot_version: c.snapshot_version,
            command,
          },
        );
        if ("revision" in p) return done();
        deleting(del);
        stage(p);
      } else if (preview) {
        await api("owner/catalog/" + action, {
          id: preview.id,
          digest: preview.digest,
        });
        if (action === "approve") done();
        else stage(undefined);
      }
    } catch (err) {
      fail(message(err) + " 请检查每条观察的内容、图片大小和版本。");
    } finally {
      wait(false);
    }
  }
  const summary = (t: Session) => (
    <div className="compare">
      {t.entries.map((e, i) => (
        <section key={i}>
          <strong>{describe(e.bottle)}</strong>
          {Object.entries(e.fields).map(([k, v]) => (
            <p key={k}>
              {names[k]} ·{" "}
              {k === "condition" ? (v === "normal" ? "正常" : "异常") : v}
            </p>
          ))}
          {e.photo === "keep" && e.id ? (
            photos[e.id] ? (
              <img alt="品鉴照片" src={photos[e.id]} />
            ) : (
              <button
                onClick={async () => {
                  try {
                    const url = await api<string>(
                      "owner/catalog/photo/" + e.id,
                    );
                    show((old) => ({ ...old, [e.id!]: url }));
                  } catch (err) {
                    fail(message(err));
                  }
                }}
              >
                查看照片
              </button>
            )
          ) : e.photo ? (
            <img
              alt="待保存照片"
              src={
                "data:image/" +
                (e.photo.startsWith("iVB")
                  ? "png"
                  : e.photo.startsWith("Ukl")
                    ? "webp"
                    : "jpeg") +
                ";base64," +
                e.photo
              }
            />
          ) : null}
          {preview && !remove && <b>{stock[e.stock]}</b>}
        </section>
      ))}
    </div>
  );
  const original = c.tastings!.find((s) => s.id === draft?.id);
  return (
    <div className="journal">
      {error && <p role="alert">{error}</p>}
      {!draft ? (
        <>
          <label>
            逐瓶时间线
            <select value={filter} onChange={(ev) => choose(ev.target.value)}>
              <option value="">全部酒瓶</option>
              {options}
            </select>
          </label>
          <p>
            {sessions.length} 场 · 喜好记录 {preferences.length}{" "}
            条（排除异常瓶）
          </p>
          <button
            disabled={!all.length}
            onClick={() =>
              set({
                id: null,
                title: "",
                day: today(),
                entries: (filter
                  ? [filter]
                  : selected.length
                    ? selected.map((b) => b.id)
                    : [all[0].id]
                ).map(entry),
              })
            }
          >
            新建品鉴
          </button>
          {sessions.map((t) => (
            <article key={t.id}>
              <h3>
                {t.title || "私人品鉴"} · {t.day}
              </h3>
              {summary(t)}
              <button onClick={() => set(t)}>编辑场次</button>
            </article>
          ))}
        </>
      ) : preview ? (
        <fieldset disabled={busy}>
          <h3>
            {remove ? "删除整场品鉴及照片，库存不变" : "核对品鉴和库存变更"}
          </h3>
          {original && (
            <>
              <strong>
                原记录 · {original.day} {original.title}
              </strong>
              {summary(original)}
            </>
          )}
          {!remove && (
            <>
              <strong>
                保存后 · {draft.day} {draft.title}
              </strong>
              {summary(draft)}
            </>
          )}
          {Object.entries(preview.versions).map(([id, v]) => (
            <small key={id}>
              {id} · v{v}
            </small>
          ))}
          <small>操作 ID · {preview.id}</small>
          <button onClick={() => submit("approve")}>
            确认{remove ? "删除" : "保存"}
          </button>
          <button onClick={() => submit("reject")}>拒绝并返回</button>
        </fieldset>
      ) : (
        <fieldset disabled={busy}>
          <label>
            品鉴日期
            <input
              type="date"
              value={draft.day}
              onChange={(e) => set({ ...draft, day: e.target.value })}
            />
          </label>
          <label>
            场次名称
            <input
              value={draft.title}
              maxLength={200}
              onChange={(e) => set({ ...draft, title: e.target.value })}
            />
          </label>
          {draft.entries.map((e, i) => {
            const input = (k: string) => (
              <label key={k}>
                {names[k]}
                {k === "notes" ? (
                  <textarea
                    rows={4}
                    value={e.fields[k] || ""}
                    maxLength={5000}
                    onChange={(ev) => field(e, i, k, ev.target.value)}
                  />
                ) : (
                  <input
                    maxLength={200}
                    value={e.fields[k] || ""}
                    onChange={(ev) => field(e, i, k, ev.target.value)}
                  />
                )}
              </label>
            );
            const b = byId.get(e.bottle)!;
            return (
              <article key={e.id || i}>
                <h3>观察 {i + 1}</h3>
                <label>
                  酒瓶
                  <select
                    disabled={!!e.id}
                    value={e.bottle}
                    onChange={(ev) =>
                      update(i, { bottle: ev.target.value, stock: "none" })
                    }
                  >
                    {options}
                  </select>
                </label>
                <label>
                  库存操作
                  <select
                    value={e.stock}
                    onChange={(ev) => update(i, { stock: ev.target.value })}
                  >
                    <option value="none">仅记录</option>
                    {b.state === "sealed" && (
                      <option value="open">同时开瓶</option>
                    )}
                    {b.state === "opened" && (
                      <option value="finish">同时喝完</option>
                    )}
                  </select>
                </label>
                {Object.keys(quick).map(input)}
                <label>
                  瓶况
                  <select
                    value={e.fields.condition || ""}
                    onChange={(ev) => field(e, i, "condition", ev.target.value)}
                  >
                    <option value="">未记录</option>
                    <option value="normal">正常</option>
                    <option value="abnormal">异常</option>
                  </select>
                </label>
                <details>
                  <summary>专业品鉴</summary>
                  {Object.keys(pro).map(input)}
                </details>
                <label>
                  本地照片 · 单张最多 4 MiB
                  <input
                    type="file"
                    accept="image/jpeg,image/webp,image/png"
                    onChange={(ev) => {
                      const f = ev.target.files?.[0];
                      if (!f) return;
                      ev.target.value = "";
                      if (f.size > 4194304 || !f.size)
                        return fail("图片大小不符合要求");
                      const reader = new FileReader();
                      wait(true);
                      reader.onload = () =>
                        update(i, {
                          photo: String(reader.result).split(",")[1],
                        });
                      reader.onerror = () => fail("图片读取失败");
                      reader.onloadend = () => wait(false);
                      reader.readAsDataURL(f);
                    }}
                  />
                </label>
                {e.photo && (
                  <button onClick={() => update(i, { photo: null })}>
                    移除照片
                  </button>
                )}
                {draft.entries.length > 1 && (
                  <button
                    onClick={() =>
                      set({
                        ...draft,
                        entries: draft.entries.filter((_, j) => j !== i),
                      })
                    }
                  >
                    移除此条观察
                  </button>
                )}
              </article>
            );
          })}
          <button
            disabled={draft.entries.length >= 50}
            onClick={() =>
              set({
                ...draft,
                entries: [
                  ...draft.entries,
                  entry(draft.entries.at(-1)!.bottle),
                ],
              })
            }
          >
            添加观察 · 复饮或对比
          </button>
          <button onClick={() => submit("preview")}>预览品鉴</button>
          {draft.id && (
            <button onClick={() => submit("preview", true)}>删除整场</button>
          )}
          <button
            onClick={() => {
              attempt.current = undefined;
              set(undefined);
              fail("");
            }}
          >
            放弃编辑
          </button>
        </fieldset>
      )}
    </div>
  );
}
