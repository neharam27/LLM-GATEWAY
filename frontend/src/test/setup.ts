import '@testing-library/jest-dom/vitest'
import { afterEach } from 'vitest'
import { cleanup, configure } from '@testing-library/react'

// Pages load lazily, so the first render of a route can take a moment.
configure({ asyncUtilTimeout: 15_000 })

afterEach(() => {
  cleanup()
  sessionStorage.clear()
})
