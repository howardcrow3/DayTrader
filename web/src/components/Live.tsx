import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "../api";
import { Panel } from "./Panel";

const KEY = "daytrader.live";

export function Live({ channels, fallback }: { channels: string[]; fallback: string | null }) {
  const [name, setName] = useState<string | null>(() => localStorage.getItem(KEY));
  const current = name && channels.includes(name) ? name : fallback ?? channels[0];
  useEffect(() => { if (name) localStorage.setItem(KEY, name); }, [name]);
  const { data, isLoading } = useQuery({ queryKey: ["live", current], queryFn: () => api.live(current!), enabled: !!current, staleTime: 240_000 });

  let player;
  if (isLoading || !data) player = <div className="msg">Finding the live stream…</div>;
  else if (data.kind === "youtube" && data.video_id)
    player = <iframe key={data.video_id} title={`${data.name} live`} src={`https://www.youtube.com/embed/${data.video_id}?autoplay=1&mute=1&playsinline=1`}
      allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowFullScreen />;
  else if (data.kind === "youtube_channel" && data.channel_id)
    player = <iframe title={`${data.name} live`} src={`https://www.youtube.com/embed/live_stream?channel=${data.channel_id}&autoplay=1&mute=1`}
      allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowFullScreen />;
  else player = <div className="msg">{data.name} isn't streaming here right now. <a href={data.url} target="_blank" rel="noreferrer">Open it on YouTube ↗</a></div>;

  return (
    <Panel title="Live TV" right={
      <label className="select"><span className="sr">Channel</span>
        <select value={current ?? ""} onChange={(e) => setName(e.target.value)}>
          {channels.map((c) => <option key={c}>{c}</option>)}
        </select>
      </label>}>
      <div className="video">
        {data?.kind === "youtube" && data.live && <span className="live-tag">LIVE</span>}
        {player}
      </div>
    </Panel>
  );
}
