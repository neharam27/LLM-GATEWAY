import { ApiError } from '../api/client'

export interface Explained {
  title: string
  body: string
  /** Where the user can look next. */
  link?: { to: string; label: string }
}

/** Turns a gateway error into wording that says what happened and what to do. */
export function explainError(error: unknown): Explained {
  if (!(error instanceof ApiError)) {
    return { title: 'Something went wrong', body: error instanceof Error ? error.message : String(error) }
  }
  const path = error.requestId ? { to: `/requests/${error.requestId}`, label: 'See the path this request took' } : undefined
  switch (error.status) {
    case 0:
      return { title: 'Cannot reach the gateway', body: 'The request never got a response. Check that the gateway is running.' }
    case 400:
      return { title: 'The request was rejected', body: error.message, link: path }
    case 401:
      return { title: 'Signed out', body: 'The key was not accepted. Please sign in again.' }
    case 402:
      return { title: 'Daily budget used up', body: 'This team has spent its budget for today. It resets at midnight UTC.', link: { to: '/teams', label: 'View the team' } }
    case 403:
      return { title: 'Not allowed with this key', body: error.message }
    case 409:
      return { title: 'Not available right now', body: error.message }
    case 422:
      return { title: 'Some input is invalid', body: error.message }
    case 429:
      return {
        title: 'Rate limited',
        body: error.retryAfter ? `This team is sending requests too fast. You can try again in ${Math.ceil(error.retryAfter)}s.` : error.message,
        link: path,
      }
    case 502:
      return { title: 'Every provider failed', body: 'The gateway tried each model for this tier and none could answer.', link: path }
    case 503:
      return { title: 'The gateway is not ready', body: 'Redis is down, so the gateway cannot check limits and is refusing requests. Try again shortly.' }
    case 504:
      return { title: 'The request ran out of time', body: 'No model answered before the overall deadline.', link: path }
    default:
      return { title: `Request failed (HTTP ${error.status})`, body: error.message, link: path }
  }
}
