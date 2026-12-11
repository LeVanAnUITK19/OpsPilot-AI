import { RequestError } from '../../lib/identity-api';

export function Failure({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="request-failure">
      {error instanceof RequestError
        ? error.message
        : 'The service could not be reached.'}
      {error instanceof RequestError && error.requestId && (
        <span className="request-id">Request {error.requestId}</span>
      )}
    </p>
  );
}
