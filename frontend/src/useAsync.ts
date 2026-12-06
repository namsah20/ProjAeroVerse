import { useCallback, useEffect, useState } from 'react'

export function useAsync<T>(load: () => Promise<T>, key: string) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [version, setVersion] = useState(0)

  useEffect(() => {
    let current = true
    setError('')
    load().then(
      (value) => current && setData(value),
      (reason: Error) => current && setError(reason.message),
    )
    return () => {
      current = false
    }
    // `load` is rebuilt on every render; `key` says when its result is stale.
  }, [key, version])

  const reload = useCallback(() => setVersion((v) => v + 1), [])
  return { data, error, reload }
}
