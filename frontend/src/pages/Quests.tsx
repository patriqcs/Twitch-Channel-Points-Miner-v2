import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api, type QuestCampaign, type QuestCollection, type QuestConfig, type QuestGroup, type QuestRewardType,
  type QuestLine, type QuestStatus, type QuestStreak, type QuestSubAdvice,
} from "@/lib/api";
import { Button, Card, Input, Textarea } from "@/components/ui";
import { cn } from "@/lib/utils";

const TYPE_LABEL: Record<QuestRewardType, string> = {
  badge: "Abzeichen", emote: "Emotes", chest: "Truhen", code: "Codes", item: "Spielgegenstände", other: "Sonstiges",
};
const TYPE_TONE: Record<QuestRewardType, string> = {
  badge: "bg-violet-500/15 text-violet-300", emote: "bg-amber-500/15 text-amber-300",
  chest: "bg-sky-500/15 text-sky-300", code: "bg-teal-500/15 text-teal-300",
  item: "bg-zinc-700/60 text-zinc-300", other: "bg-zinc-700/60 text-zinc-300",
};
const FILTER_TYPES: QuestRewardType[] = ["badge", "emote", "chest", "code", "item"];
const AUTO_TYPES: QuestRewardType[] = ["badge", "emote", "chest", "code", "item"];
const TABS = [
  { key: "campaigns", label: "Kampagnen" },
  { key: "plan", label: "Zeitplan" },
  { key: "collection", label: "Sammlung" },
  { key: "streaks", label: "Streaks" },
  { key: "settings", label: "Einstellungen" },
] as const;
type Tab = (typeof TABS)[number]["key"];

type Bucket = QuestCampaign["bucket"];
const SECTIONS: { key: Bucket; title: string; hint: string; open: boolean }[] = [
  { key: "running", title: "Läuft gerade", hint: "", open: true },
  { key: "active", title: "Wird gefarmt", hint: "freigegeben, das Modul arbeitet sie nach Frist ab", open: true },
  { key: "available", title: "Verfügbar", hint: "nicht freigegeben – Haken setzen, dann farmt das Modul", open: true },
  { key: "blocked", title: "Gesperrt / braucht dich", hint: "Vorstufe fehlt oder nicht automatisch machbar", open: true },
  { key: "subs", title: "Nur mit Sub", hint: "Rest der Kampagne verlangt neue oder verschenkte Subs", open: false },
  { key: "done", title: "Fertig", hint: "", open: false },
  { key: "upcoming", title: "Angekündigt", hint: "", open: false },
  { key: "items", title: "Spielgegenstände", hint: "brauchen ein verknüpftes Spielkonto, werden nicht gefarmt", open: false },
];

const WHY: Record<string, string> = {
  hand: "von Hand", spiel: "Spiel-Dauerfreigabe", begonnen: "schon begonnen", auto: "automatisch",
};

