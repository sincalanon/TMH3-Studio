import type { ReactNode } from "react";

interface Props {
  step?: number | string;
  title?: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
  className?: string;
}

export function Card({ step, title, extra, children, className = "" }: Props) {
  return (
    <section className={`card ${className}`}>
      {(title || extra) && (
        <div className="card-head">
          {step !== undefined && <span className="step">{step}</span>}
          {title && <h3>{title}</h3>}
          <span className="spacer" />
          {extra}
        </div>
      )}
      {children}
    </section>
  );
}
