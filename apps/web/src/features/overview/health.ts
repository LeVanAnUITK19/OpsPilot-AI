export type ServiceStatus = 'ready' | 'unavailable' | 'unknown';

function hasStatus(payload: unknown, status: string): boolean {
  return (
    typeof payload === 'object' &&
    payload !== null &&
    'status' in payload &&
    payload.status === status
  );
}

async function probe(
  endpoint: 'live' | 'ready',
  signal: AbortSignal,
): Promise<ServiceStatus> {
  try {
    const response = await fetch(`/api/v1/health/${endpoint}`, {
      cache: 'no-store',
      signal: AbortSignal.any([signal, AbortSignal.timeout(5_000)]),
    });
    if (response.status === 503) return 'unavailable';
    if (!response.ok) return 'unknown';

    const payload: unknown = await response.json();
    if (hasStatus(payload, 'OK')) return 'ready';
    return hasStatus(payload, 'DEGRADED') ? 'unavailable' : 'unknown';
  } catch {
    signal.throwIfAborted();
    return 'unknown';
  }
}

export async function fetchHealth(signal: AbortSignal) {
  const [live, ready] = await Promise.all([
    probe('live', signal),
    probe('ready', signal),
  ]);
  return { live, ready };
}
