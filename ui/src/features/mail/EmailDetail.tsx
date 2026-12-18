import { useState, type ReactNode } from 'react'
import type { AttachmentInfo, EmailDetailModel } from '../../engine/types'
import { attachmentUrl, unlockPdf } from '../../engine/client'
import { CriticalityBox } from './CriticalityBox'

const LABELS = [
  'About',
  'Action',
  'Facts',
  'Who',
  'Why it matters',
  'Asks',
  'Dates',
  'Attachments',
  'Summary',
]

const URGENCY_LABELS: Record<number, string> = {
  5: 'Critical',
  4: 'High priority',
  3: 'Important',
  2: 'Routine',
  1: 'Low',
}

const JUNK_LINE_RE =
  /^(?:none(?:\s+(?:provided|specified|found|available|applicable))?|not\s+(?:provided|specified|applicable|available|mentioned)|n\/?a|null|nil|unknown|\[\s*\]|\{\s*\}|-+|—+|no\s+(?:deadline|event|amount|reference|action(?:\s+(?:required|needed))?))\.?$/i

const LABELED_JUNK_RE =
  /^[A-Za-z][A-Za-z0-9 &/]{1,26}\s*(?:—|:|-)\s*(?:none(?:\s+(?:provided|specified|found|available|applicable))?|not\s+(?:provided|specified|applicable|available|mentioned)|n\/?a|null|nil|\[\s*\]|-+|—+)\.?$/i

function formatFull(iso: string): string {
  const raw = (iso || '').trim()
  if (!raw) return ''
  const d = new Date(raw)
  if (Number.isNaN(d.getTime())) {
    const alt = new Date(raw.replace(' ', 'T'))
    if (Number.isNaN(alt.getTime())) return raw
    return alt.toLocaleString(undefined, {
      day: 'numeric',
      month: 'short',
      year: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
    })
  }
  return d.toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}

function formatDeadlineBadge(iso: string | null | undefined): string {
  const raw = (iso || '').trim()
  if (!raw) return ''
  const d = new Date(`${raw}T00:00:00`)
  if (Number.isNaN(d.getTime())) return raw
  return d.toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
}

function isRawStamp(value: string): boolean {
  return /\d{4}-\d{2}-\d{2}T/.test(value) || /[+-]\d{2}:\d{2}$/.test(value)
}

function clipNote(text: string, limit = 1200): string {
  const clean = text.replace(/\n{3,}/g, '\n\n').trim()
  if (!clean) return ''
  const skip = /^(no extractable text\.?|attached file\.?|tiny image skipped.*|decorative image skipped\.?)$/i
  if (skip.test(clean)) return ''
  if (clean.length <= limit) return clean
  const window = clean.slice(0, limit)
  const end = Math.max(window.lastIndexOf('. '), window.lastIndexOf('? '), window.lastIndexOf('! '))
  if (end >= 80) return window.slice(0, end + 1).trim()
  return window.replace(/\s+\S*$/, '').replace(/[ ,;:]+$/, '')
}

function parseBriefing(text: string): Record<string, string> {
  const fields: Record<string, string> = {}
  let current = ''
  const labelRe =
    /^(About|Action|Facts|Who|Why it matters|Asks|Dates|Attachments|Summary):\s*(.*)$/i
  for (const raw of (text || '').split('\n')) {
    const line = raw.trimEnd()
    const match = line.match(labelRe)
    if (match) {
      current = LABELS.find((name) => name.toLowerCase() === match[1].toLowerCase()) || match[1]
      fields[current] = (match[2] || '').trim()
      continue
    }
    if (
      current === 'About' ||
      current === 'Action' ||
      current === 'Facts' ||
      current === 'Asks' ||
      current === 'Dates'
    ) {
      fields[current] = `${fields[current] || ''}\n${line}`.trim()
    }
  }
  return fields
}

function present(value: string): boolean {
  const text = (value || '').trim()
  return Boolean(text) && text.toLowerCase() !== 'none'
}

function cleanSectionText(value: string): string {
  if (!present(value)) return ''
  return value
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => {
      const bare = line.replace(/^(?:•|[-*])\s+/, '').trim()
      if (!bare) return false
      if (JUNK_LINE_RE.test(bare) || LABELED_JUNK_RE.test(bare)) return false
      if (/^sent\s+—/i.test(bare) || /when this mail was sent/i.test(bare)) return false
      return true
    })
    .join('\n')
}

