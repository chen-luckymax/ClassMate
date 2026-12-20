import { useState } from "react";
import { assetUrl } from "../../../../shared/api/http";

function resolveImageSrc(src: string, runId?: string | null): string {
  const clean = src.trim();
  if (/^(https?:\/\/|data:image\/)/i.test(clean)) return clean;
  if (runId) return assetUrl(runId, clean);
  return clean;
}

export function NoteImage({ src, alt, runId }: { src: string; alt: string; runId?: string | null }) {
  const [failed, setFailed] = useState(false);
  const resolved = resolveImageSrc(src, runId);
  if (failed) {
    return <div className="note-figure-missing">配图暂时打不开{alt ? `：${alt}` : ""}</div>;
  }
  return (
    <figure className="note-figure">
      <a className="note-figure-link" href={resolved} target="_blank" rel="noreferrer" aria-label={alt || "查看大图"}>
        <img src={resolved} alt={alt} loading="lazy" decoding="async" onError={() => setFailed(true)} />
      </a>
      {alt ? <figcaption>{alt}</figcaption> : null}
    </figure>
  );
}