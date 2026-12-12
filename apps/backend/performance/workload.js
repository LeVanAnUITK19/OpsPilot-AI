import http from 'k6/http';

const rate = Number(__ENV.OPS_RATE);
const duration = Number(__ENV.OPS_DURATION);
const virtualUsers = Number(__ENV.OPS_VUS);
const spike = __ENV.OPS_PROFILE === 'BOUNDED_SPIKE';

export const options = {
  maxRedirects: 0,
  discardResponseBodies: true,
  summaryTrendStats: ['med', 'p(95)', 'p(99)'],
  scenarios: {
    fixed_workload: spike
      ? {
          executor: 'ramping-arrival-rate',
          startRate: 1,
          stages: [
            { target: rate, duration: '2s' },
            { target: rate, duration: (duration - 4) + 's' },
            { target: 1, duration: '2s' },
          ],
          timeUnit: '1s',
          preAllocatedVUs: virtualUsers,
          maxVUs: virtualUsers,
          gracefulStop: '0s',
        }
      : {
          executor: 'constant-arrival-rate',
          rate,
          duration: duration + 's',
          timeUnit: '1s',
          preAllocatedVUs: virtualUsers,
          maxVUs: virtualUsers,
          gracefulStop: '0s',
        },
  },
};

export default function () {
  http.get(__ENV.OPS_LOCAL_GATE, {
    headers: { 'X-OpsPilot-Run': __ENV.OPS_GATE_TOKEN },
    timeout: '2500ms',
  });
}

export function handleSummary(summary) {
  const trend = summary.metrics.http_req_duration?.values ?? {};
  return {
    '/tmp/opspilot-k6.json': JSON.stringify({
      p50_ms: trend.med ?? null,
      p95_ms: trend['p(95)'] ?? null,
      p99_ms: trend['p(99)'] ?? null,
      dropped_iterations: summary.metrics.dropped_iterations?.values?.count ?? 0,
      peak_vus: summary.metrics.vus?.values?.max ?? null,
    }),
  };
}
