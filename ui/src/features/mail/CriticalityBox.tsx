export function CriticalityBox({ level }: { level: number }) {
  const n = Math.max(1, Math.min(5, level || 1))
  return <span className={`box box-${n}`} aria-hidden />
}
