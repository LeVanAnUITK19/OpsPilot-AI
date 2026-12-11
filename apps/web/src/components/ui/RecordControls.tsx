import { Button } from './Button';

export function Timestamp({
  value,
  timezone,
}: {
  value: string;
  timezone: string;
}) {
  return (
    <time dateTime={value}>
      {new Date(value).toLocaleString(undefined, { timeZone: timezone })}
    </time>
  );
}

export function PageControls({
  page,
  total,
  size,
  setPage,
}: {
  page: number;
  total: number;
  size: number;
  setPage: (page: number) => void;
}) {
  return (
    <div className="connector-actions" aria-label="Pagination">
      <Button disabled={page === 1} onClick={() => setPage(page - 1)}>
        Previous
      </Button>
      <span>
        Page {page} of {Math.max(1, Math.ceil(total / size))}
      </span>
      <Button disabled={page * size >= total} onClick={() => setPage(page + 1)}>
        Next
      </Button>
    </div>
  );
}