function fmtTime(iso: string | null | undefined) {
  if (!iso) return "–";
  const d = new Date(iso);
  return d.toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function fmtIn(iso: string | null | undefined, now: number) {
  if (!iso) return "";
  const diff = Math.max(0, (new Date(iso).getTime() - now) / 1000);
  const d = Math.floor(diff / 86400);
  const h = Math.floor((diff % 86400) / 3600);
  const m = Math.floor((diff % 3600) / 60);
  if (d > 0) return `in ${d} T ${h} h`;
  return h > 0 ? `in ${h} h ${m} min` : `in ${m} min`;
}

function groupStatus(g: QuestGroup, now: number): { label: string; tone: string; icon: string } {
  const p = g.progress;
  switch (g.state) {
    case "done": return { label: "im Besitz", tone: "text-emerald-400", icon: "✅" };
    case "running": return { label: "läuft gerade", tone: "text-sky-400", icon: "👀" };
    case "waiting":
      if (p?.blocked_until) return { label: `pausiert, weiter ${fmtIn(p.blocked_until, now)}`, tone: "text-amber-400", icon: "⏸" };
      return { label: `heute voll, weiter ${fmtIn(p?.ready_at, now)}`, tone: "text-amber-300", icon: "🌙" };
    case "ready":
      if (p?.queued) return { label: "kommt nach dem laufenden dran", tone: "text-zinc-400", icon: "⏭" };
      if (p?.selected) return { label: "ausgewählt", tone: "text-sky-300", icon: "🎯" };
      if (!g.checked) return { label: "Stand wird geprüft", tone: "text-zinc-400", icon: "…" };
      return { label: "bereit", tone: "text-zinc-300", icon: "▶" };
    case "locked": return { label: "gesperrt", tone: "text-zinc-500", icon: "🔒" };
    case "sub": return { label: "nur mit Sub", tone: "text-zinc-500", icon: "💳" };
    case "item": return { label: "Spielkonto nötig", tone: "text-zinc-500", icon: "🎮" };
    default: return { label: "nicht automatisch", tone: "text-zinc-500", icon: "✋" };
  }
}

// Warum eine Gruppe nicht läuft – im Klartext, mit Herkunft der fehlenden Vorstufe.
function lockReason(g: QuestGroup): string | null {
  if (g.state === "sub") return `Verlangt ${g.requirement}. Das Modul kauft nie Subs.`;
  if (g.state === "item") {
    const known = g.rewards.some((r) => r.connected === false);
    return known
      ? "Spielkonto ist nicht verknüpft. Nach dem Verknüpfen kann das Modul die Kampagne farmen und einlösen."
      : "Spielgegenstand: braucht ein verknüpftes Spielkonto (Stand wird geprüft, sobald du diesen Filter offen hast).";
  }
  if (g.state === "manual") {
    return g.kind === "watch"
      ? "Kann das Modul nicht selbst beginnen (Auswahl oder Vorbedingung bei Twitch nötig)."
      : `Bedingung „${g.requirement}“ lässt sich nicht automatisch erfüllen.`;
  }
  if (g.state !== "locked") return null;
  if (g.prereq && !g.prereq.owned) {
    const src = g.prereq.sources.filter((s) => s.kind !== "watch" || !g.prereq!.sources.some((o) => o.kind === "sub" && o.group === s.group));
    const from = (src.length ? src : g.prereq.sources).map((s) => `${s.group} (${s.requirement})`);
    return `Braucht zuerst ${g.prereq.name}.` + (from.length ? ` Herkunft: ${from.join(" oder ")}.` : " Derzeit nicht mehr verdienbar.");
  }
  if (g.nochannel) return "Gerade führt kein Live-Kanal der Kategorie diese Kampagne. Das Modul sucht weiter und beginnt, sobald einer sie führt.";
  if (g.absent) return "Twitch bietet diese Belohnung dem Account gerade nicht an (Vorstufe, Region oder Kontingent).";
  return "Vorbedingung bei Twitch nicht erfüllt.";
}

function TypeChip({ t }: { t: QuestRewardType }) {
  return <span className={cn("rounded px-1.5 py-0.5 text-[11px]", TYPE_TONE[t])}>{TYPE_LABEL[t]}</span>;
}

function GroupRow({
  g, owned, now, onSelect,
}: {
  g: QuestGroup; owned: Set<string>; now: number; onSelect: (lane: string) => void;
}) {
  const st = groupStatus(g, now);
  const reason = lockReason(g);
  const p = g.progress;
  const showProgress = g.kind === "watch" && g.state !== "done" && g.state !== "locked" && g.state !== "item" && g.minutes > 0;
  const pct = Math.min(100, Math.round((g.watched / Math.max(1, g.minutes)) * 100));
  const rewards = g.rewards.flatMap((r) => (r.pool.length ? r.pool.map((x) => ({ ...x, type: "badge" as QuestRewardType })) : [r]));
  const cats = g.categories.join(", ") + (g.category_count > g.categories.length ? ` +${g.category_count - g.categories.length}` : "");
  return (
    <div
      className={cn(
        "rounded-xl border p-3",
        g.state === "running" ? "border-sky-500/60 bg-sky-500/5" : "border-zinc-800 bg-zinc-950/40",
        (g.state === "locked" || g.state === "sub" || g.state === "item" || g.state === "manual") && "opacity-80"
      )}
    >
      <div className="flex flex-wrap items-start gap-3">
        <div className="flex shrink-0 gap-1.5">
          {rewards.slice(0, 4).map((r, i) => {
            const have = g.state === "done" || (!!r.badge_set && owned.has(r.badge_set));
            return r.thumbnail ? (
              <img
                key={i}
                src={r.thumbnail}
                alt={r.name}
                title={r.name}
                loading="lazy"
                className={cn("h-11 w-11 rounded-lg object-contain", !have && "opacity-60 grayscale")}
              />
            ) : (
              <div key={i} className="h-11 w-11 rounded-lg bg-zinc-800" />
            );
          })}
        </div>
        <div className="min-w-0 flex-1 basis-56">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-medium">{g.name_de || g.name}</span>
            {g.types.map((t) => <TypeChip key={t} t={t} />)}
            {g.rewards.some((r) => r.pool.length > 0) && (
              <span className="text-[11px] text-zinc-400">
                enthält: {g.rewards.flatMap((r) => r.pool.map((x) => x.name)).join(", ")}
              </span>
            )}
          </div>
          <div className="text-xs text-zinc-400">
            {g.requirement}
            {cats && ` · ${cats}`}
            {g.needs_selection && " · Auswahl im Drops-Panel nötig (macht das Modul)"}
            {g.channel_bound && " · nur bestimmte Kanäle"}
          </div>
          {reason && (
            <div className="mt-1 text-xs text-amber-300/90">
              {reason}
              {g.state === "item" && g.rewards.find((r) => r.link_url) && (
                <a className="ml-2 underline" href={g.rewards.find((r) => r.link_url)!.link_url} target="_blank" rel="noreferrer">
                  Konto verknüpfen
                </a>
              )}
            </div>
          )}
          {g.types.includes("item") && g.startable && (
            <div className="mt-1 text-xs text-emerald-400/90">Spielkonto verknüpft – wird nach dem Schauen automatisch eingelöst.</div>
          )}
          {g.late && (
            <div className="mt-1 text-xs text-rose-400">
              ⚠ {g.eta ? `Wird erst ${fmtTime(g.eta)} fertig – nach der Frist.` : "Mit Tageslimit und Reihenfolge nicht zu schaffen."} Reihenfolge ändern oder Limit anheben.
            </div>
          )}
          {!g.late && g.eta && (g.state === "ready" || g.state === "waiting" || g.state === "running") && (
            <div className="mt-1 text-[11px] text-zinc-500">fertig voraussichtlich {fmtTime(g.eta)}</div>
          )}
          {showProgress && (
            <div className="mt-2">
              <div className="flex items-center gap-1">
                {g.repeat > 1 &&
                  Array.from({ length: g.repeat }).map((_, i) => (
                    <span
                      key={i}
                      className={cn(
                        "h-2.5 w-2.5 rounded-full",
                        i < g.grants ? "bg-emerald-400" : i === g.grants && g.watched > 0 ? "bg-sky-400" : "bg-zinc-700"
                      )}
                    />
                  ))}
                <span className={cn("text-[11px] text-zinc-400", g.repeat > 1 && "ml-2")}>
                  {g.repeat > 1 && `Tag ${Math.min(g.grants + 1, g.repeat)}/${g.repeat} · `}
                  {g.watched}/{g.minutes} min
                </span>
              </div>
              <div className="mt-1 h-1.5 w-full overflow-hidden rounded bg-zinc-800">
                <div className="h-full bg-sky-500" style={{ width: `${pct}%` }} />
              </div>
            </div>
          )}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <div className={cn("text-xs", st.tone)}>
            {st.icon} {st.label}
          </div>
          {p && g.needs_selection && !p.selected && !p.done && g.state === "ready" && p.lane && (
            <Button size="sm" variant="outline" onClick={() => onSelect(p.lane)}>
              Jetzt auswählen
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}

function CampaignCard({
  c, groups, hidden, owned, now, onToggle, onAuto, onSelect, move,
}: {
  c: QuestCampaign; groups: QuestGroup[]; hidden: number; owned: Set<string>; now: number;
  move?: { up?: () => void; down?: () => void; drag: (from: string, to: string) => void };
  onToggle: (c: QuestCampaign, enabled: boolean) => void;
  onAuto: (c: QuestCampaign, enabled: boolean) => void;
  onSelect: (lane: string) => void;
}) {
  const [more, setMore] = useState(false);
  const where = c.game || c.brand || "Twitch";
  const farmable = c.groups.some((g) => g.state === "ready" || g.state === "waiting" || g.state === "running");
  const [over, setOver] = useState(false);
  return (
    <Card
      className={cn(over && "border-brand")}
      draggable={!!move}
      onDragStart={(e) => move && e.dataTransfer.setData("text/quest-campaign", c.id)}
      onDragOver={(e) => {
        if (move && e.dataTransfer.types.includes("text/quest-campaign")) {
          e.preventDefault();
          setOver(true);
        }
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        setOver(false);
        const from = e.dataTransfer.getData("text/quest-campaign");
        if (move && from && from !== c.id) move.drag(from, c.id);
      }}
    >
      <div className="mb-3 flex flex-wrap items-start gap-3">
        {move && (
          <div className="flex shrink-0 flex-col items-center gap-0.5 text-zinc-500" title="Ziehen oder Pfeile: Reihenfolge ändern">
            <button className="h-5 w-6 rounded hover:bg-zinc-800 disabled:opacity-30" disabled={!move.up} onClick={move.up} aria-label="früher">▲</button>
            <span className="cursor-grab select-none text-xs">⠿</span>
            <button className="h-5 w-6 rounded hover:bg-zinc-800 disabled:opacity-30" disabled={!move.down} onClick={move.down} aria-label="später">▼</button>
          </div>
        )}
        {c.image ? (
          <img src={c.image} alt="" className="h-12 w-12 shrink-0 rounded-lg object-cover" loading="lazy" />
        ) : (
          <div className="h-12 w-12 shrink-0 rounded-lg bg-zinc-800" />
        )}
        <div className="min-w-0 flex-1 basis-56">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{c.name}</span>
            {c.state === "on" && c.why && farmable && (
              <span className="rounded bg-sky-500/15 px-1.5 text-[11px] text-sky-300">wird gefarmt · {WHY[c.why]}</span>
            )}
            {c.state === "off" && <span className="rounded bg-zinc-800 px-1.5 text-[11px] text-zinc-400">abgeschaltet</span>}
            {c.late && <span className="rounded bg-rose-500/15 px-1.5 text-[11px] text-rose-300">Frist in Gefahr</span>}
          </div>
          <div className="text-xs text-zinc-400">
            {where} · {c.upcoming ? `startet ${fmtTime(c.start)} · ` : ""}endet {fmtTime(c.end)} ({fmtIn(c.end, now)})
          </div>
          {(c.description || c.details_url) && (
            <div className="mt-1 text-xs text-zinc-500">
              {c.description && (
                <span className={cn(!more && "line-clamp-1")}>{c.description} </span>
              )}
              {c.description.length > 90 && (
                <button className="text-zinc-300 underline" onClick={() => setMore(!more)}>
                  {more ? "weniger" : "Bedingungen von Twitch lesen"}
                </button>
              )}
              {c.details_url && (
                <a className="ml-2 text-zinc-300 underline" href={c.details_url} target="_blank" rel="noreferrer">
                  Details
                </a>
              )}
            </div>
          )}
        </div>
        <div className="flex shrink-0 flex-col items-start gap-1 text-sm">
          {farmable && (
            <label className="flex min-h-6 items-center gap-2">
              <input type="checkbox" checked={c.state === "on"} onChange={(e) => onToggle(c, e.target.checked)} />
              farmen
            </label>
          )}
          {c.auto_key && c.startable && (
            <label className="flex min-h-6 items-center gap-2 text-xs text-zinc-400">
              <input type="checkbox" checked={c.auto} onChange={(e) => onAuto(c, e.target.checked)} />
              {c.auto_label} immer
            </label>
          )}
        </div>
      </div>
      <div className="space-y-2">
        {groups.map((g) => (
          <GroupRow key={g.id} g={g} owned={owned} now={now} onSelect={onSelect} />
        ))}
        {hidden > 0 && <div className="text-xs text-zinc-500">{hidden} weitere Belohnungen durch den Filter ausgeblendet</div>}
      </div>
    </Card>
  );
}

// Vorstufe vor Entwicklung, damit eine Linie in Reihenfolge steht (Pliprin vor Impoleon).
function sortGroups(groups: QuestGroup[]): QuestGroup[] {
  const bySet = new Map<string, QuestGroup>();
  for (const g of groups) for (const r of g.rewards) if (r.badge_set) bySet.set(r.badge_set, g);
  const depth = (g: QuestGroup, n = 0): number => {
    const prev = g.prereq ? bySet.get(g.prereq.set) : undefined;
    return prev && n < 5 ? depth(prev, n + 1) + 1 : 0;
  };
  const root = (g: QuestGroup, n = 0): string => {
    const prev = g.prereq ? bySet.get(g.prereq.set) : undefined;
    return prev && n < 5 ? root(prev, n + 1) : g.prereq?.set || g.name;
  };
  // Linien bleiben an der Stelle ihres ersten Mitglieds, darin nach Stufe.
  const first = new Map<string, number>();
  const rows = groups.map((g, i) => {
    const k = g.lane || root(g);
    if (!first.has(k)) first.set(k, i);
    return { g, i, k, d: depth(g) };
  });
  return rows
    .sort((a, b) => first.get(a.k)! - first.get(b.k)! || a.d - b.d || a.i - b.i)
    .map((x) => x.g);
}

const TIER_LABEL: Record<string, string> = { UNCOMMON: "Ungewöhnlich", RARE: "Selten", EPIC: "Episch", DIVINE: "Göttlich" };
const TIER_RING: Record<string, string> = {
  UNCOMMON: "ring-emerald-500/50", RARE: "ring-sky-500/60", EPIC: "ring-violet-500/60", DIVINE: "ring-amber-400/70",
};

// Legendäre Emotes: eigene Twitch-Funktion (keine Kampagne). Kisten gibt es für eine
// 5-Tage-Watch-Streak (einmal je 30 Tage) und für Subs; geöffnet wird von Hand.
function EmoteCard({
  emotes, onOpen, busy, auto, onAuto,
}: {
  emotes: NonNullable<QuestStatus["emotes"]>; onOpen: () => void; busy: boolean; auto: boolean; onAuto: (v: boolean) => void;
}) {
  const chests = emotes.chests.free + emotes.chests.paid + emotes.chests.ftue;
  const have = emotes.pool.filter((e) => e.owned).length;
  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="font-medium">Legendäre Emotes</div>
          <div className="text-xs text-zinc-400">
            {have}/{emotes.pool.length} gesammelt · {chests} ungeöffnete Kiste{chests === 1 ? "" : "n"}
            {chests > 0 && ` (${emotes.chests.paid + emotes.chests.ftue} Premium, ${emotes.chests.free} normal)`}
          </div>
          <div className="text-xs text-zinc-500">
            Eine Kiste gibt es für eine 5-Tage-Watch-Streak (einmal je 30 Tage) auf Kanälen, die mitmachen; Premium-Kisten für Subs.
          </div>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={auto} onChange={(e) => onAuto(e.target.checked)} />
            automatisch öffnen
          </label>
          <Button size="sm" disabled={chests === 0 || busy} onClick={onOpen}>
            {busy ? "öffnet…" : chests > 0 ? `${chests} Kiste${chests === 1 ? "" : "n"} öffnen` : "keine Kiste"}
          </Button>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        {emotes.pool.map((e) => (
          <div key={e.token} className="flex w-[4.75rem] flex-col items-center text-center" title={`${e.token} · ${TIER_LABEL[e.tier] ?? e.tier}${e.earned_at ? ` · erhalten ${fmtTime(e.earned_at)}` : ""}`}>
            <img
              src={e.image}
              alt={e.token}
              loading="lazy"
              className={cn("h-10 w-10 rounded-lg object-contain ring-1", TIER_RING[e.tier] ?? "ring-zinc-700", !e.owned && "opacity-35 grayscale")}
            />
            <div className="mt-1 text-[10px] leading-tight text-zinc-500">{TIER_LABEL[e.tier] ?? e.tier}</div>
          </div>
        ))}
      </div>
    </Card>
  );
}

// Störungen: was ohne Blick in den Verlauf auffallen soll.
function AlertBanner({ alerts }: { alerts: NonNullable<QuestStatus["alerts"]> }) {
  if (alerts.length === 0) return null;
  return (
    <div className="space-y-2">
      {alerts.map((a, i) => (
        <div
          key={i}
          role="alert"
          className={cn(
            "rounded-lg border px-3 py-2 text-sm",
            a.level === "error" ? "border-rose-500/50 bg-rose-500/10 text-rose-200" : "border-amber-500/40 bg-amber-500/10 text-amber-200"
          )}
        >
          {a.level === "error" ? "⛔ " : "⚠ "}
          {a.text}
        </div>
      ))}
    </div>
  );
}

// Entwicklungs-Linien: Reihenfolge automatisch, per Pfeil von Hand änderbar.
function LinesCard({ lines, onOrder }: { lines: QuestLine[]; onOrder: (names: string[]) => void }) {
  if (lines.length < 2) return null;
  const manual = lines.some((l) => l.manual);
  const move = (i: number, by: number) => {
    const next = lines.slice();
    const [x] = next.splice(i, 1);
    next.splice(i + by, 0, x);
    onOrder(next.map((l) => l.names[0]));
  };
  return (
    <Card>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="font-medium">Reihenfolge der Entwicklungen</div>
        <div className="text-xs text-zinc-500">
          {manual ? "von Hand" : "automatisch: begonnene zuerst, dann die kürzeste Linie"}
          {manual && (
            <button className="ml-2 text-zinc-300 underline" onClick={() => onOrder([])}>zurück auf automatisch</button>
          )}
        </div>
      </div>
      <p className="mt-1 text-xs text-zinc-500">
        Jede Linie braucht 20 Minuten an 3 Tagen je Stufe. Pro Tag kommen alle offenen Linien nacheinander dran; die Reihenfolge entscheidet, was bei knappem Tageslimit zuerst fertig wird.
      </p>
      <div className="mt-2 divide-y divide-zinc-800">
        {lines.map((l, i) => (
          <div key={l.lane} className="flex items-center gap-3 py-2 text-sm">
            <span className="w-5 text-right text-zinc-500">{i + 1}</span>
            <div className="min-w-0 flex-1">
              <div className="truncate">{l.names_de.join(" → ")}</div>
              <div className="text-xs text-zinc-500">
                noch {l.days_left} Tag{l.days_left === 1 ? "" : "e"}
                {l.selected && " · gerade gewählt"}
                {l.locked && " · wartet auf die Vorstufe"}
              </div>
            </div>
            <div className="flex gap-1">
              <Button size="sm" disabled={i === 0} onClick={() => move(i, -1)} aria-label={`${l.names_de[0]} nach oben`}>↑</Button>
              <Button size="sm" disabled={i === lines.length - 1} onClick={() => move(i, 1)} aria-label={`${l.names_de[0]} nach unten`}>↓</Button>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}

// Sub-Ratgeber: wo ein Sub die meisten offenen Sub-Belohnungen bedient.
function SubAdviceCard() {
  const { data } = useQuery<QuestSubAdvice>({ queryKey: ["quest-subs"], queryFn: api.getQuestSubs, refetchInterval: 120000 });
  const [all, setAll] = useState(false);
  const entries = data?.entries ?? [];
  if (entries.length === 0) return null;
  const shown = all ? entries : entries.slice(0, 3);
  const m = data?.measure;
  const runs = m ? m.multi + m.single : 0;
  return (
    <Card>
      <div className="font-medium">Sub-Ratgeber</div>
      <p className="mt-1 text-xs text-zinc-500">
        Wo ein Sub die meisten offenen Sub-Belohnungen bedient, beste Kategorie zuerst. Der Kanal muss an der Kampagne teilnehmen.
      </p>
      <p className={`mt-1 text-xs ${m?.verified ? (m.state === "multi" ? "text-emerald-300" : "text-amber-300") : "text-zinc-500"}`}>
        {m?.verified
          ? `Gemessen am ${fmtTime(m.at)}: ${m.text}${runs > 1 ? ` Bisher ${runs} Messungen: ${m.multi}× mehrfach, ${m.single}× einfach.` : ""}`
          : m?.text ?? "Ob Twitch einen Sub für mehrere Kampagnen zugleich anrechnet, ist noch nicht gemessen."}
      </p>
      <div className="mt-2 divide-y divide-zinc-800">
        {shown.map((e, i) => (
          <div key={i} className="py-2 text-sm">
            <div>
              <span className="font-medium">{e.categories.slice(0, 3).join(", ")}</span>
              {e.categories.length > 3 && <span className="text-zinc-500"> +{e.categories.length - 3} weitere</span>}
              <span className="ml-2 text-xs text-zinc-400">
                {e.count} Belohnung{e.count === 1 ? "" : "en"} · {e.subs} Sub{e.subs === 1 ? "" : "s"}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap gap-2">
              {e.rewards.map((r, j) => (
                <span key={j} className="flex items-center gap-1.5 rounded bg-zinc-800/60 px-2 py-1 text-xs text-zinc-300">
                  {r.thumbnail && <img src={r.thumbnail} alt="" className="h-5 w-5 rounded object-contain" loading="lazy" />}
                  {r.name}
                  {r.subs > 1 && <span className="text-zinc-500">({r.subs} Subs)</span>}
                  {r.channel_bound && <span className="text-amber-300">nur bestimmte Kanäle</span>}
                </span>
              ))}
            </div>
          </div>
        ))}
      </div>
      {entries.length > 3 && (
        <button className="mt-2 text-xs text-zinc-300 underline" onClick={() => setAll(!all)}>
          {all ? "weniger zeigen" : `alle ${entries.length} zeigen`}
        </button>
      )}
    </Card>
  );
}

// Zeitplan: alle offenen Belohnungen nach voraussichtlichem Abschluss.
function PlanTab({ campaigns, now }: { campaigns: QuestCampaign[]; now: number }) {
  const rows = campaigns
    .filter((c) => c.state === "on")
    .flatMap((c) => c.groups.filter((g) => g.state === "ready" || g.state === "waiting" || g.state === "running").map((g) => ({ c, g })))
    .sort((a, b) => (a.g.eta ?? "9").localeCompare(b.g.eta ?? "9"));
  if (rows.length === 0) return <Card className="text-sm text-zinc-400">Nichts in Arbeit.</Card>;
  const late = rows.filter((r) => r.g.late).length;
  return (
    <Card>
      <div className="mb-1 font-medium">Zeitplan</div>
      <p className="mb-3 text-xs text-zinc-500">
        Vorausgerechnet mit Reihenfolge, 24-Stunden-Fenstern, Tageslimit und Ruhezeit; ein Kanal gleichzeitig.
        {late > 0 ? ` ${late} Belohnung${late === 1 ? "" : "en"} schaffen die Frist so nicht.` : " Alles geht sich vor der Frist aus."}
      </p>
      <div className="divide-y divide-zinc-800">
        {rows.map(({ c, g }) => (
          <div key={g.id} className="flex flex-wrap items-center gap-3 py-2 text-sm">
            {g.thumbnail ? <img src={g.thumbnail} alt="" className="h-8 w-8 rounded object-contain" loading="lazy" /> : <div className="h-8 w-8 rounded bg-zinc-800" />}
            <div className="min-w-0 flex-1 basis-48">
              <div className="truncate">{g.name_de || g.name}</div>
              <div className="truncate text-xs text-zinc-500">{c.name} · noch {g.minutes_left ?? "?"} min</div>
            </div>
            <div className="text-right text-xs">
              <div className={g.late ? "text-rose-400" : "text-zinc-300"}>
                {g.eta ? `fertig ${fmtTime(g.eta)}` : "nicht zu schaffen"}
              </div>
              <div className="text-zinc-500">Frist {fmtTime(c.end)} ({fmtIn(c.end, now)})</div>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}

// Sammlung: alle Chat-Abzeichen des Accounts, Klick legt eines im Chat an.
function CollectionTab({ onMsg }: { onMsg: (m: string) => void }) {
  const qc = useQueryClient();
  const { data } = useQuery<QuestCollection>({ queryKey: ["quest-collection"], queryFn: api.getQuestCollection, refetchInterval: 60000 });
  const [busy, setBusy] = useState("");
  if (!data) return <Card className="text-sm text-zinc-400">Sammlung wird geladen…</Card>;
  const wear = async (setId: string, title: string) => {
    setBusy(setId || "-");
    try {
      await api.questBadge(setId);
      onMsg(setId ? `✅ ${title} wird jetzt im Chat getragen` : "✅ Chat-Abzeichen abgelegt");
      qc.invalidateQueries({ queryKey: ["quest-collection"] });
    } catch (e) {
      onMsg(`❌ ${(e as Error).message}`);
    } finally {
      setBusy("");
    }
  };
  const free = data.missing.filter((m) => m.kind === "watch");
  const paid = data.missing.filter((m) => m.kind !== "watch");
  return (
    <div className="space-y-6">
      <Card>
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
          <div className="font-medium">Im Besitz · {data.badges.length}</div>
          {data.selected && (
            <Button size="sm" variant="outline" disabled={!!busy} onClick={() => wear("", "")}>Chat-Abzeichen ablegen</Button>
          )}
        </div>
        <p className="mb-3 text-xs text-zinc-500">
          Klick auf ein Abzeichen legt es als globales Chat-Abzeichen an. Herkunft steht nur da, wenn die Kampagne noch läuft;
          ein Datum nur bei Abzeichen, die das Modul selbst gemeldet hat.
        </p>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
          {data.badges.map((b) => (
            <button
              key={b.set_id}
              disabled={!!busy}
              onClick={() => wear(b.set_id, b.title)}
              className={cn(
                "flex flex-col items-center rounded-xl border p-3 text-center transition-colors hover:bg-zinc-800/60",
                b.selected ? "border-brand bg-brand/10" : "border-zinc-800 bg-zinc-950/40"
              )}
            >
              <img src={b.image} alt="" className="h-12 w-12 object-contain" loading="lazy" />
              <div className="mt-2 text-xs font-medium leading-tight">{b.title}</div>
              <div className="mt-0.5 text-[11px] leading-tight text-zinc-500">
                {b.selected ? "wird getragen" : b.source ? b.source.campaign : ""}
                {b.earned_at && ` · ${fmtTime(b.earned_at)}`}
              </div>
            </button>
          ))}
        </div>
      </Card>
      {[{ title: "Fehlt noch – durch Zuschauen", list: free }, { title: "Fehlt noch – nur mit Sub", list: paid }].map(
        (sec) =>
          sec.list.length > 0 && (
            <Card key={sec.title}>
              <div className="mb-3 font-medium">{sec.title} · {sec.list.length}</div>
              <div className="grid gap-2 sm:grid-cols-2">
                {sec.list.map((m) => (
                  <div key={m.set_id} className="flex items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-950/40 p-2">
                    {m.image ? <img src={m.image} alt="" className="h-10 w-10 object-contain opacity-70 grayscale" loading="lazy" /> : <div className="h-10 w-10 rounded bg-zinc-800" />}
                    <div className="min-w-0 text-xs">
                      <div className="truncate text-sm">{m.title}</div>
                      <div className="truncate text-zinc-500">{m.campaign} · {m.requirement}</div>
                      <div className="text-zinc-500">bis {fmtTime(m.end)}</div>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )
      )}
    </div>
  );
}

function StreaksTab({
  streaks, rescue, onRescue, now,
}: {
  streaks: QuestStreak[]; rescue: boolean; onRescue: (v: boolean) => void; now: number;
}) {
  const suspended = streaks.filter((s) => s.suspended).length;
  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="font-medium">Watch-Streaks · {streaks.length}</div>
          <div className="text-xs text-zinc-500">
            {suspended > 0 ? `${suspended} ausgesetzt. ` : "Keiner ausgesetzt. "}
            Eine 5-Tage-Streak bringt alle 30 Tage eine Emote-Kiste; wie weit du davon weg bist, verrät Twitch nicht.
          </div>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={rescue} onChange={(e) => onRescue(e.target.checked)} />
          ausgesetzte retten
        </label>
      </div>
      <p className="mt-2 text-xs text-zinc-500">
        Retten heißt: Ist ein Streak ausgesetzt und der Kanal live, schaut das Modul dort 12 Minuten. Ob Twitch das als
        Rettung wertet, ist noch nicht an einem echten Fall geprüft; das Ergebnis steht danach im Verlauf.
      </p>
      <div className="mt-3 divide-y divide-zinc-800">
        {streaks.map((s) => (
          <div key={s.channel_id} className="flex items-center gap-3 py-2 text-sm">
            <span className={cn("h-2 w-2 shrink-0 rounded-full", s.live ? "bg-rose-500" : "bg-zinc-700")} title={s.live ? "live" : "offline"} />
            <a className="min-w-0 flex-1 truncate hover:underline" href={`https://www.twitch.tv/${s.login}`} target="_blank" rel="noreferrer">
              {s.name}
            </a>
            <span className={cn("text-xs", s.suspended ? "text-amber-300" : "text-zinc-500")}>
              {s.suspended ? `ausgesetzt${s.expires_at ? `, verfällt ${fmtIn(s.expires_at, now)}` : ""}` : "aktiv"}
            </span>
            <span className="w-14 text-right font-medium tabular-nums">{s.value}</span>
          </div>
        ))}
        {streaks.length === 0 && <div className="py-2 text-sm text-zinc-400">Noch keine Streaks geladen.</div>}
      </div>
    </Card>
  );
}

export default function Quests() {
  const qc = useQueryClient();
  const [cfg, setCfg] = useState<QuestConfig | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [opening, setOpening] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [types, setTypes] = useState<Set<QuestRewardType>>(() => new Set(["badge", "emote", "chest"]));
  const [kinds, setKinds] = useState<Set<string>>(() => new Set(["watch", "sub"]));
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState<Tab>("campaigns");
  const [open, setOpen] = useState<Record<string, boolean>>(() => Object.fromEntries(SECTIONS.map((s) => [s.key, s.open])));

  const wantItems = types.has("item");
  const { data: loaded } = useQuery({ queryKey: ["quest-config"], queryFn: api.getQuestConfig });
  const { data: status } = useQuery<QuestStatus>({
    queryKey: ["quest-status"],
    queryFn: api.getQuestStatus,
    refetchInterval: 5000,
  });
  const { data: campaigns } = useQuery<QuestCampaign[]>({
    queryKey: ["quest-campaigns", wantItems],
    queryFn: () => api.getQuestCampaigns(wantItems),
    refetchInterval: wantItems ? 60000 : 15000,
    placeholderData: (prev) => prev,
  });

  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 15000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (loaded && !cfg) setCfg(loaded);
  }, [loaded, cfg]);

  const owned = useMemo(() => new Set((status?.badges ?? []).map((b) => b.set_id)), [status?.badges]);

  const sections = useMemo(() => {
    const q = search.trim().toLowerCase();
    const out = new Map<Bucket, { c: QuestCampaign; groups: QuestGroup[]; hidden: number }[]>();
    for (const c of campaigns ?? []) {
      const kindOf = (g: QuestGroup) => (g.kind === "watch" || g.kind === "sub" ? g.kind : "other");
      const match = c.groups.filter(
        (g) => g.types.some((t) => types.has(t)) && (kinds.has(kindOf(g)) || (kindOf(g) === "other" && kinds.size === 2))
      );
      if (match.length === 0) continue;
      if (q) {
        const hay = [c.name, c.game, c.brand, ...c.groups.flatMap((g) => [g.name, g.name_de, ...g.rewards.flatMap((r) => [r.name, ...r.pool.map((p) => p.name)])])]
          .join(" ").toLowerCase();
        if (!hay.includes(q)) continue;
      }
      out.set(c.bucket, [...(out.get(c.bucket) ?? []), { c, groups: sortGroups(match), hidden: c.groups.length - match.length }]);
    }
    return out;
  }, [campaigns, types, kinds, search]);

  if (!cfg) return <div className="text-zinc-400">Lädt…</div>;

  const set = <K extends keyof QuestConfig>(k: K, v: QuestConfig[K]) => setCfg({ ...cfg, [k]: v });
  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ["quest-status"] });
    qc.invalidateQueries({ queryKey: ["quest-campaigns"] });
  };

  // Schalter wirken sofort (ohne „Speichern“), bei Fehler zurück auf den alten Stand.
  const patch = async (body: Partial<QuestConfig>, ok: string) => {
    const prev = cfg;
    setCfg({ ...cfg, ...body });
    try {
      const saved = await api.putQuestConfig(body);
      setCfg((cur) => ({ ...(cur ?? saved), ...Object.fromEntries(Object.keys(body).map((k) => [k, saved[k as keyof QuestConfig]])) }) as QuestConfig);
      refreshAll();
      setMsg(ok);
    } catch (e) {
      setCfg(prev);
      setMsg(`❌ ${(e as Error).message}`);
    }
  };

  const save = async () => {
    setSaving(true);
    try {
      const saved = await api.putQuestConfig({
        account: cfg.account,
        pool_raw: cfg.pool_raw,
        max_minutes: cfg.max_minutes,
        stall_minutes: cfg.stall_minutes,
        daily_minutes: cfg.daily_minutes,
        quiet: cfg.quiet,
      });
      setCfg(saved);
      setMsg("✅ Gespeichert");
    } catch (e) {
      setMsg(`❌ ${(e as Error).message}`);
    } finally {
      setSaving(false);
    }
  };

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    try {
      await fn();
      setMsg(ok);
      refreshAll();
    } catch (e) {
      setMsg(`❌ ${(e as Error).message}`);
    }
  };
  const select = (lane: string) => act(() => api.questSelect(lane), "✅ Lane gewechselt");
  const toggleCampaign = (c: QuestCampaign, enabled: boolean) =>
    act(() => api.questCampaign(c.id, enabled), enabled ? `✅ ${c.name} wird gefarmt` : `🛑 ${c.name} abgeschaltet`);
  const toggleAuto = (c: QuestCampaign, enabled: boolean) =>
    act(
      () => api.questAuto(c.auto_key, enabled),
      enabled ? `✅ ${c.auto_label}: künftige Kampagnen ohne Rückfrage` : `🛑 ${c.auto_label}: Dauerfreigabe entfernt`
    );

  const openChests = async () => {
    setOpening(true);
    await act(() => api.questOpenChests(), "✅ Kisten geöffnet – neue Emotes stehen in der Sammlung");
    setOpening(false);
  };

  // Reihenfolge von Hand: gilt für alles, was gerade gefarmt wird.
  const ordered = [...(sections.get("running") ?? []), ...(sections.get("active") ?? [])].map((x) => x.c.id);
  const saveOrder = async (ids: string[]) => {
    setCfg({ ...cfg, order: ids });
    await act(() => api.questOrder(ids), ids.length ? "✅ Reihenfolge gespeichert" : "✅ Reihenfolge wieder nach Frist");
  };
  const moveBy = (id: string, delta: number) => {
    const ids = [...ordered];
    const i = ids.indexOf(id);
    const j = i + delta;
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    saveOrder(ids);
  };
  const dragTo = (from: string, to: string) => {
    const ids = ordered.filter((x) => x !== from);
    const j = ids.indexOf(to);
    if (j < 0 || !ordered.includes(from)) return;
    ids.splice(ordered.indexOf(from) < ordered.indexOf(to) ? j + 1 : j, 0, from);
    saveOrder(ids);
  };

  const toggleIn = <T,>(s: Set<T>, v: T) => {
    const n = new Set(s);
    if (n.has(v)) n.delete(v);
    else n.add(v);
    return n;
  };

  const lanes = status?.lanes ?? [];
  const watch = status?.watch ?? null;
  const d = status?.decision ?? null;
  const openLanes = lanes.filter((l) => !l.done && l.preconditions_met && l.enabled && !l.locked);
  const lockedLanes = lanes.filter((l) => l.locked && !l.done);

  const usage = status?.usage;
  let headline = "Modul aus";
  if (cfg.enabled) {
    if (status?.pause) headline = `⏸ ${status.pause.reason} – weiter ${fmtIn(status.pause.until, now)} (${fmtTime(status.pause.until)})`;
    else if (watch) headline = `👀 schaut ${watch.channel} (${watch.game ?? "?"}) für ${watch.lane_name_de} · ${watch.minutes_logged ?? watch.beacons} min gemeldet · ${Math.round((watch.bytes_kb ?? 0) / 1024)} MB`;
    else if (d?.action === "idle") headline = `🌙 Pause – für heute alles voll, weiter ${fmtIn(d.resume_at, now)} (${fmtTime(d.resume_at)})`;
    else if (d?.action === "done") headline = "🏁 Nichts offen – alles Erreichbare ist freigeschaltet";
    else if (d?.action === "watch" && status?.resting) headline = "☕ kurze Pause zwischen zwei Sitzungen…";
    else if (d?.action === "watch") headline = "🔎 prüft den Stand und sucht einen Live-Kanal in einer zählenden Kategorie…";
    else headline = "⏳ lade Fortschritt…";
  }

  const chip = (active: boolean) =>
    cn(
      "rounded-full border px-3 py-1 text-xs transition-colors",
      active ? "border-brand bg-brand/20 text-white" : "border-zinc-700 text-zinc-400 hover:bg-zinc-800"
    );
  const lateCount = (campaigns ?? []).filter((c) => c.late).length;
  const suspended = (status?.streaks ?? []).filter((x) => x.suspended).length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Badges</h1>
          <p className="text-sm text-zinc-400">
            Alle Twitch-Kampagnen mit Belohnungen: was es gibt, was sie verlangen und was davon das Modul für den Account
            farmt. Es schaut einen passenden Live-Kanal und prüft vorher bei Twitch, ob der Account die Belohnung
            überhaupt verdienen kann.
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={cfg.enabled}
            onChange={(e) => patch({ enabled: e.target.checked }, e.target.checked ? "✅ Quests aktiviert" : "🛑 Quests deaktiviert")}
          />
          Modul aktiv
        </label>
      </div>

      <Card>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-sm">
            <div className="font-medium">{headline}</div>
            <div className="text-xs text-zinc-400">
              Account {status?.account || cfg.account} · {openLanes.length} offen · {lockedLanes.length} gesperrt
              {usage && ` · heute ${usage.minutes}${usage.limit ? `/${usage.limit}` : ""} min geschaut`}
              {status?.pause?.quiet
                ? ` · ${status.refreshed_at ? `Stand von ${fmtTime(status.refreshed_at)}` : "noch kein Stand geladen"} · in der Ruhezeit keine Abfragen bei Twitch`
                : status?.last_refresh_age != null && ` · Stand vor ${Math.round(status.last_refresh_age)} s`}
            </div>
            {status?.last_error && <div className="mt-1 text-xs text-rose-400">⚠ {status.last_error}</div>}
          </div>
          <Button size="sm" onClick={() => api.questRefresh().then(refreshAll)}>
            Jetzt aktualisieren
          </Button>
        </div>
      </Card>

      <AlertBanner alerts={status?.alerts ?? []} />

      <div className="flex flex-wrap gap-1 border-b border-zinc-800">
        {TABS.map((t) => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm transition-colors",
              tab === t.key ? "border-brand text-white" : "border-transparent text-zinc-400 hover:text-zinc-200"
            )}
          >
            {t.label}
            {t.key === "plan" && lateCount > 0 && <span className="ml-1.5 rounded bg-rose-500/20 px-1.5 text-[11px] text-rose-300">{lateCount}</span>}
            {t.key === "streaks" && suspended > 0 && <span className="ml-1.5 rounded bg-amber-500/20 px-1.5 text-[11px] text-amber-300">{suspended}</span>}
          </button>
        ))}
      </div>
      {msg && <div className="text-sm text-zinc-400">{msg}</div>}

      {tab === "campaigns" && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-zinc-500">Belohnung</span>
            {FILTER_TYPES.map((t) => (
              <button key={t} className={chip(types.has(t))} onClick={() => setTypes(toggleIn(types, t))}>
                {TYPE_LABEL[t]}
              </button>
            ))}
            <span className="ml-2 text-xs text-zinc-500">Bedingung</span>
            <button className={chip(kinds.has("watch"))} onClick={() => setKinds(toggleIn(kinds, "watch"))}>Zuschauen</button>
            <button className={chip(kinds.has("sub"))} onClick={() => setKinds(toggleIn(kinds, "sub"))}>Subs</button>
            <Input className="h-8" style={{ width: "17rem" }} placeholder="Suche: Kampagne, Spiel, Belohnung" value={search} onChange={(e) => setSearch(e.target.value)} />
          </div>

          <LinesCard
            lines={status?.lines ?? []}
            onOrder={(names) =>
              act(() => api.questLines(names), names.length ? "✅ Reihenfolge der Entwicklungen gespeichert" : "✅ Entwicklungen wieder automatisch")
            }
          />
          {kinds.has("sub") && <SubAdviceCard />}

          {!campaigns && cfg.enabled && <Card className="text-sm text-zinc-400">Kampagnenliste wird geladen…</Card>}
          {campaigns && campaigns.length === 0 && (
            <Card className="text-sm text-zinc-400">
              {cfg.enabled ? "Noch keine Kampagnen geladen – die Liste kommt beim nächsten Abruf." : "Modul ist aus – einschalten, damit die Kampagnen geladen werden."}
            </Card>
          )}

          {SECTIONS.map((sec) => {
            const list = sections.get(sec.key) ?? [];
            if (list.length === 0) return null;
            const sortable = sec.key === "active" || sec.key === "running";
            return (
              <section key={sec.key} className="space-y-3">
                <div className="flex flex-wrap items-baseline gap-2">
                  <button className="flex items-baseline gap-2 whitespace-nowrap text-left" onClick={() => setOpen({ ...open, [sec.key]: !open[sec.key] })}>
                    <span className="text-zinc-500">{open[sec.key] ? "▾" : "▸"}</span>
                    <h2 className="text-base font-semibold">{sec.title}</h2>
                    <span className="text-sm text-zinc-500">{list.length}</span>
                  </button>
                  {sec.hint && <span className="hidden text-xs text-zinc-500 sm:inline">· {sec.hint}</span>}
                  {sec.key === "active" && (
                    <span className="text-xs text-zinc-500">
                      · Reihenfolge {cfg.order.length ? "von Hand" : "nach Frist"}
                      {cfg.order.length > 0 && (
                        <button className="ml-2 text-zinc-300 underline" onClick={() => saveOrder([])}>zurück auf Frist</button>
                      )}
                    </span>
                  )}
                </div>
                {open[sec.key] &&
                  list.map(({ c, groups, hidden }) => {
                    const i = ordered.indexOf(c.id);
                    return (
                      <CampaignCard
                        key={c.id}
                        c={c}
                        groups={groups}
                        hidden={hidden}
                        owned={owned}
                        now={now}
                        onToggle={toggleCampaign}
                        onAuto={toggleAuto}
                        onSelect={select}
                        move={
                          sortable && ordered.length > 1
                            ? {
                                up: i > 0 ? () => moveBy(c.id, -1) : undefined,
                                down: i < ordered.length - 1 ? () => moveBy(c.id, 1) : undefined,
                                drag: dragTo,
                              }
                            : undefined
                        }
                      />
                    );
                  })}
              </section>
            );
          })}
          {campaigns && campaigns.length > 0 && sections.size === 0 && (
            <Card className="text-sm text-zinc-400">Kein Treffer für diesen Filter.</Card>
          )}
        </>
      )}

      {tab === "plan" && <PlanTab campaigns={campaigns ?? []} now={now} />}

      {tab === "collection" && (
        <>
          {status?.emotes && (
            <EmoteCard emotes={status.emotes} onOpen={openChests} busy={opening} auto={cfg.auto_open}
              onAuto={(v) => patch({ auto_open: v }, v ? "✅ Kisten werden automatisch geöffnet" : "🛑 Kisten bleiben zu, bis du sie öffnest")} />
          )}
          <CollectionTab onMsg={setMsg} />
        </>
      )}

      {tab === "streaks" && (
        <StreaksTab
          streaks={status?.streaks ?? []}
          rescue={cfg.streak_rescue}
          onRescue={(v) => patch({ streak_rescue: v }, v ? "✅ Ausgesetzte Streaks werden gerettet" : "🛑 Streaks werden nur angezeigt")}
          now={now}
        />
      )}

      {tab === "settings" && (
        <>
          <Card>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="font-medium">Neue Kampagnen automatisch farmen</div>
                <div className="text-xs text-zinc-500">
                  Gilt für Kampagnen, bei denen reines Zuschauen reicht. Spielgegenstände nur bei verknüpftem Spielkonto.
                  Von Hand abgeschaltete Kampagnen bleiben aus.
                </div>
              </div>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={cfg.auto_new}
                  onChange={(e) => patch({ auto_new: e.target.checked }, e.target.checked ? "✅ Neue Kampagnen werden automatisch gefarmt" : "🛑 Neue Kampagnen warten auf Freigabe")}
                />
                automatisch
              </label>
            </div>
            <div className={cn("mt-3 flex flex-wrap items-center gap-2", !cfg.auto_new && "opacity-50")}>
              {AUTO_TYPES.map((t) => (
                <button
                  key={t}
                  className={chip(cfg.auto_types.includes(t))}
                  disabled={!cfg.auto_new}
                  onClick={() =>
                    patch(
                      { auto_types: cfg.auto_types.includes(t) ? cfg.auto_types.filter((x) => x !== t) : [...cfg.auto_types, t] },
                      "✅ Auswahl gespeichert"
                    )
                  }
                >
                  {TYPE_LABEL[t]}
                </button>
              ))}
              <label className="ml-2 flex items-center gap-2 text-xs text-zinc-400">
                höchstens
                <Input
                  type="number"
                  className="h-8"
                  style={{ width: "5.5rem" }}
                  value={cfg.auto_max_minutes}
                  disabled={!cfg.auto_new}
                  onChange={(e) => set("auto_max_minutes", Number(e.target.value))}
                  onBlur={() => loaded && cfg.auto_max_minutes !== loaded.auto_max_minutes && patch({ auto_max_minutes: cfg.auto_max_minutes }, "✅ Deckel gespeichert")}
                />
                Minuten je Belohnung
              </label>
            </div>
          </Card>

          <Card>
            <div className="font-medium">Automatik</div>
            <p className="mt-1 text-xs text-zinc-500">Alles ist auf die empfohlene Einstellung gestellt; abschalten nur, wenn etwas stört.</p>
            <div className="mt-2 divide-y divide-zinc-800">
              {(
                [
                  ["humanize", "Natürliches Schauverhalten", "Sitzungen enden nicht auf die Minute, dazwischen kurze Pausen. Kostet einige Minuten vom Tageslimit."],
                  ["precheck", "Kanal vorab prüfen", "Vor dem Schauen fragen, ob der Kanal die Kampagne führt. Spart Minuten bei Kanälen, die nicht zählen."],
                  ["bundle", "Kampagnen bündeln", "Den Kanal nehmen, in dem die meisten offenen Belohnungen gleichzeitig zählen, und nach einem Tagesziel im selben Kanal weiterschauen."],
                  ["fresh_first", "Mehrtages-Belohnungen zuerst", "Sobald ein 24-Stunden-Fenster frei ist, kommt diese Belohnung vor einmaligen dran. Ausnahme: Fristen unter 48 Stunden. Die Reihenfolge von Hand geht immer vor."],
                  ["streak_channels", "Kanäle mit Watch-Streak bevorzugen", "Bei gleicher Eignung einen Kanal nehmen, in dem ein Streak läuft."],
                ] as const
              ).map(([key, title, hint]) => (
                <label key={key} className="flex items-start justify-between gap-4 py-2 text-sm">
                  <span>
                    <span className="block">{title}</span>
                    <span className="block text-xs text-zinc-500">{hint}</span>
                  </span>
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={cfg[key]}
                    onChange={(e) => patch({ [key]: e.target.checked }, e.target.checked ? `✅ ${title}: an` : `🛑 ${title}: aus`)}
                  />
                </label>
              ))}
            </div>
          </Card>

          <Card>
            <div className="mb-3 font-medium">Grenzen und Modul</div>
            <div className="grid gap-3 md:grid-cols-2">
              <div className="grid grid-cols-2 gap-3">
                <label className="text-sm">
                  <div className="mb-1 text-zinc-400">Tageslimit (Minuten, 0 = keins)</div>
                  <Input type="number" value={cfg.daily_minutes} onChange={(e) => set("daily_minutes", Number(e.target.value))} />
                </label>
                <label className="text-sm">
                  <div className="mb-1 text-zinc-400">Ruhezeit (HH:MM-HH:MM, leer = keine)</div>
                  <Input value={cfg.quiet} onChange={(e) => set("quiet", e.target.value)} placeholder="02:00-08:00" />
                </label>
              </div>
              <label className="text-sm">
                <div className="mb-1 text-zinc-400">Account</div>
                <Input value={cfg.account} onChange={(e) => set("account", e.target.value)} />
              </label>
              <div className="grid grid-cols-2 gap-3">
                <label className="text-sm">
                  <div className="mb-1 text-zinc-400">Max. Minuten je Sitzung (mind. fehlende + 15)</div>
                  <Input type="number" value={cfg.max_minutes} onChange={(e) => set("max_minutes", Number(e.target.value))} />
                </label>
                <label className="text-sm">
                  <div className="mb-1 text-zinc-400">Stillstand → Lane pausieren (min)</div>
                  <Input type="number" value={cfg.stall_minutes} onChange={(e) => set("stall_minutes", Number(e.target.value))} />
                </label>
              </div>
              <div />
              <div className="text-sm text-zinc-500">
                Die Reihenfolge der Entwicklungen stellst du im Reiter „Kampagnen“ per Pfeil ein; ohne Eingriff wählt das Modul sie selbst.
              </div>
              <label className="text-sm">
                <div className="mb-1 text-zinc-400">Kanal-Pool (leer = Tarn-Kanal-Pool); genommen wird der erste Live-Kanal in einer zählenden Kategorie</div>
                <Textarea rows={4} value={cfg.pool_raw} onChange={(e) => set("pool_raw", e.target.value)} placeholder={"krokoboss\nmontanablack88"} />
              </label>
            </div>
            <p className="mt-2 text-xs text-zinc-500">
              Das Tageslimit zählt pro Kalendertag. Liegt es unter dem Tagesziel einer Belohnung (z. B. 60 min), wird diese nie fertig – der Zeitplan warnt dann.
            </p>
            <div className="mt-3 flex items-center gap-3">
              <Button onClick={save} disabled={saving}>Speichern</Button>
            </div>
          </Card>

          <Card>
            <div className="mb-2 font-medium">Verlauf</div>
            <div className="max-h-64 space-y-0.5 overflow-y-auto font-mono text-xs text-zinc-400">
              {(status?.log ?? []).slice().reverse().map((l, i) => (
                <div key={i}>{l}</div>
              ))}
              {(status?.log ?? []).length === 0 && <div>–</div>}
            </div>
          </Card>

          {status?.runtime && (status.runtime.image_rev || status.runtime.hot_rev) && (() => {
            const rt = status.runtime;
            const loaded = rt.loaded_rev ?? rt.hot_rev;
            return (
              <p className="text-xs text-zinc-600">
                Code-Stand: Image {rt.image_rev ? rt.image_rev.slice(0, 7) : "unbekannt"}
                {loaded && loaded !== rt.image_rev
                  ? ` · Quest-Modul ohne Neustart nachgeladen: ${loaded.slice(0, 7)}${rt.loaded_at ? ` (${fmtTime(rt.loaded_at)})` : ""}`
                  : ""}
                {rt.loaded_rev !== undefined && rt.hot_rev !== rt.loaded_rev
                  ? " · Achtung: auf der Platte liegt ein anderer Stand als geladen (Nachladen abgebrochen?)"
                  : ""}
              </p>
            );
          })()}
        </>
      )}
    </div>
  );
}
