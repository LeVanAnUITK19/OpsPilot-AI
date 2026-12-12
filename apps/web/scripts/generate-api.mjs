import { readFile, writeFile } from 'node:fs/promises';
import process from 'node:process';
import { URL } from 'node:url';
import openapiTS, { astToString } from 'openapi-typescript';
import { parse } from 'yaml';

const source = new URL('../../../contracts/openapi.yaml', import.meta.url);
const output = new URL('../src/lib/identity.generated.ts', import.meta.url);
const spec = parse(await readFile(source, 'utf8'), { maxAliasCount: 3000 });
const routes = [
  '/auth/login',
  '/auth/logout',
  '/auth/me',
  '/workspaces',
  '/projects',
  '/environments',
  '/admin/users',
  '/admin/users/{id}',
  '/admin/environment-grants',
  '/integrations',
  '/integrations/{id}',
  '/integrations/{id}/test',
  '/integrations/{id}/discover',
  '/integrations/{id}/revoke',
  '/resources',
  '/resources/{id}/health',
  '/service-mappings',
  '/jobs/{id}',
  '/dashboard',
  '/analytics/cache',
  '/analytics/scaling',
  '/security/events',
  '/security/events/{id}/review',
  '/runbooks',
  '/performance/targets',
  '/performance/targets/{id}/verify',
  '/performance/targets/{id}/revoke',
  '/performance/runs',
  '/performance/runs/{id}',
  '/performance/runs/{id}/decision',
  '/performance/runs/{id}/cancel',
  '/performance/compare',
  '/incidents',
  '/incidents/{id}',
  '/incidents/{id}/timeline',
  '/incidents/{id}/close',
  '/admin/audit-logs',
  '/agent/models',
  '/incidents/{id}/investigations',
  '/investigations/{id}',
  '/investigations/{id}/cancel',
  '/investigations/{id}/evidence',
  '/evidence/{id}',
  '/chat/sessions',
  '/chat/sessions/{id}/messages',
  '/chat/messages/{id}/cancel',
  '/admin/policies',
  '/incidents/{id}/actions',
  '/actions',
  '/actions/{id}',
  '/actions/{id}/decision',
  '/actions/{id}/cancel',
  '/actions/{id}/reconcile',
  '/incidents/{id}/verifications',
  '/verifications/{id}',
  '/incidents/{id}/report',
];
const paths = Object.fromEntries(
  routes.map((route) => [route, spec.paths[route]]),
);
const schemas = {};

function includeSchemaRefs(node) {
  if (!node || typeof node !== 'object') return;
  if (
    typeof node.$ref === 'string' &&
    node.$ref.startsWith('#/components/schemas/')
  ) {
    const name = node.$ref.split('/').at(-1);
    if (!Object.hasOwn(schemas, name)) {
      schemas[name] = spec.components.schemas[name];
      includeSchemaRefs(schemas[name]);
    }
    return;
  }
  for (const child of Object.values(node)) includeSchemaRefs(child);
}

includeSchemaRefs(paths);
const generated = astToString(
  await openapiTS({
    ...spec,
    paths,
    components: { ...spec.components, schemas },
  }),
  {
    header:
      '// Generated from contracts/openapi.yaml by npm run generate:api.\n',
  },
);
if (process.argv.includes('--check')) {
  if ((await readFile(output, 'utf8')) !== generated) {
    throw new Error(
      'Run npm run generate:api to sync the identity client types.',
    );
  }
} else {
  await writeFile(output, generated);
}
