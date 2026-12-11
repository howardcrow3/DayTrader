import type { CalEvent } from "../api";
import { useOpenDetail } from "../detail";
import { fmtDate } from "../format";

function when(e: CalEvent): string {
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" });
  const day = e.date === today ? "Today" : fmtDate(e.date);
  return e.time ? `${day} ${e.time}` : day;
}

export function Calendar({ events }: { events: CalEvent[] }) {
  const open = useOpenDetail();
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" });
  if (!events.length) return <p className="empty">No events loaded yet.</p>;
  return (
    <ol className="calendar">
      {events.map((e) => (
        <li key={`${e.date}-${e.title}`} className={`${e.date < today ? "past" : ""} ${e.date === today ? "today" : ""} ${e.kind}`}>
          <button onClick={() => open({ kind: "event", event: e })}>
            <span className="cal-when num">{when(e)}</span>
            <span><span className="cal-title">{e.title}</span><span className="cal-sub">{e.source}</span></span>
          </button>
        </li>
      ))}
    </ol>
  );
}
