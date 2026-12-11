import type { ReactNode } from "react";

/** A dashboard panel; its title bar is the drag handle. */
export function Panel({ title, right, children, className = "" }: { title: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`panel ${className}`} aria-label={title}>
      <header className="panel-head">
        <h2 className="drag-handle" title="Drag to move">{title}</h2>
        <div className="panel-tools">{right}</div>
      </header>
      <div className="panel-body">{children}</div>
    </section>
  );
}
