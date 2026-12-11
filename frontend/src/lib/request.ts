import type { RequestRecord } from '../api/types'

/** The model that answered. A failed request records the last model it tried,
 *  but nobody answered, so there is nothing to show. */
export function answeredBy(r: Pick<RequestRecord, 'outcome' | 'model'>): string | null {
  return r.outcome === 'error' ? null : r.model
}