function formatFacts(value: string): string {
  let facts = cleanSectionText(value)
  if (facts && isRawStamp(facts)) {
    facts = facts
      .split('\n')
      .map((line) =>
        line.replace(/\d{4}-\d{2}-\d{2}T[^\s—]+/g, (stamp) => formatFull(stamp) || stamp),
      )
      .join('\n')
  }
  return facts
}

function parseKeyVal(line: string): { key: string; value: string } | null {
  const bare = line.replace(/^(?:•|[-*])\s+/, '').trim()
  const idx = bare.indexOf(' — ')
  if (idx > 0 && idx < 28) {
    return { key: bare.slice(0, idx).trim(), value: bare.slice(idx + 3).trim() }
  }
  return null
}

function FormattedText({ text }: { text: string }) {
  const lines = text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)

  const blocks: { kind: 'para' | 'list'; items: string[] }[] = []
  for (const line of lines) {
    const bullet = line.match(/^(?:•|[-*])\s+(.*)$/)
    if (bullet) {
      const last = blocks[blocks.length - 1]
      if (last && last.kind === 'list') last.items.push(bullet[1].trim())
      else blocks.push({ kind: 'list', items: [bullet[1].trim()] })
    } else {
      blocks.push({ kind: 'para', items: [line] })
    }
  }

  return (
    <>
      {blocks.map((block, i) =>
        block.kind === 'list' ? (
          <ul key={i} className="brief-list">
            {block.items.map((item, j) => (
              <li key={j}>{item}</li>
            ))}
          </ul>
        ) : (
          <p key={i} className="brief-para">
            {block.items[0]}
          </p>
        ),
      )}
    </>
  )
}

function FactsBody({ text }: { text: string }) {
  const lines = text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)

  const pairs: { key: string; value: string }[] = []
  const freeform: string[] = []
  for (const line of lines) {
    const kv = parseKeyVal(line)
    if (kv && kv.value) pairs.push(kv)
    else freeform.push(line)
  }

  return (
    <>
      {pairs.length ? (
        <div className="fact-grid">
          {pairs.map((item, idx) => (
            <div key={`${item.key}-${idx}`} className="fact-chip">
              <span className="fact-k">{item.key}</span>
              <span className="fact-v">{item.value}</span>
            </div>
          ))}
        </div>
      ) : null}
      {freeform.length ? <FormattedText text={freeform.join('\n')} /> : null}
    </>
  )
}

function BriefSection({
  label,
  tone = 'default',
  children,
}: {
  label: string
  tone?: 'default' | 'action'
  children: ReactNode
}) {
  return (
    <section className={`brief-section ${tone === 'action' ? 'brief-section-action' : ''}`}>
      <h2 className="brief-sec-title">{label}</h2>
      <div className="brief-sec-body">{children}</div>
    </section>
  )
}

function PdfUnlock({
  emailId,
  file,
  onUnlocked,
}: {
  emailId: string
  file: AttachmentInfo
  onUnlocked: (email: EmailDetailModel) => void
}) {
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  return (
    <form
      className="pdf-unlock"
      onSubmit={async (event) => {
        event.preventDefault()
        setBusy(true)
        setError('')
        try {
          const next = await unlockPdf(emailId, file.index, password)
          onUnlocked(next)
          setPassword('')
        } catch (err) {
          setError(err instanceof Error ? err.message : 'Could not unlock this PDF.')
        } finally {
          setBusy(false)
        }
      }}
    >
      <p>This PDF is locked. Enter the password to read it on this PC.</p>
      <div className="pdf-unlock-row">
        <input
          type="password"
          autoComplete="off"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          placeholder="PDF password"
          aria-label={`Password for ${file.filename || 'PDF'}`}
        />
        <button type="submit" disabled={busy || !password.trim()}>
          {busy ? 'Unlocking…' : 'Unlock'}
        </button>
      </div>
      {error ? <p className="pdf-unlock-error">{error}</p> : null}
    </form>
  )
}

function fileBadge(file: AttachmentInfo): string {
  if (file.needs_password) return 'LOCKED'
  const ext = (file.filename || '').split('.').pop()?.toUpperCase() || ''
  if (ext && ext.length <= 5) return ext
  if ((file.type || '').includes('pdf')) return 'PDF'
  if ((file.type || '').startsWith('image/')) return 'IMG'
  return 'FILE'
}

