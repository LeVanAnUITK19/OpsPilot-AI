import http from 'k6/http';
import { check, sleep } from 'k6';
import { SharedArray } from 'k6/data';
import exec from 'k6/execution';
import { Trend } from 'k6/metrics';

const input = JSON.parse(open('/release/sessions/input.json'));
const cookies = new SharedArray('isolated viewer sessions', () => input.sessions);
const environment = input.environment;
const measurement = new Trend('release_duration', true);
const measuredClock = new Trend('release_observation_ms', true);
if (
  cookies.length !== 20 ||
  new Set(cookies).size !== 20 ||
  !cookies.every((cookie) => /^[a-zA-Z0-9_-]{32,128}$/.test(cookie)) ||
  !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(environment)
) {
  throw new Error('Expected 20 distinct disposable sessions and a sandbox environment');
}

export const options = {
  scenarios: {
    warmup: {
      executor: 'per-vu-iterations',
      vus: 20,
      iterations: 1,
      maxDuration: '10s',
      gracefulStop: '0s',
      exec: 'warmup',
    },
    measured: {
      executor: 'per-vu-iterations',
      vus: 20,
      iterations: 12,
      startTime: '12s',
      maxDuration: '25s',
      gracefulStop: '0s',
      exec: 'measured',
    },
  },
  thresholds: {
    'checks{phase:measured}': ['rate==1'],
    'http_reqs{phase:measured}': ['count==240'],
  },
  discardResponseBodies: true,
  maxRedirects: 0,
  summaryTrendStats: ['min', 'med', 'p(95)', 'p(99)', 'max'],
};

function list(phase) {
  const session = cookies[(exec.vu.idInTest - 1) % cookies.length];
  const response = http.get(
    `http://web:8080/api/v1/incidents?environment_id=${environment}&page=1&size=20`,
    {
      cookies: { opspilot_session: session },
      timeout: '2s',
      tags: { name: 'list-incidents', phase },
    },
  );
  check(response, { 'scoped list returns 200': (item) => item.status === 200 }, { phase });
  if (phase === 'measured') {
    measurement.add(response.timings.duration);
    measuredClock.add(Date.now() - exec.scenario.startTime);
  }
}

export function warmup() {
  list('warmup');
}

export function measured() {
  list('measured');
  sleep(1);
}

export function handleSummary(summary) {
  const stats = summary.metrics;
  const duration = stats.release_duration?.values ?? {};
  const elapsed = stats.release_observation_ms?.values.max ?? 0;
  const requests = stats['http_reqs{phase:measured}']?.values.count ?? 0;
  const valid = stats['checks{phase:measured}']?.values.passes ?? 0;
  return {
    '/tmp/benchmark.json': JSON.stringify({
      method: 'GET',
      endpoint: '/api/v1/incidents',
      dataset_incidents: input.incidents,
      concurrent_sessions: 20,
      requests,
      responses_200: valid,
      measured_elapsed_seconds: elapsed / 1000,
      measured_requests_per_second: elapsed > 0 ? requests * 1000 / elapsed : null,
      request_bound: 260,
      pacing_seconds: 1,
      duration_ms: duration,
      iterations_dropped: stats.dropped_iterations?.values.count ?? 0,
    }) + '\n',
  };
}
