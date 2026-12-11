import Markdown from 'react-markdown'
import { Link } from 'react-router-dom'
import { formatCost, formatMs } from '../../lib/format'
import { explainError } from '../../lib/errors'
import { useNow } from '../../lib/useNow'
import { Badge, Mono } from '../../components/ui'
import { AlertIcon, BoltIcon, StopIcon } from '../../components/icons'
import type { ChatTurn } from './useChat'

const SLOW_AFTER_MS = 5000

/** Model output is untrusted: react-markdown renders it as elements, never as raw HTML. */
function Answer({ text }: { text: string }) {
  return (
    <div className="prose-answer">
      <Markdown components={{ a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer nofollow">{children}</a> }}>
        {text}
      </Markdown>
    </div>
  )
}

function WaitingNote({ startedAt }: { startedAt: number }) {
  const now = useNow(true, 500)
  if (now - startedAt < SLOW_AFTER_MS) {
    return <span className="inline-flex items-center gap-2 text-sm text-slate-600 dark:text-slate-400"><span className="h-2 w-2 animate-pulse rounded-full bg-accent-600" aria-hidden />Waiting for the first token…</span>
  }
  return (
    <p role="status" className="text-sm text-slate-600 dark:text-slate-400">
      Still waiting ({Math.floor((now - startedAt) / 1000)}s). The model may still be loading into memory; a cold start can take up to a minute.
    </p>
  )
}

export function MessageView({ turn, startedAt }: { turn: ChatTurn; startedAt: number }) {
  if (turn.role === 'user') {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-sm bg-accent-700 px-3.5 py-2 text-sm text-white">{turn.content}</div>
      </div>
    )
  }

  const { served, done, error } = turn
  const explained = error ? explainError(error) : null
  const finishedLength = done?.finish_reason === 'length'
  const waiting = turn.status === 'streaming' && !turn.content

  return (
    <article className="max-w-[92%]" aria-busy={turn.status === 'streaming'}>
      <div className="rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
        {waiting && <WaitingNote startedAt={startedAt} />}
        {turn.content.trim() && <Answer text={turn.content} />}
        {turn.status === 'done' && !turn.content.trim() && <p className="text-sm italic text-slate-600 dark:text-slate-400">The model sent no text.</p>}
        {turn.status === 'streaming' && turn.content && <span className="mt-1 inline-block h-3 w-1.5 animate-pulse bg-slate-400" aria-hidden />}

        {explained && (
          <div role="alert" className="text-sm">
            <p className="flex items-center gap-1.5 font-medium text-rose-800 dark:text-rose-300"><AlertIcon /> {explained.title}</p>
            <p className="mt-1 text-slate-700 dark:text-slate-300">{explained.body}</p>
            {explained.link && <Link to={explained.link.to} className="mt-1 inline-block text-accent-700 underline dark:text-accent-500">{explained.link.label}</Link>}
          </div>
        )}

        {turn.status === 'stopped' && (
          <p className="mt-2 flex items-center gap-1.5 text-xs font-medium text-slate-600 dark:text-slate-400"><StopIcon width={12} height={12} /> Stopped{turn.content ? '' : ' before any text arrived'}</p>
        )}
        {turn.status === 'interrupted' && (
          <p role="alert" className="mt-2 flex items-start gap-1.5 text-xs font-medium text-amber-800 dark:text-amber-300">
            <AlertIcon className="mt-px shrink-0" /> Interrupted: the answer above is incomplete. {turn.interruption}
          </p>
        )}
        {finishedLength && <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">Cut off by the max tokens limit.</p>}
      </div>

      {(served || done) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-xs text-slate-600 dark:text-slate-400">
          {served && <Mono>{served.provider}/{served.model}</Mono>}
          {served?.served_by_fallback && <Badge tone="warn" icon={<BoltIcon width={12} height={12} />} title="The preferred model for this tier failed, so another one answered.">Fallback</Badge>}
          {turn.firstTokenMs !== undefined && <span title="Time until the first token arrived">first token {formatMs(turn.firstTokenMs)}</span>}
          {done && <span>total {formatMs(done.latency_ms)}</span>}
          {done && <span>{done.usage.input_tokens} in / {done.usage.output_tokens} out</span>}
          {done && <span title="Local models cost nothing">{formatCost(done.cost_usd)}</span>}
          {served && <Link to={`/requests/${served.request_id}`} className="text-accent-700 underline dark:text-accent-500">Details</Link>}
        </div>
      )}
    </article>
  )
}