function formatBytes(size: number): string {
  if (!size || size <= 0) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${Math.round(size / 1024)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}

function FileRows({
  emailId,
  files,
  onUnlocked,
}: {
  emailId: string
  files: AttachmentInfo[]
  onUnlocked: (email: EmailDetailModel) => void
}) {
  if (!files.length) return null
  return (
    <BriefSection label={`Attachments (${files.length})`}>
      <div className="brief-files">
        {files.map((file) => {
          const analysis = file.needs_password ? '' : clipNote(file.summary || file.error || '')
          const name = file.filename || 'file'
          const meta = formatBytes(file.size)
          return (
            <div key={`${file.filename}-${file.index}`} className="brief-file-card">
              <div className="brief-file-head">
                <span className={`file-badge ${file.needs_password ? 'locked' : ''}`}>
                  {fileBadge(file)}
                </span>
                {file.downloadable ? (
                  <a href={attachmentUrl(emailId, file.index)} target="_blank" rel="noreferrer">
                    {name}
                  </a>
                ) : (
                  <span className="brief-file-name">{name}</span>
                )}
                {meta ? <span className="brief-file-size">{meta}</span> : null}
              </div>
              {file.needs_password ? (
                <PdfUnlock emailId={emailId} file={file} onUnlocked={onUnlocked} />
              ) : analysis ? (
                <div className="brief-file-note">
                  <FormattedText text={analysis} />
                </div>
              ) : null}
            </div>
          )
        })}
      </div>
    </BriefSection>
  )
}

function engineLabel(backend: string | undefined, pending: boolean | undefined): string {
  if (pending) return 'Generating AI summary…'
  const clean = (backend || '').trim()
  if (clean.startsWith('ollama:')) return `Local AI · ${clean.slice(7)}`
  if (clean.startsWith('llama')) return 'Local AI · llama.cpp'
  return 'Quick preview'
}

export function EmailDetail({
  email,
  onBack,
  onComplete,
  onFavorite,
  onUnlocked,
}: {
  email: EmailDetailModel
  onBack: () => void
  onComplete: () => void
  onFavorite: () => void
  onUnlocked: (email: EmailDetailModel) => void
}) {
  const sentDisplay = formatFull(email.date)
  const brief = parseBriefing(email.summary)
  const about = cleanSectionText(
    brief.About || brief['Why it matters'] || brief.Summary || email.summary || '',
  )
  const action = cleanSectionText(brief.Action || brief.Asks || '')
  const files = email.attachments || []
  let facts = formatFacts(brief.Facts || brief.Dates || '')
  if (files.length) {
    facts = facts
      .split('\n')
      .filter((line) => !/^(?:•\s*)?file\s+—/i.test(line.trim()))
      .join('\n')
  }
  const deadlineText = formatDeadlineBadge(email.deadline)
  const urgLabel = URGENCY_LABELS[email.urgency] || `Level ${email.urgency}`

  return (
    <article className="detail">
      <button type="button" className="back" onClick={onBack}>
        ‹ Back
      </button>
      <header className="detail-head">
        <div className="detail-meta">
          <CriticalityBox level={email.urgency} />
          <span>
            {email.sender} · {sentDisplay || email.date}
          </span>
          <button type="button" className="star" onClick={onFavorite} aria-label="Favourite">
            {email.favorite ? '★' : '☆'}
          </button>
        </div>
        <h1>{email.subject}</h1>
      </header>

      <div className="brief-card">
        <div className="brief-card-top">
          <div className="brief-pills">
            <span className={`brief-pill ${email.ai_pending ? 'pending' : 'ai'}`}>
              {engineLabel(email.engine_backend, email.ai_pending)}
            </span>
            <span className={`brief-pill urg-${email.urgency}`}>{urgLabel}</span>
            {deadlineText ? <span className="brief-pill due">Due {deadlineText}</span> : null}
          </div>
          {email.deadline ? (
            <a
              className="cal-pill"
              href={`/api/calendar.ics?id=${encodeURIComponent(email.id)}`}
              download="deadline.ics"
            >
              Add to calendar (.ics)
            </a>
          ) : null}
        </div>

        <div className="brief-sections">
          {present(about) ? (
            <BriefSection label="Overview">
              <FormattedText text={about} />
            </BriefSection>
          ) : null}

          {present(action) ? (
            <BriefSection label="Action required" tone="action">
              <FormattedText text={action} />
            </BriefSection>
          ) : null}

          {present(facts) ? (
            <BriefSection label="Key details">
              <FactsBody text={facts} />
            </BriefSection>
          ) : null}

          <FileRows emailId={email.id} files={files} onUnlocked={onUnlocked} />
        </div>
      </div>

      <footer className="detail-actions">
        {!email.completed ? (
          <button type="button" className="primary" onClick={onComplete}>
            Mark as Completed
          </button>
        ) : (
          <span className="completed-tag">Completed</span>
        )}
      </footer>
    </article>
  )
}
