import type { MarketItem } from "../api";
import { useOpenDetail } from "../detail";
import { arrow, dir, fmtChange, fmtPrice } from "../format";
import { Sparkline } from "./Sparkline";

export function Markets({ items }: { items: MarketItem[] }) {
  const open = useOpenDetail();
  return (
    <div className="tiles">
      {items.map((m) => {
        const q = m.quote, d = dir(q);
        return (
          <button key={m.symbol} className="tile" onClick={() => open({ kind: "quote", symbol: m.symbol, label: m.label, unit: m.unit })}>
            <span className="tile-label">
              {m.label}
              {q?.delayed && <span className="badge" title={`End-of-day close from FRED, ${q.as_of ?? ""}`}>EOD</span>}
              {q?.proxy && <span className="badge" title={`No free source quotes this from a server, so this is ${q.proxy}, the fund that tracks it. The move is the fund's; the price is the fund's share price.`}>{q.proxy} fund</span>}
              {q?.stale && <span className="badge" title="Last update failed; showing the previous value">stale</span>}
            </span>
            {q?.price == null ? <>
              <span className="tile-price"><span className="redact w8" title="No source for this yet" /></span>
              <span className="tile-chg"><span className="redact w4" /></span>
            </> : <>
              <span className="tile-price num">{fmtPrice(q.price, m.unit)}</span>
              <span className={`tile-chg num ${d}`}>{arrow(d)} {fmtChange(q, m.unit)}</span>
            </>}
            <Sparkline points={q?.points ?? []} base={q?.prev_close} dir={d} />
          </button>
        );
      })}
    </div>
  );
}
