import { createContext, useContext } from "react";
import type { CalEvent } from "./api";

export type DetailTarget =
  | { kind: "quote"; symbol: string; label?: string; unit?: string }
  | { kind: "story"; id: string }
  | { kind: "macro"; id: string }
  | { kind: "event"; event: CalEvent }
  | { kind: "filing"; id: string };

export const DetailContext = createContext<(t: DetailTarget | null) => void>(() => {});
export const useOpenDetail = () => useContext(DetailContext);
